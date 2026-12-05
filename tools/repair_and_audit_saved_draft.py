"""Targeted, page-verified evidence repair for saved In-vivo-only drafts.

Supported current pilot drafts:
- S0028: correct Polymer_Type evidence for T1-T3 and replace the T4
  Co_Exposure ellipsis with a contiguous control-comparator excerpt.
- S0031: replace the T3/T4 Polymer_Type ellipsis with a direct article excerpt
  explicitly identifying aged polystyrene nanoplastics.

The utility writes a NEW JSON and CSV; it never modifies the source draft,
PDF, Zotero library, or Main-Excel.xlsx. It does not run the workbook-level
uniqueness/import transaction, so output is never auto-import eligible.

Run from project root:
  python .\\tools\\repair_and_audit_saved_draft.py .\\data\\extraction_drafts\\<draft>.json

Use --quote-only for local validation without a Gemini call.
"""
from __future__ import annotations

import argparse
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
from core.extraction_validator import _normalize_for_match, split_pages, validate_groups  # noqa: E402
from core.exposure_schema import EXCEL_COLUMNS  # noqa: E402
from core.exposure_scope import normalize_exposure_model  # noqa: E402
from core.semantic_auditor import run_semantic_audit  # noqa: E402

REPAIR_RULES: dict[str, list[dict[str, Any]]] = {
    "S0028": [
        {
            "treatment_id": f"S0028_T{i}",
            "field": "Polymer_Type",
            "page": 3,
            "quote": "PS-MPs",
            "expected_old_contains": "Control fish were treated with the same food",
            "reason": "Replace control-arm comparator text incorrectly assigned as Polymer_Type evidence with the literal polymer-particle identifier.",
        }
        for i in (1, 2, 3)
    ] + [
        {
            "treatment_id": "S0028_T4",
            "field": "Co_Exposure",
            "page": 3,
            "quote": (
                "control zebrafish (3 aquariums, 30 individuals each) were fed for 21 days "
                "the same amount of food lacking PS-MPs."
            ),
            "expected_old_contains": "...",
            "reason": "Replace ellipsis with the contiguous, page-verified comparator sentence already established for this saved draft.",
        }
    ],
    "S0031": [
        {
            "treatment_id": f"S0031_T{i}",
            "field": "Polymer_Type",
            "page": 1,
            "expected_old_page": 2,
            "allow_page_correction_if_unique": True,
            "quote": "aged polystyrene nanoplastics (PSNPs)",
            "expected_old_contains": "...",
            "reason": "Replace non-contiguous Polymer_Type evidence with an exact abstract excerpt explicitly naming aged polystyrene nanoplastics; update the citation from page 2 to page 1 only because the exact replacement is uniquely located on page 1.",
        }
        for i in (3, 4)
    ],
}


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 1000):
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not create unique output next to {path}")


def resolve_source_text(metadata: dict[str, Any], draft_path: Path) -> Path:
    source_value = str(metadata.get("source_text_file", "")).strip()
    if not source_value:
        raise ValueError("Draft metadata.source_text_file is missing.")
    candidate = Path(source_value.replace("\\", "/")).expanduser()
    if not candidate.is_absolute():
        project_candidate = (PROJECT_ROOT / candidate).resolve()
        draft_candidate = (draft_path.parent / candidate).resolve()
        candidate = project_candidate if project_candidate.is_file() else draft_candidate
    if not candidate.is_file():
        raise FileNotFoundError(f"Source text file not found: {candidate}")
    return candidate


def find_evidence(group: dict[str, Any], field: str) -> dict[str, Any]:
    evidence = group.get("evidence")
    if not isinstance(evidence, list):
        raise ValueError(f"{group.get('Treatment_ID')}: evidence is not a list.")
    matches = [e for e in evidence if isinstance(e, dict) and str(e.get("field", "")).strip() == field]
    if len(matches) != 1:
        raise ValueError(
            f"{group.get('Treatment_ID')}: expected exactly one {field} evidence item; found {len(matches)}."
        )
    return matches[0]


