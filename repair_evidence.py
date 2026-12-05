"""Repair safe ellipsis evidence and revalidate a saved extraction draft.

Usage:
    python repair_evidence.py data/extraction_drafts/example.json
    python repair_evidence.py data/extraction_drafts/example.json --validate-only
    python repair_evidence.py data/extraction_drafts/example.json --text-file path/to/article.txt

The source JSON is never overwritten. Outputs are written beside it with the
suffix `_repaired` (or `_revalidated` in validate-only mode).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

from config import PROJECT_ROOT
from core.evidence_repair import repair_ellipsis_evidence
from core.exposure_schema import EXCEL_COLUMNS
from core.extraction_validator import validate_groups
from core.review_policy import annotate_groups_for_review


def _unique_output_path(path: Path) -> Path:
    if not path.exists():
        return path
    for counter in range(2, 1000):
        candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(f"Could not create a unique output file next to {path}")


def _resolve_text_path(draft_path: Path, metadata: dict[str, Any], override: str | None) -> Path:
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            candidate = (Path.cwd() / candidate).resolve()
        return candidate

    source_text = str(metadata.get("source_text_file", "")).strip()
    if not source_text:
        raise ValueError(
            "Draft metadata has no source_text_file. Supply --text-file explicitly."
        )
    candidate = Path(source_text).expanduser()
    if not candidate.is_absolute():
        # First use the project's recorded relative path; then try beside the draft.
        project_candidate = (PROJECT_ROOT / candidate).resolve()
        local_candidate = (draft_path.parent / candidate).resolve()
        candidate = project_candidate if project_candidate.exists() else local_candidate
    return candidate


def _write_csv(path: Path, groups: list[dict[str, Any]], validation: dict[str, Any]) -> None:
    fields = EXCEL_COLUMNS + ["Evidence_JSON", "Validation_Issues", "Review_Status"]
    validation_groups = validation.get("groups", [])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for index, group in enumerate(groups):
            row = {column: group.get(column, "") for column in EXCEL_COLUMNS}
            row["Evidence_JSON"] = json.dumps(group.get("evidence", []), ensure_ascii=False)
            group_report = validation_groups[index] if index < len(validation_groups) else {}
            row["Validation_Issues"] = " | ".join(group_report.get("issues", []))
            has_notes_flag = "HUMAN REVIEW REQUIRED" in str(group.get("Notes") or "")
            row["Review_Status"] = (
                "REVIEW_REQUIRED" if has_notes_flag
                else group_report.get("status", "REVIEW_REQUIRED")
            )
            writer.writerow(row)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Conservatively repair ellipsis evidence and revalidate an existing draft without Gemini."
    )
    parser.add_argument("draft_json", help="Path to an existing extraction draft JSON")
    parser.add_argument("--text-file", help="Path to the page-separated TXT extracted from the source PDF")
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Do not attempt any repairs; only revalidate the current JSON against the source TXT.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show deterministic repair candidates and validation, without writing output files.",
    )
    args = parser.parse_args()

    draft_path = Path(args.draft_json).expanduser().resolve()
    if not draft_path.is_file():
        print(f"ERROR: Draft JSON not found: {draft_path}")
        return 2

    try:
        payload = json.loads(draft_path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict):
            raise ValueError("Draft JSON root must be an object.")
        metadata = payload.get("metadata", {})
        result = payload.get("model_response", {})
        if not isinstance(metadata, dict) or not isinstance(result, dict):
            raise ValueError("Draft must contain object fields 'metadata' and 'model_response'.")
        groups = result.get("exposure_groups", [])
        if not isinstance(groups, list):
            raise ValueError("model_response.exposure_groups must be a list.")

        text_path = _resolve_text_path(draft_path, metadata, args.text_file)
        if not text_path.is_file():
            raise FileNotFoundError(
                f"Source TXT not found: {text_path}. Supply its location with --text-file."
            )
        article_text = text_path.read_text(encoding="utf-8-sig")

        if args.validate_only:
            updated_result = result
            audit: list[dict[str, Any]] = []
        else:
            updated_result, audit = repair_ellipsis_evidence(result, article_text)

        updated_groups = updated_result.get("exposure_groups", [])
        validation = validate_groups(updated_groups, article_text)
        prior_review_flags = payload.get("human_review_flags", [])
        if not isinstance(prior_review_flags, list):
            prior_review_flags = []
        review_flags, review_hard_issues = annotate_groups_for_review(
            updated_groups, validation, prior_flags=prior_review_flags
        )
        updated_payload = dict(payload)
        updated_payload["model_response"] = updated_result
        updated_payload["validation"] = validation
        updated_payload["human_review_flags"] = review_flags
        existing_hard_issues = updated_payload.get("review_hard_issues", [])
        if not isinstance(existing_hard_issues, list):
            existing_hard_issues = []
        updated_payload["review_hard_issues"] = list(dict.fromkeys(
            [str(item) for item in existing_hard_issues + review_hard_issues]
        ))
        # Quote-location success does not verify semantic support; keep the human gate on.
        updated_payload["human_review_required"] = True
        updated_payload["evidence_repair"] = {
            "mode": "validate_only" if args.validate_only else "conservative_deterministic_repair",
            "source_txt": str(text_path),
            "repair_count": sum(1 for item in audit if item.get("action") == "repaired_unique_methods_excerpt"),
            "audit": audit,
            "semantic_support_verified": False,
            "note": (
                "Only unique, exact Methods-page excerpts for ellipsis-based duration evidence "
                "may be replaced automatically. Extracted values are never changed. Quote location "
                "does not establish semantic support; human review remains mandatory."
            ),
        }

        print("Zotero AI Extractor — Evidence Repair & Revalidation")
        print("Mode: LOCAL ONLY; no Gemini API call; source PDF, Zotero, and master workbook are not modified")
        print(f"Draft: {draft_path}")
        print(f"Source text: {text_path}")
        print(f"Exposure groups: {len(updated_groups)}")
        if args.validate_only:
            print("Repair: disabled (--validate-only)")
        else:
            repaired_count = updated_payload["evidence_repair"]["repair_count"]
            print(f"Evidence items repaired: {repaired_count}")
            for item in audit:
                if item.get("action") == "repaired_unique_methods_excerpt":
                    print(
                        f"- Group {item['group_index']} / {item['field']}: "
                        f"page {item['old_page']} -> {item['new_page']}"
                    )
                else:
                    print(
                        f"- Group {item['group_index']} / {item['field']}: "
                        "left unchanged for human review"
                    )

        print(f"Groups with all quotes located: {validation['groups_with_all_quotes_located']}/{validation['group_count']}")
        print(f"Quote-location status: {validation['overall_status']}")
        print(f"Human-review flags written to Notes: {len(review_flags)}")
        if review_hard_issues:
            print("Scope/evidence hard issues retained separately:")
            for issue in review_hard_issues:
                print(f"- {issue}")
        print("Semantic support: NOT VERIFIED; human review remains mandatory.")
        if validation.get("issues"):
            print("\nRemaining validation issues:")
            for issue in validation["issues"][:20]:
                group_number = issue.get("group_index")
                prefix = f"Group {group_number}: " if group_number else "General: "
                print(f"- {prefix}{issue['issue']}")
            if len(validation["issues"]) > 20:
                print(f"... and {len(validation['issues']) - 20} additional issue(s).")

        if args.dry_run:
            print("\nDRY RUN: no output files were written.")
            return 0

        suffix = "_revalidated" if args.validate_only else "_repaired"
        output_json = _unique_output_path(draft_path.with_name(draft_path.stem + suffix + ".json"))
        output_csv = _unique_output_path(output_json.with_suffix(".csv"))
        output_json.write_text(
            json.dumps(updated_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        _write_csv(output_csv, updated_groups, validation)
        print(f"\nJSON output: {output_json}")
        print(f"CSV output: {output_csv}")
        print("Original draft was preserved. Supported extracted values were not rewritten.")
        print("Missing optional values may be normalized to NR; review reasons are recorded in Notes.")
        print("Do not merge into the master workbook until explicit human approval and fresh revalidation.")
        return 0 if validation["overall_status"] == "QUOTE_LOCATION_PASS" else 1

    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print("EVIDENCE REPAIR FAILED")
        print(f"{type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
