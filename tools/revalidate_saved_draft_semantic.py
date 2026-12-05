"""Fresh offline-source + AI-provider semantic revalidation for a saved draft.

Writes a new JSON/CSV pair. Never edits the source draft, PDF/TXT, Zotero,
or Main-Excel.xlsx; never imports to the workbook.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from config import AI_PROVIDER, AI_BASE_URL, AI_API_KEY, AI_MODEL, PROJECT_ROOT  # noqa: E402
from core.batch_utils import validate_group_structure  # noqa: E402
from core.exposure_schema import EXCEL_COLUMNS  # noqa: E402
from core.exposure_scope import filter_in_vivo_groups, filter_catalog_species_groups  # noqa: E402
from core.extraction_validator import validate_groups  # noqa: E402
from core.semantic_auditor import run_semantic_audit, evaluate_semantic_audit_with_review_policy  # noqa: E402
from core.review_policy import (  # noqa: E402
    _flag, split_structural_issues, apply_review_flags_to_notes,
)


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not create unique output path next to {path}")


def resolve_source_text(metadata: dict[str, Any], draft_path: Path) -> Path:
    value = str(metadata.get("source_text_file", "")).strip()
    if not value:
        raise ValueError("metadata.source_text_file is missing.")
    candidate = Path(value.replace("\\", "/")).expanduser()
    if not candidate.is_absolute():
        project_candidate = (PROJECT_ROOT / candidate).resolve()
        draft_candidate = (draft_path.parent / candidate).resolve()
        candidate = project_candidate if project_candidate.is_file() else draft_candidate
    if not candidate.is_file():
        raise FileNotFoundError(f"Source TXT not found: {candidate}")
    return candidate


def dedupe_flags(flags: list[dict[str, Any]], group_count: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for flag in flags:
        if not isinstance(flag, dict):
            continue
        try:
            idx = int(flag.get("group_index", 0))
        except (TypeError, ValueError):
            continue
        field = str(flag.get("field") or "Treatment_Condition")
        if not 1 <= idx <= group_count or (idx, field) in seen:
            continue
        item = dict(flag)
        item["group_index"] = idx
        item["field"] = field
        item["requires_human_review"] = True
        seen.add((idx, field))
        result.append(item)
    return result


def write_csv(path: Path, groups: list[dict[str, Any]], validation: dict[str, Any], flags: list[dict[str, Any]], hard_issues: list[str]) -> None:
    fields = EXCEL_COLUMNS + ["Evidence_JSON", "Validation_Issues", "Review_Status"]
    validation_groups = validation.get("groups", [])
    flags_by_group: dict[int, list[str]] = {}
    for flag in flags:
        flags_by_group.setdefault(int(flag["group_index"]), []).append(
            f"{flag.get('field')}: {flag.get('reason')}"
        )
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for index, group in enumerate(groups, start=1):
            quote_issues = []
            if index <= len(validation_groups):
                quote_issues = list(validation_groups[index - 1].get("issues", []) or [])
            issues = quote_issues + flags_by_group.get(index, []) + hard_issues
            row = {field: group.get(field, "") for field in EXCEL_COLUMNS}
            row["Evidence_JSON"] = json.dumps(group.get("evidence", []), ensure_ascii=False)
            row["Validation_Issues"] = " | ".join(issues)
            row["Review_Status"] = "REVIEW_REQUIRED" if issues else "PASS"
            writer.writerow(row)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fresh semantic revalidation of a saved exposure draft; no workbook import.")
    parser.add_argument("draft_json", help="Saved draft JSON to revalidate")
    parser.add_argument("--text-file", help="Optional explicit page-separated source TXT path")
    parser.add_argument("--preflight-only", action="store_true", help="Run local quote/scope/structure checks without Gemini or output files")
    args = parser.parse_args()
    draft_path = Path(args.draft_json).expanduser().resolve()
    if not draft_path.is_file():
        print(f"ERROR: Draft not found: {draft_path}")
        return 2
    study_id = "UNKNOWN"
    diagnostic_metadata: dict[str, Any] = {}

    try:
        payload = json.loads(draft_path.read_text(encoding="utf-8"))
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        study_id = str(metadata.get("study_id", "")).strip()
        diagnostic_metadata = {
            "study_id": study_id,
            "doi": metadata.get("doi"),
            "source_draft": str(draft_path),
            "gemini_model": AI_MODEL,
        }
        if study_id != "S0033":
            raise ValueError(f"This controlled utility is for S0033 only; received {study_id!r}.")
        if str(metadata.get("doi", "")).strip() != "10.1016/j.jenvman.2024.121995":
            raise ValueError("S0033 DOI mismatch; refusing to audit a different article.")
        species = str((metadata.get("catalog_metadata_fields") or {}).get("Species", "")).strip()
        life_stage = str((metadata.get("catalog_metadata_fields") or {}).get("Life_Stage", "")).strip()
        if species != "Danio rerio" or life_stage != "Embryo":
            raise ValueError(f"Studies catalog metadata mismatch: Species={species!r}, Life_Stage={life_stage!r}.")

        model_response = payload.get("model_response")
        if not isinstance(model_response, dict):
            raise ValueError("model_response is missing or malformed.")
        source_groups = model_response.get("exposure_groups")
        if not isinstance(source_groups, list) or len(source_groups) != 8:
            raise ValueError(f"Expected exactly 8 exposure_groups; found {len(source_groups) if isinstance(source_groups, list) else 'invalid'}.")
        groups = copy.deepcopy(source_groups)
        expected_ids = [f"S0033_T{i}" for i in range(1, 9)]
        actual_ids = [str(g.get("Treatment_ID", "")).strip() for g in groups]
        if actual_ids != expected_ids:
            raise ValueError(f"Treatment_ID sequence mismatch: {actual_ids!r}")
        for group in groups:
            if group.get("Study_ID") != "S0033" or group.get("Species") != species or group.get("Life_Stage") != life_stage:
                raise ValueError(f"Catalog/study identity mismatch in {group.get('Treatment_ID')}.")
            if group.get("Exposure_Model") != "In vivo" or group.get("Focal_Organism_Class") != "Fish":
                raise ValueError(f"Scope identity mismatch in {group.get('Treatment_ID')}.")
            if group.get("Exposure_Route") != "NR" or group.get("Particle_Shape") != "NR":
                raise ValueError(f"Expected corrected NR values in Exposure_Route and Particle_Shape for {group.get('Treatment_ID')}.")

        source_text_path = Path(args.text_file).expanduser().resolve() if args.text_file else resolve_source_text(metadata, draft_path)
        if not source_text_path.is_file():
            raise FileNotFoundError(f"Source TXT not found: {source_text_path}")
        article_text = source_text_path.read_text(encoding="utf-8")
        validation = validate_groups(groups, article_text)
        if validation.get("overall_status") != "QUOTE_LOCATION_PASS":
            raise ValueError(f"Quote-location validation did not pass: {validation.get('overall_status')}.")

        in_vivo, in_vivo_report = filter_in_vivo_groups(groups, article_text)
        fish_groups, fish_report = filter_catalog_species_groups(in_vivo, article_text, species, "zebrafish")
        if in_vivo_report.get("overall_status") != "PASS" or fish_report.get("overall_status") != "PASS" or len(fish_groups) != 8:
            raise ValueError("Fresh scope validation did not retain all 8 S0033 fish groups.")

        structural_issues = validate_group_structure(study_id, groups)
        structural_hard, structural_soft = split_structural_issues(structural_issues)
        if structural_hard:
            raise ValueError("Hard structural validation failed: " + " | ".join(structural_hard))
        print(f"Preflight: groups={len(groups)}, quote-location={validation.get('overall_status')}, scope=PASS, structural-hard-issues={len(structural_hard)}")
        if args.preflight_only:
            print("Preflight-only mode: Gemini was not called; no output files were written.")
            return 0
        if not AI_API_KEY:
            raise ValueError("AI_API_KEY is missing in local .env; no output was written.")

        title = str(metadata.get("article_title", ""))
        doi = str(metadata.get("doi", ""))
        from core.gemini_client import GeminiJSONClient
        with GeminiJSONClient(AI_API_KEY, AI_MODEL, provider=AI_PROVIDER, base_url=AI_BASE_URL or None) as gemini:
            audit, strict_passed, strict_issues = run_semantic_audit(
                gemini, article_text, title, doi, study_id, groups, species, "zebrafish"
            )
            usage_metadata = gemini.last_usage_metadata
        policy_passed, semantic_flags, semantic_hard = evaluate_semantic_audit_with_review_policy(
            audit, groups, species, "zebrafish",
            article_text=article_text
        )

        prior_flags = payload.get("human_review_flags", [])
        if not isinstance(prior_flags, list):
            prior_flags = []
        all_flags = dedupe_flags([*prior_flags, *semantic_flags, *structural_soft], len(groups))
        apply_review_flags_to_notes(groups, all_flags)

        out = copy.deepcopy(payload)
        out_model = out["model_response"]
        out_model["exposure_groups"] = groups
        out_model["all_extracted_groups"] = copy.deepcopy(groups)
        out["quote_location_validation"] = validation
        out["validation"] = validation
        out["semantic_audit"] = audit
        out["semantic_audit_passed"] = bool(strict_passed)
        out["semantic_gate_passed_with_review_policy"] = bool(policy_passed and not semantic_hard)
        out["semantic_audit_issues"] = list(strict_issues)
        out["semantic_review_hard_issues"] = list(semantic_hard)
        out["structural_issues"] = structural_issues
        out["human_review_flags"] = all_flags
        out["human_review_required"] = bool(all_flags or semantic_hard or structural_hard)
        out["human_review_recommended"] = True
        out["auto_import_eligible"] = False
        out["auto_import_eligibility_mode"] = "REVIEW_REQUIRED"
        out["import_result"] = None
        out["semantic_audit_stale_after_manual_correction"] = False
        out["exposure_scope_filter"] = {
            **in_vivo_report,
            "focal_species_filter": fish_report,
            "overall_status": "PASS",
        }
        out_model["exposure_scope_filter"] = copy.deepcopy(out["exposure_scope_filter"])
        out["fresh_semantic_revalidation"] = {
            "status": "COMPLETED",
            "source_draft": str(draft_path),
            "source_text": str(source_text_path),
            "gemini_model": AI_MODEL,
            "gemini_usage_metadata": usage_metadata,
            "quote_location_status": validation.get("overall_status"),
            "scope_status": "PASS",
            "strict_semantic_audit_passed": bool(strict_passed),
            "semantic_review_policy_passed": bool(policy_passed and not semantic_hard),
            "semantic_review_flag_count": len(all_flags),
            "semantic_hard_issues": semantic_hard,
            "workbook_modified": False,
            "zotero_modified": False,
            "auto_import_eligible": False,
            "note": "Fresh semantic audit executed against the corrected Exposure_Route=NR draft. Existing human decisions were preserved; no import was attempted.",
        }

        output_json = unique_path(draft_path.with_name(draft_path.stem + "_semantic_revalidated.json"))
        output_csv = output_json.with_suffix(".csv")
        output_json.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        write_csv(output_csv, groups, validation, all_flags, semantic_hard + structural_hard)

        print("S0033 — Fresh Semantic Revalidation")
        print("Mode: new local draft copy; no Zotero or workbook writes")
        print(f"Groups: {len(groups)} | scope: PASS | quote-location: {validation.get('overall_status')}")
        print(f"Strict semantic audit: {'PASS' if strict_passed else 'REVIEW_REQUIRED'}")
        print(f"Review-policy gate: {'PASS_WITH_REVIEW_FLAGS' if policy_passed and not semantic_hard else 'REVIEW_REQUIRED'}")
        print(f"Preserved + new human-review flags: {len(all_flags)}")
        print(f"Semantic hard issues: {len(semantic_hard)}")
        for issue in semantic_hard:
            print(f"HARD: {issue}")
        for issue in strict_issues:
            print(f"AUDIT: {issue}")
        print("Auto-import: NOT ELIGIBLE")
        print(f"JSON output: {output_json}")
        print(f"CSV output: {output_csv}")
        return 0
    except Exception as exc:
        print("FRESH SEMANTIC REVALIDATION FAILED — no output should be used")
        print(f"{type(exc).__name__}: {exc}")
        from core.gemini_client import GeminiGenerationError

        if isinstance(exc, GeminiGenerationError):
            diagnostic_metadata.update({
                "status": "FAILED",
                "exception_type": type(exc).__name__,
                "exception_message": str(exc),
                "finish_reason": exc.finish_reason,
                "response_chars": (
                    len(exc.raw_response_text)
                    if exc.raw_response_text is not None else None
                ),
                "usage_metadata": exc.usage_metadata,
                "raw_response_file": None,
                "draft_modified": False,
                "workbook_modified": False,
                "zotero_modified": False,
            })

            try:
                if exc.raw_response_text is not None:
                    raw_path = unique_path(
                        draft_path.with_name(
                            draft_path.stem + "_gemini_raw_response.txt"
                        )
                    )
                    raw_path.write_text(
                        exc.raw_response_text,
                        encoding="utf-8"
                    )
                    diagnostic_metadata["raw_response_file"] = str(raw_path)

                diagnostic_path = unique_path(
                    draft_path.with_name(
                        draft_path.stem + "_gemini_diagnostics.json"
                    )
                )
                diagnostic_path.write_text(
                    json.dumps(
                        diagnostic_metadata,
                        ensure_ascii=False,
                        indent=2
                    ),
                    encoding="utf-8"
                )
                print(f"Diagnostics: {diagnostic_path}")
                if diagnostic_metadata["raw_response_file"]:
                    print(
                        f"Raw response: "
                        f"{diagnostic_metadata['raw_response_file']}"
                    )
            except OSError as diagnostic_error:
                print(
                    "WARNING: Could not save Gemini diagnostics: "
                    f"{diagnostic_error}"
                )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