def apply_targeted_repairs(study_id: str, groups: list[dict[str, Any]], article_text: str) -> list[dict[str, Any]]:
    if study_id not in REPAIR_RULES:
        raise ValueError(f"No targeted repair rules for {study_id!r}; supported studies: {', '.join(REPAIR_RULES)}.")
    pages = split_pages(article_text)
    repair_log: list[dict[str, Any]] = []
    by_id = {str(g.get("Treatment_ID", "")).strip(): g for g in groups}
    if len(by_id) != len(groups):
        raise ValueError("Treatment_ID values are missing or duplicated in the saved draft.")

    for rule in REPAIR_RULES[study_id]:
        tid, field, page_no = rule["treatment_id"], rule["field"], int(rule["page"])
        if tid not in by_id:
            raise ValueError(f"Expected treatment {tid} was not found in the saved In-vivo groups.")
        group = by_id[tid]
        if normalize_exposure_model(group.get("Exposure_Model")) != "In vivo":
            raise ValueError(f"Refusing to repair {tid}: Exposure_Model is not In vivo.")
        if page_no not in pages:
            raise ValueError(f"Source text does not contain page {page_no} for {tid}/{field}.")

        item = find_evidence(group, field)
        old_quote = str(item.get("quote", ""))
        old_page = item.get("page")
        target_quote = str(rule["quote"])

        # Idempotent if the exact replacement is already present at the expected page.
        if old_quote == target_quote and str(old_page) == str(page_no):
            repair_log.append({
                "treatment_id": tid, "field": field, "old_quote": old_quote,
                "new_quote": target_quote, "old_page": old_page, "new_page": page_no,
                "action": "already_repaired_no_change", "quote_location_precheck": "PASS",
                "reason": rule["reason"],
            })
            continue

        expected = str(rule["expected_old_contains"])
        if expected not in old_quote:
            raise ValueError(
                f"Refusing unexpected evidence change for {tid}/{field}. "
                f"Expected old quote to contain {expected!r}; got {old_quote!r}."
            )
        expected_old_page = int(rule.get("expected_old_page", page_no))
        if int(old_page) != expected_old_page:
            raise ValueError(
                f"Refusing unexpected old page for {tid}/{field}: expected {expected_old_page}, got {old_page!r}."
            )
        normalized_target = _normalize_for_match(target_quote)
        if normalized_target not in _normalize_for_match(pages[page_no]):
            raise ValueError(
                f"Target quote for {tid}/{field} is not found verbatim/normalized on page {page_no}; no output written."
            )
        if int(old_page) != page_no:
            other_matches = [
                number for number, page_text in pages.items()
                if number != page_no and normalized_target in _normalize_for_match(page_text)
            ]
            if other_matches:
                raise ValueError(
                    f"Target quote for {tid}/{field} is not unique to page {page_no}; also found on page(s) {other_matches}."
                )
            if not rule.get("allow_page_correction_if_unique", False):
                raise ValueError(
                    f"Refusing to change page for {tid}/{field}: old page {old_page}, target page {page_no}."
                )

        item["quote"] = target_quote
        item["page"] = page_no
        repair_log.append({
            "treatment_id": tid,
            "field": field,
            "old_quote": old_quote,
            "new_quote": target_quote,
            "old_page": old_page,
            "new_page": page_no,
            "action": "replaced_with_exact_page_verified_excerpt",
            "quote_location_precheck": "PASS",
            "reason": rule["reason"],
        })
    return repair_log


