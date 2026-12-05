"""Safely import already validated saved drafts without calling Zotero or Gemini.

Default mode is dry-run. Use --commit to write to the selected workbook.
Each Study_ID is imported atomically as one complete set of treatment rows.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.exposure_schema import EXCEL_COLUMNS
from core.review_policy import annotate_groups_for_review
from core.processing_state import ProcessingState
from core.workbook_manager import (
    WorkbookImportError,
    append_exposure_rows,
    create_workbook_backup,
    load_workbook_snapshot,
)

ROOT = Path(__file__).resolve().parent
DRAFT_DIR = ROOT / "data" / "extraction_drafts"


def _load_drafts(draft_dir: Path) -> dict[str, list[tuple[Path, dict[str, Any]]]]:
    """Load every valid draft per Study_ID; never choose a version implicitly."""
    grouped: dict[str, list[tuple[Path, dict[str, Any]]]] = defaultdict(list)
    for path in sorted(draft_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        sid = str(payload.get("metadata", {}).get("study_id", "")).strip()
        if sid:
            grouped[sid].append((path, payload))
    return dict(grouped)


def _study_number(study_id: str) -> int | None:
    match = re.fullmatch(r"S(\d+)", str(study_id).strip(), flags=re.IGNORECASE)
    return int(match.group(1)) if match else None


def _normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    try:
        number = float(text)
        if number.is_integer():
            return str(int(number))
        return format(number, ".15g")
    except (TypeError, ValueError):
        return text


def _quote_validation_for_review(
    payload: dict[str, Any], groups: list[dict[str, Any]]
) -> tuple[dict[str, Any], str | None]:
    """Return current-format quote validation, adapting complete legacy records.

    Legacy ``validation`` records are accepted only when their overall/group
    statuses, group indexes, and required fields are structurally valid.
    Their ``issues`` are preserved verbatim; ``quote_located_fields`` is
    deliberately not treated as ``field_issues``.
    """
    current = payload.get("quote_location_validation")
    if current is not None:
        if not isinstance(current, dict):
            return {}, "Current quote_location_validation is malformed."
        return current, None

    legacy = payload.get("validation")
    if legacy is None:
        return {}, None  # annotate_groups_for_review will hard-block missing groups.
    if not isinstance(legacy, dict):
        return {}, "Legacy quote validation is malformed."

    overall_status = str(legacy.get("overall_status", "")).strip().upper()
    if overall_status == "PENDING_REVALIDATION":
        return {}, "Legacy quote validation is pending revalidation."
    if overall_status not in {"QUOTE_LOCATION_PASS", "REVIEW_REQUIRED"}:
        return {}, f"Legacy quote validation has unsupported status {overall_status!r}."

    summaries = legacy.get("groups")
    if not isinstance(summaries, list) or len(summaries) != len(groups):
        received = len(summaries) if isinstance(summaries, list) else "invalid"
        return {}, (
            "Legacy quote-validation group count does not match retained groups "
            f"(expected {len(groups)}, received {received})."
        )

    normalized_summaries: list[dict[str, Any]] = []
    group_review_found = False
    for index, summary in enumerate(summaries, start=1):
        if not isinstance(summary, dict):
            return {}, f"Legacy quote-validation summary for group {index} is malformed."

        try:
            group_index = int(summary.get("group_index"))
        except (TypeError, ValueError):
            return {}, f"Legacy quote-validation group {index} has an invalid group_index."
        if group_index != index:
            return {}, (
                f"Legacy quote-validation group index mismatch: expected {index}, "
                f"received {group_index}."
            )

        status = str(summary.get("status", "")).strip().upper()
        if status == "PENDING_REVALIDATION":
            return {}, f"Legacy quote validation for group {index} is pending revalidation."
        if status not in {"QUOTE_LOCATION_PASS", "REVIEW_REQUIRED"}:
            return {}, f"Legacy quote validation for group {index} has unsupported status {status!r}."

        located_fields = summary.get("quote_located_fields")
        issues = summary.get("issues")
        if not isinstance(located_fields, list) or not all(
            isinstance(field, str) for field in located_fields
        ):
            return {}, f"Legacy quote_located_fields for group {index} is malformed."
        if not isinstance(issues, list) or not all(
            isinstance(issue, str) for issue in issues
        ):
            return {}, f"Legacy quote issues for group {index} are malformed."

        preserved_issues = list(issues)
        if status == "REVIEW_REQUIRED":
            group_review_found = True
            if not preserved_issues:
                preserved_issues.append(
                    "Legacy quote validation marked this group REVIEW_REQUIRED "
                    "without a specific issue; human review is required."
                )

        normalized_summaries.append({"issues": preserved_issues, "field_issues": {}})

    top_level_issues = legacy.get("issues", [])
    if not isinstance(top_level_issues, list) or not all(
        isinstance(issue, str) for issue in top_level_issues
    ):
        return {}, "Legacy top-level quote-validation issues are malformed."

    # Top-level issues are usually a roll-up of group issues. Preserve any
    # additional issue only when it identifies a specific group; otherwise
    # block rather than guessing which treatment row it belongs to.
    for issue in top_level_issues:
        if any(issue in summary["issues"] for summary in normalized_summaries):
            continue
        match = re.match(r"^\s*Group\s+(\d+)\s*:\s*(.*)$", issue, flags=re.IGNORECASE)
        if not match:
            return {}, "Legacy quote-validation contains an unassigned top-level issue."
        index = int(match.group(1))
        if not 1 <= index <= len(normalized_summaries):
            return {}, f"Legacy quote-validation issue references invalid group {index}."
        normalized_summaries[index - 1]["issues"].append(match.group(2) or issue)

    if overall_status == "REVIEW_REQUIRED" and not group_review_found:
        # Preserve the top-level review state instead of silently treating it as PASS.
        normalized_summaries[0]["issues"].append(
            "Legacy overall quote validation is REVIEW_REQUIRED; human review is required."
        )

    return {"groups": normalized_summaries}, None


def _draft_block_reason(payload: dict[str, Any], sid: str, catalog_record: dict[str, Any] | None = None) -> str | None:
    scope = payload.get("exposure_scope_filter") or {}
    model = payload.get("model_response") or {}
    groups = model.get("exposure_groups") or []
    if groups:
        quote_validation, quote_validation_error = _quote_validation_for_review(payload, groups)
        if quote_validation_error:
            return quote_validation_error

        flags, revalidation_hard_issues = annotate_groups_for_review(
            groups,
            quote_validation,
            prior_flags=payload.get("human_review_flags") or [],
        )
        payload["human_review_flags"] = flags

        if revalidation_hard_issues:
            return (
                "Draft revalidation found hard issues: "
                + "; ".join(revalidation_hard_issues)
            )
    if payload.get("auto_import_eligible") is not True:
        return "Draft auto_import_eligible is not true."
    if scope.get("overall_status") != "PASS" or int(scope.get("unresolved_group_count", 0) or 0) != 0:
        return "Exposure scope is not a fully resolved PASS."
    if payload.get("semantic_gate_passed_with_review_policy") is not True:
        return "Semantic gate did not pass."
    if payload.get("structural_issues"):
        return "Draft contains hard structural issues."
    if not groups:
        return "Draft contains no exposure groups."
    if model.get("multi_species_extraction"):
        if model.get("multi_species_status") != "PASS" or model.get("multi_species_issues"):
            return "Multi-species extraction did not pass for every catalog species."
        reports = model.get("species_extraction_reports") or []
        expected = len([x for x in str(payload.get("metadata", {}).get("catalog_metadata_fields", {}).get("Species", "")).split(";") if x.strip()])
        if expected and len(reports) != expected:
            return "Multi-species report count does not match Studies species count."
        if any(r.get("failure") or r.get("scope_status") != "PASS" for r in reports if isinstance(r, dict)):
            return "At least one species report is failed or unresolved."
    for row in groups:
        if str(row.get("Study_ID", "")).strip() != sid:
            return "Draft group Study_ID mismatch."
        # Species/Common_Name in Studies are authoritative metadata. Never compare
        # them with Gemini's internal Focal_Organism field or use that comparison
        # as an import gate. The exported Species/Life_Stage values are sourced
        # directly from the workbook in _rows_for_import().
    # Every field-level review flag must already be represented in its row Notes.
    for flag in payload.get("human_review_flags", []) or []:
        index = int(flag.get("group_index", 0) or 0)
        if 1 <= index <= len(groups):
            if "HUMAN REVIEW REQUIRED" not in str(groups[index - 1].get("Notes", "")).upper():
                return f"Review flag for group {index} is not preserved in Notes."
    return None


def _is_canonical_workbook(workbook: Path) -> bool:
    """Only the production workbook is allowed to update the production SQLite state."""
    return Path(workbook).resolve() == (ROOT / "data" / "Main-Excel.xlsx").resolve()


def _reconcile_processing_state(
    snapshot: dict[str, Any], state: ProcessingState, *, commit: bool
) -> tuple[int, list[str]]:
    """Reconcile eligible SQLite records already fully represented in the workbook.

    A record is reconciled only when all expected Treatment_IDs are present.
    """
    eligible_statuses = {
        "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED",
        "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED",
    }
    existing_studies = set(snapshot.get("existing_study_ids", set()))
    existing_treatments = set(snapshot.get("existing_treatment_ids", set()))
    reconciled = 0
    messages: list[str] = []

    for record in state.articles():
        sid = str(record.get("study_id", "")).strip()
        old_status = str(record.get("status", "")).strip().upper()
        if not sid or old_status not in eligible_statuses or sid not in existing_studies:
            continue

        raw_expected = record.get("expected_treatment_ids") or "[]"
        try:
            expected = json.loads(raw_expected) if isinstance(raw_expected, str) else raw_expected
        except (TypeError, json.JSONDecodeError):
            messages.append(f"SKIP {sid}: expected_treatment_ids is malformed in SQLite.")
            continue
        if not isinstance(expected, list) or not expected:
            messages.append(f"SKIP {sid}: no expected Treatment_IDs are recorded in SQLite.")
            continue
        expected_ids = {str(value).strip() for value in expected if str(value).strip()}
        if not expected_ids or not expected_ids.issubset(existing_treatments):
            missing = sorted(expected_ids - existing_treatments)
            messages.append(f"SKIP {sid}: workbook is missing expected Treatment_ID(s): {', '.join(missing)}")
            continue

        new_status = (
            "IMPORTED_WITH_HUMAN_REVIEW_NOTES"
            if old_status == "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"
            else "IMPORTED"
        )
        if commit:
            state.upsert(
                sid, new_status, current_stage="COMPLETE", import_status="IMPORTED",
                last_error=None, error_type=None, http_status=None, next_retry_at=None,
            )
            messages.append(f"SYNCED {sid}: {old_status} -> {new_status}")
        else:
            messages.append(f"WOULD SYNC {sid}: {old_status} -> {new_status}")
        reconciled += 1

    return reconciled, messages


def _rows_for_import(payload: dict[str, Any], catalog_record: dict[str, Any]) -> list[dict[str, Any]]:
    """Build rows while sourcing Species/Life_Stage only from Studies."""
    groups = payload["model_response"]["exposure_groups"]
    return [
        {
            **{column: group.get(column, "") for column in EXCEL_COLUMNS},
            "Species": catalog_record.get("species", ""),
            "Life_Stage": catalog_record.get("life_stage", ""),
            "Exposure_Model": group.get("Exposure_Model", ""),
            "Focal_Organism": group.get("Focal_Organism", ""),
            "Focal_Organism_Class": group.get("Focal_Organism_Class", ""),
        }
        for group in groups
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Import saved, validated drafts without calling external APIs.")
    parser.add_argument("--workbook", type=Path, default=ROOT / "data" / "Main-Excel.xlsx")
    parser.add_argument("--draft-dir", type=Path, default=DRAFT_DIR)
    parser.add_argument("--start", help="First Study_ID to inspect, e.g. S0028 (inclusive).")
    parser.add_argument("--end", help="Last Study_ID to inspect, e.g. S0145 (inclusive).")
    parser.add_argument("--commit", action="store_true", help="Actually write eligible drafts to the selected workbook; default is dry-run.")
    parser.add_argument(
        "--sync-state-from-workbook", action="store_true",
        help="Reconcile stale SQLite import statuses against the canonical Main-Excel.xlsx; use --commit to update SQLite.",
    )
    args = parser.parse_args()
    workbook = args.workbook if args.workbook.is_absolute() else ROOT / args.workbook
    draft_dir = args.draft_dir if args.draft_dir.is_absolute() else ROOT / args.draft_dir
    if args.sync_state_from_workbook:
        if not _is_canonical_workbook(workbook):
            parser.error("--sync-state-from-workbook is restricted to data/Main-Excel.xlsx; test workbooks must not alter production SQLite state.")
        snapshot = load_workbook_snapshot(workbook)
        state = ProcessingState(ROOT / "data" / "processing_state.sqlite3")
        count, messages = _reconcile_processing_state(snapshot, state, commit=args.commit)
        print(f"Workbook: {workbook}")
        print(f"SQLite state reconciliation candidates: {count}")
        for message in messages:
            print(f"  {message}")
        if args.commit:
            print(f"SQLite state updated for {count} article(s). Workbook was not modified.")
        else:
            print("DRY-RUN ONLY: SQLite was not modified. Add --commit to apply the state reconciliation.")
        return 0

    snapshot = load_workbook_snapshot(workbook)
    grouped_drafts = _load_drafts(draft_dir)
    start_num = _study_number(args.start) if args.start else None
    end_num = _study_number(args.end) if args.end else None
    if args.start and start_num is None:
        parser.error("--start must use the format S followed by digits, e.g. S0028.")
    if args.end and end_num is None:
        parser.error("--end must use the format S followed by digits, e.g. S0145.")
    if start_num is not None and end_num is not None and start_num > end_num:
        parser.error("--start must be less than or equal to --end.")

    grouped_drafts = {
        sid: versions for sid, versions in grouped_drafts.items()
        if (start_num is None or (_study_number(sid) is not None and _study_number(sid) >= start_num))
        and (end_num is None or (_study_number(sid) is not None and _study_number(sid) <= end_num))
    }
    candidates: list[tuple[str, Path, dict[str, Any], list[dict[str, Any]]]] = []
    blocked: list[dict[str, str]] = []
    already_complete: list[str] = []
    catalog_by_id = {row["study_id"]: row for row in snapshot["catalog"]}
    for sid, versions in sorted(grouped_drafts.items()):
        if len(versions) != 1:
            filenames = ", ".join(path.name for path, _ in versions)
            blocked.append({
                "study_id": sid, "draft": filenames,
                "reason": f"Multiple draft versions found ({len(versions)}); automatic version selection is disabled.",
            })
            continue

        path, payload = versions[0]
        catalog_record = catalog_by_id.get(sid)
        if not catalog_record:
            blocked.append({"study_id": sid, "draft": str(path), "reason": "Study_ID is absent from Studies catalog."})
            continue
        reason = _draft_block_reason(payload, sid, catalog_record)
        if reason:
            blocked.append({"study_id": sid, "draft": str(path), "reason": reason})
            continue

        rows = _rows_for_import(payload, catalog_record)
        treatment_ids = [str(row.get("Treatment_ID", "")).strip() for row in rows]
        if any(not value for value in treatment_ids):
            blocked.append({"study_id": sid, "draft": str(path), "reason": "One or more draft rows have no Treatment_ID."})
            continue
        if len(set(treatment_ids)) != len(treatment_ids):
            blocked.append({"study_id": sid, "draft": str(path), "reason": "Draft contains duplicate Treatment_ID values."})
            continue

        existing_for_study = set(snapshot.get("existing_treatment_ids_by_study", {}).get(sid, set()))
        expected_for_study = set(treatment_ids)
        if sid in snapshot["existing_study_ids"]:
            if existing_for_study != expected_for_study:
                missing = sorted(expected_for_study - existing_for_study)
                extra = sorted(existing_for_study - expected_for_study)
                details = []
                if missing:
                    details.append("missing from workbook: " + ", ".join(missing))
                if extra:
                    details.append("not present in this draft: " + ", ".join(extra))
                blocked.append({
                    "study_id": sid, "draft": str(path),
                    "reason": "PARTIAL/DIFFERENT treatment set; no partial import or automatic merge. " + "; ".join(details),
                })
                continue

            stored_rows = snapshot.get("existing_rows_by_treatment_id", {})
            differences: list[str] = []
            for row in rows:
                tid = str(row["Treatment_ID"]).strip()
                stored = stored_rows.get(tid)
                if stored is None:
                    differences.append(f"{tid}: row not readable from workbook")
                    continue
                for column in EXCEL_COLUMNS:
                    if _normalize_cell(stored.get(column)) != _normalize_cell(row.get(column)):
                        differences.append(f"{tid}.{column}")
            if differences:
                blocked.append({
                    "study_id": sid, "draft": str(path),
                    "reason": "CONFLICT: Treatment_IDs already exist but row contents differ: " + ", ".join(differences[:12]),
                })
            else:
                already_complete.append(sid)
            continue

        # A globally existing Treatment_ID owned by another Study_ID is a hard conflict.
        collisions = sorted(expected_for_study.intersection(snapshot.get("existing_treatment_ids", set())))
        if collisions:
            blocked.append({
                "study_id": sid, "draft": str(path),
                "reason": "Treatment_ID collision with another workbook row: " + ", ".join(collisions),
            })
            continue
        candidates.append((sid, path, payload, rows))

    print(f"Workbook: {workbook}")
    print(f"Saved drafts inspected in requested range: {len(grouped_drafts)} Study_ID(s)")
    print(f"Already complete and identical in Exposure_Groups: {len(already_complete)}")
    for sid in already_complete:
        print(f"  ALREADY COMPLETE {sid}: existing rows match the saved draft.")
    print(f"Eligible saved drafts: {len(candidates)}")
    print(f"Blocked drafts: {len(blocked)}")
    for sid, path, payload, rows in candidates:
        print(f"  READY {sid}: {len(rows)} treatment row(s) | {path.name}")
    for item in blocked:
        print(f"  BLOCK {item['study_id']}: {item['reason']}")
    if not args.commit:
        report_dir = ROOT / "data" / "operational_reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        report_path = report_dir / f"draft_import_dry_run_{stamp}.json"
        report = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "workbook": str(workbook),
            "range": {"start": args.start, "end": args.end},
            "draft_studies_inspected": len(grouped_drafts),
            "ready_to_import": [
                {"study_id": sid, "draft": str(path), "treatment_rows": len(rows)}
                for sid, path, _payload, rows in candidates
            ],
            "already_complete_identical": already_complete,
            "blocked_drafts": blocked,
            "note": "Dry-run only. No workbook or SQLite changes were made. No Zotero/Gemini requests were made.",
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("DRY-RUN ONLY: no workbook or SQLite changes were made.")
        print(f"Dry-run report: {report_path}")
        return 0
    if not candidates:
        print("No eligible saved drafts to import. No workbook changes were made.")
        return 0

    backup = create_workbook_backup(workbook)
    imported = 0
    failures: list[dict[str, str]] = []
    state_sync_failures: list[dict[str, str]] = []
    for sid, path, payload, rows in candidates:
        try:
            result = append_exposure_rows(workbook, rows, backup_path=backup, create_backup=False)
            imported += 1
            if _is_canonical_workbook(workbook):
                try:
                    state = ProcessingState(ROOT / "data" / "processing_state.sqlite3")
                    flags = payload.get("human_review_flags") or []
                    state_status = "IMPORTED_WITH_HUMAN_REVIEW_NOTES" if flags else "IMPORTED"
                    expected_ids = [row.get("Treatment_ID") for row in rows]
                    state.upsert(
                        sid, state_status, current_stage="COMPLETE", import_status=result.get("status"),
                        expected_treatment_ids=expected_ids, last_error=None, error_type=None,
                        http_status=None, next_retry_at=None,
                    )
                except sqlite3.Error as exc:
                    state_sync_failures.append({
                        "study_id": sid,
                        "reason": f"{type(exc).__name__}: {exc}",
                    })
                    print(f"  WARNING {sid}: Excel import succeeded but SQLite state sync failed: {exc}")
            print(f"  IMPORTED {sid}: {result['rows_added']} row(s), Excel rows {result['first_row']}-{result['last_row']}")
        except (WorkbookImportError, OSError, ValueError) as exc:
            failures.append({"study_id": sid, "draft": str(path), "reason": f"{type(exc).__name__}: {exc}"})
            print(f"  FAILED {sid}: {type(exc).__name__}: {exc}")
    report_dir = ROOT / "data" / "operational_reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "workbook": str(workbook), "backup": str(backup),
        "imported_studies": imported, "failed_studies": failures,
        "already_complete_studies": already_complete,
        "state_sync_failures": state_sync_failures,
        "blocked_drafts": blocked,
        "note": "Each Study_ID was imported as one atomic set of treatment rows. No Zotero/Gemini requests were made.",
    }
    report_path = report_dir / f"draft_import_{stamp}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Already complete and identical: {len(already_complete)}")
    print(f"Import report: {report_path}")
    print(f"Backup: {backup}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