def write_csv(path: Path, groups: list[dict[str, Any]], validation: dict[str, Any],
              semantic_passed: bool, semantic_issues: list[str], structural_issues: list[str]) -> None:
    fields = EXCEL_COLUMNS + ["Evidence_JSON", "Quote_Location_Status", "Semantic_Audit_Status", "Review_Issues"]
    validation_groups = validation.get("groups", [])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for index, group in enumerate(groups):
            row = {col: group.get(col, "") for col in EXCEL_COLUMNS}
            row["Evidence_JSON"] = json.dumps(group.get("evidence", []), ensure_ascii=False)
            row["Quote_Location_Status"] = validation_groups[index].get("status", "REVIEW_REQUIRED") if index < len(validation_groups) else "REVIEW_REQUIRED"
            row["Semantic_Audit_Status"] = "PASS" if semantic_passed else "REVIEW_REQUIRED"
            row["Review_Issues"] = " | ".join(semantic_issues + structural_issues)
            writer.writerow(row)


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair known field-evidence defects in saved S0028/S0031 In-vivo drafts and re-audit.")
    parser.add_argument("draft_json", help="Path to a saved S0028 or S0031 batch JSON")
    parser.add_argument("--quote-only", action="store_true", help="Run repairs and local validations without calling Gemini")
    args = parser.parse_args()

    draft_path = Path(args.draft_json).expanduser().resolve()
    if not draft_path.is_file():
        print(f"ERROR: Draft JSON not found: {draft_path}")
        return 2

    try:
        payload = json.loads(draft_path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("Draft JSON root must be an object.")
        metadata = payload.get("metadata")
        model_response = payload.get("model_response")
        if not isinstance(metadata, dict) or not isinstance(model_response, dict):
            raise ValueError("Draft must contain object fields metadata and model_response.")
        study_id = str(metadata.get("study_id", "")).strip()
        if study_id not in REPAIR_RULES:
            raise ValueError(f"Unsupported study {study_id!r}; utility supports S0028 and S0031 only.")
        groups = model_response.get("exposure_groups")
        if not isinstance(groups, list) or not groups:
            raise ValueError("Draft has no model_response.exposure_groups records.")

        # Confirm the batch already classified this article/group set under the in-vivo-only policy.
        scope = payload.get("exposure_scope_filter")
        if not isinstance(scope, dict):
            scope = model_response.get("exposure_scope_filter")
        if not isinstance(scope, dict) or scope.get("policy") != "IN_VIVO_ONLY" or scope.get("overall_status") != "PASS":
            raise ValueError("The saved draft does not contain a passing IN_VIVO_ONLY scope report.")
        if int(scope.get("in_vivo_group_count", -1)) != len(groups) or int(scope.get("unresolved_group_count", -1)) != 0:
            raise ValueError("Saved scope report does not match the retained In-vivo groups; refusing repair.")
        non_in_vivo = [g.get("Treatment_ID") for g in groups if normalize_exposure_model(g.get("Exposure_Model")) != "In vivo"]
        if non_in_vivo:
            raise ValueError(f"Non-In-vivo groups are present in the retained export set: {non_in_vivo}")

        source_text_path = resolve_source_text(metadata, draft_path)
        article_text = source_text_path.read_text(encoding="utf-8-sig")
        catalog = metadata.get("catalog_metadata_fields")
        if not isinstance(catalog, dict):
            raise ValueError("metadata.catalog_metadata_fields is missing or invalid.")
        for group in groups:
            group["Species"] = str(catalog.get("Species") or "NR").strip() or "NR"
            group["Life_Stage"] = str(catalog.get("Life_Stage") or "NR").strip() or "NR"

        repairs = apply_targeted_repairs(study_id, groups, article_text)
        repair_history = model_response.get("evidence_repair_log", [])
        if not isinstance(repair_history, list):
            repair_history = []
        repair_history.extend(repairs)
        model_response["evidence_repair_log"] = repair_history

        validation = validate_groups(groups, article_text)
        structural_issues = validate_group_structure(study_id, groups)
        if validation.get("overall_status") != "QUOTE_LOCATION_PASS":
            semantic_audit, semantic_passed = None, False
            semantic_issues = ["Second-pass semantic audit was not run because quote-location validation did not pass."]
        elif structural_issues:
            semantic_audit, semantic_passed = None, False
            semantic_issues = ["Second-pass semantic audit was not run because structural validation did not pass."]
        elif args.quote_only:
            semantic_audit, semantic_passed = None, False
            semantic_issues = ["Quote-only mode: Gemini semantic audit was not run."]
        else:
            if not AI_API_KEY:
                raise ValueError("AI_API_KEY is missing from local .env; use --quote-only for offline validation.")
            from core.gemini_client import GeminiJSONClient
            with GeminiJSONClient(AI_API_KEY, AI_MODEL, provider=AI_PROVIDER, base_url=AI_BASE_URL or None) as gemini:
                semantic_audit, semantic_passed, semantic_issues = run_semantic_audit(
                    gemini, article_text, str(metadata.get("article_title", "")),
                    str(metadata.get("doi", "")), study_id, groups,
                )

        scope_passed = scope.get("overall_status") == "PASS" and len(groups) == int(scope.get("in_vivo_group_count", -1))
        all_local_and_semantic_gates = (
            scope_passed and validation.get("overall_status") == "QUOTE_LOCATION_PASS"
            and semantic_passed and not structural_issues and bool(groups)
        )

        out_payload = dict(payload)
        out_payload["model_response"] = model_response
        out_payload["quote_location_validation"] = validation
        out_payload["semantic_audit"] = semantic_audit
        out_payload["semantic_audit_passed"] = semantic_passed
        out_payload["semantic_audit_issues"] = semantic_issues
        out_payload["structural_issues"] = structural_issues
        out_payload["auto_import_eligible"] = False
        out_payload["automatic_gates_passed"] = all_local_and_semantic_gates
        out_payload["import_result"] = None
        out_payload["human_review_recommended"] = True
        out_payload["saved_draft_repair"] = {
            "utility": "repair_and_audit_saved_draft.py",
            "utility_version": "1.4.5-targeted-repair-2",
            "source_text": str(source_text_path),
            "repairs": repairs,
            "scope_policy": "IN_VIVO_ONLY",
            "scope_passed": scope_passed,
            "quote_location_status": validation.get("overall_status"),
            "semantic_audit_passed": semantic_passed,
            "semantic_audit_issues": semantic_issues,
            "structural_issues": structural_issues,
            "automatic_gates_passed": all_local_and_semantic_gates,
            "workbook_level_duplicate_guard_run": False,
            "workbook_modified": False,
            "auto_import_eligible": False,
        }

        suffix = "_quote_only" if args.quote_only else "_repaired_audited"
        output_json = unique_path(draft_path.with_name(draft_path.stem + suffix + ".json"))
        output_csv = unique_path(output_json.with_suffix(".csv"))
        output_json.write_text(json.dumps(out_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        write_csv(output_csv, groups, validation, semantic_passed, semantic_issues, structural_issues)

        print("Zotero AI Extractor — Targeted Saved-Draft Repair & Audit")
        print("Mode: LOCAL DRAFT COPY; source PDF, Zotero, and Main-Excel.xlsx are not modified")
        print(f"Study_ID: {study_id}")
        print(f"Draft: {draft_path}")
        print(f"Source text: {source_text_path}")
        print(f"Targeted repairs applied/already applied: {len(repairs)}")
        for repair in repairs:
            print(f"  {repair['treatment_id']} / {repair['field']} page {repair['new_page']}: {repair['action']}")
        print(f"Scope: {'PASS' if scope_passed else 'REVIEW_REQUIRED'} ({len(groups)} retained In-vivo groups)")
        print(f"Quote-location: {validation.get('overall_status')} ({validation.get('groups_with_all_quotes_located')}/{validation.get('group_count')} groups)")
        print(f"Structural validation: {'PASS' if not structural_issues else 'REVIEW_REQUIRED'}")
        print(f"Semantic audit: {'NOT RUN' if semantic_audit is None else ('PASS' if semantic_passed else 'REVIEW_REQUIRED')}")
        for issue in semantic_issues + structural_issues:
            print(f"- {issue}")
        print(f"Quote/scope/structural/semantic gates: {'PASS' if all_local_and_semantic_gates else 'REVIEW_REQUIRED'}")
        print("Workbook-level duplicate guard: NOT RUN")
        print("Auto-import: NOT ELIGIBLE from this standalone utility")
        print(f"JSON output: {output_json}")
        print(f"CSV output: {output_csv}")
        print("Original draft preserved. Master workbook not modified. Human review is still recommended.")
        return 0 if validation.get("overall_status") == "QUOTE_LOCATION_PASS" and not structural_issues else 1

    except Exception as exc:
        print("SAVED DRAFT REPAIR FAILED")
        print(f"{type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
