"""Batch-process missing studies using hard scope/design gates and uncertainty-aware Notes.

Default start is S0028. Treatment-field uncertainty is retained as a provisional candidate
with a HUMAN REVIEW REQUIRED note. Fish/in-vivo scope, design completeness, catalog metadata,
and workbook integrity remain hard gates.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    AI_PROVIDER,
    AI_BASE_URL,
    BATCH_DELAY_SECONDS,
    AI_API_KEY,
    AI_MODEL,
    PROJECT_ROOT,
    WORKBOOK_PATH,
    ZOTERO_BASE_URL,
    ZOTERO_REQUEST_TIMEOUT,
    ZOTERO_USER_ID,
)
from core.batch_utils import (
    BATCH_RULES_VERSION,
    apply_studies_catalog_metadata,
    build_zotero_indexes,
    choose_primary_pdf,
    make_treatment_ids,
    match_zotero_parent,
    validate_group_structure,
)
from core.exposure_extractor import build_extraction_prompt, run_extraction
from core.exposure_schema import EXCEL_COLUMNS
from core.pdf_extractor import extract_pdf_to_text
from core.semantic_auditor import (
    SEMANTIC_AUDIT_VERSION,
    run_semantic_audit,
    evaluate_semantic_audit_with_review_policy,
)
from core.processing_state import ProcessingState
from core.retry_manager import call_with_retry
from core.review_policy import (
    split_structural_issues, collect_quote_review_flags,
    normalize_blanks_and_collect_flags, apply_review_flags_to_notes,
)
from core.workbook_manager import (
    WorkbookContractError,
    WorkbookImportError,
    append_exposure_rows,
    create_workbook_backup,
    load_workbook_snapshot,
    write_catalog_json,
)
from core.zotero_overrides import load_zotero_parent_overrides, resolve_zotero_parent, validate_expected_attachment
from core.zotero_connector import (
    ZoteroAttachmentUnavailableError,
    ZoteroConnectionError,
    ZoteroLocalClient,
    ZoteroResourceNotFoundError,
)

# Only parent bibliographic records are needed for DOI/title matching. Fetching
# every attachment, note, and child item from Zotero is unnecessarily slow.
ZOTERO_BIBLIOGRAPHIC_ITEM_TYPES = "journalArticle || preprint || conferencePaper"


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return (cleaned or "unassigned")[:60]


def _pdfs_from_children(children: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pdfs = []
    for child in children:
        data = child.get("data") if isinstance(child.get("data"), dict) else {}
        filename = str(data.get("filename") or "")
        content_type = str(data.get("contentType") or "").lower()
        if data.get("itemType") == "attachment" and (
            content_type == "application/pdf" or filename.lower().endswith(".pdf")
        ):
            pdfs.append(child)
    return pdfs


def _write_draft(
    study: dict[str, str], parent_key: str, attachment_key: str, pdf_path: Path,
    pdf_result: Any, model_result: dict[str, Any], location_validation: dict[str, Any],
    semantic_audit: dict[str, Any] | None, semantic_passed: bool,
    semantic_issues: list[str], structural_issues: list[str], import_result: dict[str, Any] | None,
    batch_run_id: str, *, semantic_gate_passed: bool = False,
    review_flags: list[dict[str, Any]] | None = None,
    auto_import_eligible: bool = False,
) -> tuple[Path, Path]:
    output_dir = PROJECT_ROOT / "data" / "extraction_drafts"
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{_safe_name(study['study_id'])}_{_safe_name(attachment_key)}_exposure_batch_{_safe_name(batch_run_id)}"
    json_path = output_dir / f"{stem}.json"
    csv_path = output_dir / f"{stem}.csv"

    scope_report = model_result.get("exposure_scope_filter", {})
    review_flags = review_flags or []
    eligible = bool(
        auto_import_eligible
        and scope_report.get("overall_status") == "PASS"
        and semantic_gate_passed
        and not structural_issues
        and bool(model_result.get("exposure_groups"))
    )
    payload = {
        "metadata": {
            "study_id": study["study_id"],
            "article_title": study.get("title", ""),
            "doi": study.get("doi", ""),
            "zotero_parent_key": parent_key,
            "zotero_attachment_key": attachment_key,
            "source_pdf_name": pdf_path.name,
            "source_pdf_page_count": pdf_result.page_count,
            "source_text_file": str(pdf_result.output_path.relative_to(PROJECT_ROOT)),
            "gemini_model": AI_MODEL,
            "catalog_metadata_source": "Studies sheet",
            "catalog_metadata_fields": {
                "Species": study.get("species") or "NR",
                "Life_Stage": study.get("life_stage") or "NR",
            },
        },
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "model_response": model_result,
        "quote_location_validation": location_validation,
        "exposure_scope_filter": scope_report,
        "semantic_audit": semantic_audit,
        "semantic_audit_passed": semantic_passed,
        "semantic_gate_passed_with_review_policy": semantic_gate_passed,
        "semantic_audit_issues": semantic_issues,
        "structural_issues": structural_issues,
        "human_review_flags": review_flags,
        "auto_import_eligible": eligible,
        "auto_import_eligibility_mode": "PASS_WITH_HUMAN_REVIEW_NOTES" if eligible and review_flags else ("PASS" if eligible else "BLOCKED"),
        "import_result": import_result,
        "human_review_recommended": True,
        "note": (
            "Uncertain treatment-field values are retained as provisional candidates and explicitly flagged "
            "in the Exposure_Groups.Notes column. Human review is required for every flagged field. "
            "Fish identity, in-vivo scope, study/document matching, design-level completeness, and workbook "
            "integrity remain hard gates. Species and Life_Stage are copied verbatim from Studies."
        ),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    fields = EXCEL_COLUMNS + ["Evidence_JSON", "Quote_Location_Status", "Semantic_Audit_Status", "Import_Status", "Review_Issues", "Human_Review_Flag"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        validation_groups = location_validation.get("groups", [])
        flag_map: dict[int, list[str]] = {}
        for flag in review_flags:
            try:
                group_index = int(flag.get("group_index", 0))
            except (TypeError, ValueError):
                continue
            if group_index > 0:
                flag_map.setdefault(group_index, []).append(
                    f"{flag.get('field')}: {flag.get('candidate_value')} — {flag.get('reason')}"
                )
        for index, group in enumerate(model_result.get("exposure_groups", [])):
            row = {field: group.get(field, "") for field in EXCEL_COLUMNS}
            row["Evidence_JSON"] = json.dumps(group.get("evidence", []), ensure_ascii=False)
            row["Quote_Location_Status"] = (
                validation_groups[index].get("status", "REVIEW_REQUIRED")
                if index < len(validation_groups) else "REVIEW_REQUIRED"
            )
            row["Semantic_Audit_Status"] = (
                "PASS_WITH_REVIEW_NOTES" if semantic_gate_passed and flag_map.get(index + 1)
                else "PASS" if semantic_gate_passed else "REVIEW_REQUIRED"
            )
            row["Import_Status"] = (import_result or {}).get("status", "NOT_IMPORTED")
            row["Review_Issues"] = " | ".join(semantic_issues + structural_issues + flag_map.get(index + 1, []))
            row["Human_Review_Flag"] = "YES" if flag_map.get(index + 1) else "NO"
            writer.writerow(row)
    return json_path, csv_path


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _read_review_records(path: Path) -> list[dict[str, str]]:
    if not path.is_file() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _review_study_ids(path: Path) -> set[str]:
    """Return Study_IDs currently present in the human-review queue."""
    return {
        str(row.get("study_id", "")).strip()
        for row in _read_review_records(path)
        if str(row.get("study_id", "")).strip()
    }


def _is_legacy_transient_failure(record: dict[str, Any]) -> bool:
    """Recognize retryable failures recorded before durable SQLite state existed.

    MAX_TOKENS/invalid JSON and unknown failures are intentionally excluded: they
    need a different recovery strategy and must not be blindly resubmitted.
    """
    if str(record.get("status", "")).strip().upper() != "FAILED":
        return False
    reason = str(record.get("reason", "")).casefold()
    finish_reason = str(record.get("finish_reason", "")).casefold()
    if "max_tokens" in finish_reason or "max_tokens" in reason or "could not be parsed as json" in reason:
        return False
    retryable_markers = (
        "http 429", "http 500", "http 502", "http 503", "http 504",
        "readerror", "connectionerror", "connection aborted", "connection reset",
        "timed out", "timeout", "winerror 10053", "winerror 10054",
    )
    return any(marker in reason for marker in retryable_markers)


def _legacy_retryable_failed_ids(path: Path) -> set[str]:
    """Find retryable FAILED records in the CSV queue that are absent from SQLite."""
    return {
        str(record.get("study_id", "")).strip()
        for record in _read_review_records(path)
        if str(record.get("study_id", "")).strip() and _is_legacy_transient_failure(record)
    }


def _resume_checkpoint_path(saved_state: dict[str, Any], default_path: Path, resume: bool) -> Path | None:
    """Use SQLite's checkpoint pointer, or the canonical checkpoint when state is absent."""
    if saved_state.get("extraction_checkpoint"):
        return Path(saved_state["extraction_checkpoint"])
    if resume and default_path.is_file():
        return default_path
    return None


def _write_review_records(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "timestamp_utc", "study_id", "title", "doi", "status", "reason", "draft_json",
        "raw_response_file", "finish_reason",
    ]
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    os.replace(tmp_path, path)


def _record_review(path: Path, record: dict[str, Any]) -> None:
    """Upsert the latest outstanding review state for one Study_ID."""
    study_id = str(record.get("study_id", "")).strip()
    records = [
        item for item in _read_review_records(path)
        if str(item.get("study_id", "")).strip() != study_id
    ]
    records.append(record)
    _write_review_records(path, records)


def _remove_review(path: Path, study_id: str) -> None:
    records = [
        item for item in _read_review_records(path)
        if str(item.get("study_id", "")).strip() != study_id
    ]
    _write_review_records(path, records)


def _requires_manual_entry(processing_status: str) -> bool:
    """Only hard failures/validation blocks require full manual article entry."""
    return str(processing_status or "").strip().upper() in {"REVIEW_REQUIRED", "FAILED"}


MANUAL_ENTRY_QUEUE_FIELDS = [
    "timestamp_utc", "study_id", "title", "doi", "manual_entry_status",
    "processing_status", "reason", "draft_json", "raw_response_file",
    "finish_reason", "manual_entry_timing",
]


def _read_manual_entry_records(path: Path) -> list[dict[str, str]]:
    if not path.is_file() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_manual_entry_records(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MANUAL_ENTRY_QUEUE_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)
    os.replace(tmp_path, path)


def _record_manual_entry(path: Path, record: dict[str, Any]) -> None:
    """Queue a whole article for deferred human entry after batch processing.

    This is a tracking queue only: it does not create a manual-entry form and
    does not alter the workbook. Articles with hard processing/validation
    failures are entered manually only after the automated batch is complete.
    """
    study_id = str(record.get("study_id", "")).strip()
    processing_status = record.get("processing_status") or record.get("status")
    if not study_id or not _requires_manual_entry(str(processing_status or "")):
        return
    item = {
        **record,
        "manual_entry_status": "PENDING_AFTER_BATCH",
        "manual_entry_timing": "AFTER_ALL_ARTICLES_PROCESSED",
    }
    records = [
        row for row in _read_manual_entry_records(path)
        if str(row.get("study_id", "")).strip() != study_id
    ]
    records.append(item)
    _write_manual_entry_records(path, records)


def _migrate_review_queue_to_manual_entry(review_path: Path, manual_entry_path: Path) -> int:
    """Backfill hard-failure review records into the deferred whole-article queue.

    Only REVIEW_REQUIRED and FAILED records are migrated. Out-of-scope and
    review-note-only statuses are deliberately excluded. This helper performs
    no workbook or external API access.
    """
    migrated = 0
    for review_record in _read_review_records(review_path):
        processing_status = str(review_record.get("status", "")).strip().upper()
        if not _requires_manual_entry(processing_status):
            continue
        _record_manual_entry(manual_entry_path, {
            **review_record,
            "processing_status": processing_status,
        })
        migrated += 1
    return migrated


def _remove_manual_entry(path: Path, study_id: str) -> None:
    records = [
        row for row in _read_manual_entry_records(path)
        if str(row.get("study_id", "")).strip() != study_id
    ]
    _write_manual_entry_records(path, records)


def _reconcile_manual_entry_queue(path: Path, existing_study_ids: set[str]) -> None:
    """Clear deferred manual-entry items once the study has rows in the workbook."""
    if not path.is_file():
        return
    records = [
        row for row in _read_manual_entry_records(path)
        if str(row.get("study_id", "")).strip() not in existing_study_ids
    ]
    _write_manual_entry_records(path, records)


def _id_number(study_id: str) -> int:
    match = re.fullmatch(r"S(\d+)", study_id, flags=re.IGNORECASE)
    if not match:
        return 10**12
    return int(match.group(1))


def _can_run_semantic_audit(model_result: dict[str, Any], scope_status: str | None) -> bool:
    """Allow audit of scope-cleared species even if another species API call failed."""
    if model_result.get("multi_species_extraction"):
        reports = model_result.get("species_extraction_reports", [])
        reports_with_groups = [
            report for report in reports
            if isinstance(report, dict) and int(report.get("group_count", 0) or 0) > 0
        ]
        return bool(reports_with_groups) and all(
            report.get("scope_status") == "PASS" for report in reports_with_groups
        )
    return scope_status in {"PASS", "OUT_OF_SCOPE"}


def _passes_import_gate(
    scope_status: str | None,
    semantic_gate_passed: bool,
    hard_structural_issues: list[str] | None,
    quote_hard_issues: list[str] | None,
    groups: list[dict[str, Any]] | None,
) -> bool:
    """Return whether hard scientific and evidence gates permit an import.

    Quote-location failures are retained as HUMAN REVIEW REQUIRED notes and
    do not block import. Explicit out-of-scope/unclear classifications, semantic
    hard failures, structural failures, and missing candidate groups remain gated.
    """
    return bool(
        scope_status == "PASS"
        and semantic_gate_passed
        and not hard_structural_issues
        and groups
    )


def _build_batch_queue(
    catalog: list[dict[str, Any]],
    existing_study_ids: set[str],
    min_id: int,
    previously_reviewed: set[str],
    state_by_id: dict[str, dict[str, Any]],
    *,
    requested_ids: set[str] | None = None,
    retry_failed: bool = False,
    resume: bool = False,
    retry_review: bool = False,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Select studies without re-extracting articles already recorded in SQLite.

    Normal runs process only studies absent from SQLite and the review queue.
    Explicit retry modes select only their requested/recoverable IDs.
    """
    requested_ids = set(requested_ids or ())
    if retry_failed or resume:
        allowed_ids = requested_ids
        if resume and retry_review:
            allowed_ids |= previously_reviewed
    elif retry_review:
        allowed_ids = set(previously_reviewed)
        allowed_ids.update(
            study_id for study_id, record in state_by_id.items()
            if record.get("status") == "REVIEW_REQUIRED"
        )
    else:
        allowed_ids = {
            str(row.get("study_id", "")).strip()
            for row in catalog
            if str(row.get("study_id", "")).strip()
            and str(row.get("study_id", "")).strip() not in state_by_id
            and str(row.get("study_id", "")).strip() not in previously_reviewed
        }

    queue = [
        row for row in catalog
        if _id_number(row["study_id"]) >= min_id
        and row["study_id"] not in existing_study_ids
        and row["study_id"] in allowed_ids
    ]
    queue.sort(key=lambda row: _id_number(row["study_id"]))
    if limit is not None:
        queue = queue[:limit]
    return queue


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automatically extract missing Exposure_Groups studies from Zotero and optionally import validated records."
    )
    parser.add_argument("--start", default="S0028", help="First Study_ID to consider (default: S0028).")
    parser.add_argument("--limit", type=int, help="Maximum number of missing studies to process in this run.")
    parser.add_argument("--auto-import", action="store_true", help="Append studies passing hard fish/in-vivo/design gates; uncertain treatment fields are imported with HUMAN REVIEW REQUIRED in Notes.")
    parser.add_argument("--retry-review", action="store_true", help="Retry Study_IDs already waiting in the review queue.")
    parser.add_argument("--retry-failed", action="store_true", help="Process only studies with a transient Gemini failure recorded in SQLite.")
    parser.add_argument("--resume", action="store_true", help="Resume interrupted or transiently failed studies from SQLite state.")
    parser.add_argument("--show-status", action="store_true", help="Show local SQLite processing-state counts and exit without contacting Zotero or Gemini.")
    parser.add_argument("--delay", type=float, default=BATCH_DELAY_SECONDS, help="Delay between study requests in seconds (default from .env: 2).")
    parser.add_argument("--zotero-page-size", type=int, default=100, help="Zotero library page size (max 100).")
    parser.add_argument(
        "--zotero-timeout", type=float, default=ZOTERO_REQUEST_TIMEOUT,
        help=f"Per-request Zotero timeout in seconds (default from .env: {ZOTERO_REQUEST_TIMEOUT:g}).",
    )
    parser.add_argument("--workbook", type=Path, help="Override the workbook path from .env.")
    args = parser.parse_args()

    state = ProcessingState(PROJECT_ROOT / "data" / "processing_state.sqlite3")
    if args.show_status:
        counts = state.status_counts()
        print("Processing state (local SQLite):")
        for status, count in counts.items():
            print(f"{status}: {count}")
        return 0
    if args.retry_failed and args.retry_review:
        parser.error("--retry-failed cannot be combined with --retry-review")

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive integer")
    if args.delay < 0:
        parser.error("--delay cannot be negative")
    if not 1 <= args.zotero_page_size <= 100:
        parser.error("--zotero-page-size must be between 1 and 100")
    if args.zotero_timeout <= 0:
        parser.error("--zotero-timeout must be greater than zero")
    if not re.fullmatch(r"S\d+", args.start, flags=re.IGNORECASE):
        parser.error("--start must look like S0028")
    if not AI_API_KEY:
        print(f"API key for AI_PROVIDER={AI_PROVIDER!r} is missing. Configure the matching key in .env.")
        return 2

    # Delay the SDK import until execution; --help and offline queue inspection
    # should remain available before optional API dependencies are initialized.
    from core.gemini_client import GeminiConfigurationError, GeminiGenerationError, GeminiJSONClient

    workbook_path = args.workbook or WORKBOOK_PATH
    if not workbook_path.is_absolute():
        workbook_path = PROJECT_ROOT / workbook_path
    workbook_path = workbook_path.resolve()

    print("Zotero AI Extractor — Batch Processing")
    print(f"Workbook: {workbook_path}")
    print(f"Zotero API: {ZOTERO_BASE_URL}")
    print(f"AI provider: {AI_PROVIDER} | model: {AI_MODEL}")
    print(f"Batch validation rules: v{BATCH_RULES_VERSION}")
    print(f"Zotero request timeout: {args.zotero_timeout:g} seconds")
    print("Zotero metadata filter: journalArticle, preprint, conferencePaper")
    print(f"Start Study_ID: {args.start.upper()}")
    print(f"Mode: {'AUTO-IMPORT ENABLED (hard gates + review notes)' if args.auto_import else 'DRAFT + REVIEW QUEUE ONLY'}\n")

    try:
        snapshot = load_workbook_snapshot(workbook_path)
        catalog = snapshot["catalog"]
        write_catalog_json(catalog, PROJECT_ROOT / "data" / "study_catalog.json")
    except (FileNotFoundError, WorkbookContractError, OSError) as exc:
        print(f"WORKBOOK CHECK FAILED: {exc}")
        return 2

    existing = snapshot["existing_study_ids"]
    review_path = PROJECT_ROOT / "data" / "review_queue" / "review_queue.csv"
    manual_entry_path = PROJECT_ROOT / "data" / "review_queue" / "manual_entry_queue.csv"
    migrated_manual_entries = _migrate_review_queue_to_manual_entry(review_path, manual_entry_path)
    if migrated_manual_entries:
        print(f"Deferred manual-entry queue: synchronized {migrated_manual_entries} hard-review record(s).")
    # Reconcile after migration so articles already present in the workbook
    # are not re-added from historical review_queue.csv records.
    _reconcile_manual_entry_queue(manual_entry_path, existing)
    previously_reviewed = {
        str(row.get("study_id", "")).strip()
        for row in _read_review_records(review_path)
        if str(row.get("study_id", "")).strip()
    }
    min_id = _id_number(args.start)
    requested_ids = {row["study_id"] for row in state.eligible(
        retry_failed=args.retry_failed, resume=args.resume,
        include_review=args.retry_review, limit=None,
    )}
    if args.retry_failed:
        # Reconcile historical FAILED rows that predate SQLite state. Only clear
        # transient API/transport failures are eligible; MAX_TOKENS and unknown
        # failures remain visible for a dedicated recovery strategy.
        legacy_retry_ids = _legacy_retryable_failed_ids(review_path)
        legacy_recovered_ids: set[str] = set()
        review_records_by_id = {
            str(r.get("study_id", "")).strip(): r
            for r in _read_review_records(review_path)
            if str(r.get("study_id", "")).strip()
        }
        for failed_id in legacy_retry_ids:
            current = state.article(failed_id)
            if current and current.get("status") in {"RETRY_PENDING", "API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR"}:
                # Let SQLite enforce next_retry_at for already tracked retries.
                continue
            matching = review_records_by_id.get(failed_id, {})
            state.upsert(
                failed_id, "RETRY_PENDING", current_stage="EXTRACTION",
                last_error=str(matching.get("reason", "Legacy transient failure recovered from review queue")),
                error_type="LEGACY_TRANSIENT_FAILURE", next_retry_at=None,
            )
            legacy_recovered_ids.add(failed_id)
        requested_ids.update(legacy_recovered_ids)
        if legacy_recovered_ids:
            print(f"Legacy transient FAILED records recovered from review queue: {len(legacy_recovered_ids)}")
    # Historical review-queue entries predate SQLite state in some project
    # versions. Include them only when the user explicitly requests review retry
    # (or combines it with resume for checkpoint recovery).
    if args.retry_review:
        requested_ids.update(_review_study_ids(review_path))
    state_by_id = {row["study_id"]: row for row in state.articles()}
    queue = _build_batch_queue(
        catalog, existing, min_id, previously_reviewed, state_by_id,
        requested_ids=requested_ids,
        retry_failed=args.retry_failed,
        resume=args.resume,
        retry_review=args.retry_review,
        limit=args.limit,
    )

    skipped_for_review = 0 if args.retry_review else sum(
        1 for row in catalog
        if _id_number(row["study_id"]) >= min_id
        and row["study_id"] not in existing
        and row["study_id"] in previously_reviewed
    )

    print(f"Studies in workbook catalog: {snapshot['study_count']}")
    print(f"Existing Exposure_Groups rows: {snapshot['exposure_row_count']}")
    print(f"Studies already represented in Exposure_Groups: {len(existing)}")
    if skipped_for_review:
        print(f"Previously queued for review and held back: {skipped_for_review} (use --retry-review to retry)")
    print(f"Missing studies queued: {len(queue)}\n")
    if not queue:
        print("No missing studies match the selected range. Nothing to do.")
        return 0

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = PROJECT_ROOT / "data" / "batch_logs" / f"batch_{run_stamp}.jsonl"
    backup_path: Path | None = None
    counters = {
        "processed": 0,
        "imported": 0,
        "eligible_not_imported": 0,
        "eligible_with_review_notes": 0,
        "out_of_scope": 0,
        "review_required": 0,
        "failed": 0,
        "skipped": 0,
    }

    zotero = ZoteroLocalClient(
        base_url=ZOTERO_BASE_URL,
        user_id=ZOTERO_USER_ID,
        timeout=args.zotero_timeout,
    )
    try:
        print("Loading Zotero bibliographic parent metadata (read-only)...")
        # Restrict the request to types that build_zotero_indexes actually accepts.
        # This excludes thousands of PDF attachments, notes, and other child items.
        zotero_items = zotero.get_all_items(
            limit=args.zotero_page_size,
            item_type=ZOTERO_BIBLIOGRAPHIC_ITEM_TYPES,
        )
        doi_index, title_index = build_zotero_indexes(zotero_items)
        indexed_keys = {
            str(item.get("key") or (item.get("data") or {}).get("key") or "")
            for records in list(doi_index.values()) + list(title_index.values())
            for item in records
        }
        indexed_keys.discard("")
        items_by_key = {
            str((item.get("data") or {}).get("key") or item.get("key") or "").strip(): item
            for item in zotero_items
            if str((item.get("data") or {}).get("key") or item.get("key") or "").strip()
        }
        override_path = PROJECT_ROOT / "data" / "zotero_parent_overrides.json"
        zotero_parent_overrides = load_zotero_parent_overrides(override_path)
        print(f"Zotero items read: {len(zotero_items)} | supported article records indexed: {len(indexed_keys)}")
        if zotero_parent_overrides:
            print("Validated local Zotero parent overrides: " + ", ".join(
                f"{sid}->{entry.get('parent_key')}" for sid, entry in sorted(zotero_parent_overrides.items())
            ))
        print()

        with GeminiJSONClient(AI_API_KEY, AI_MODEL, provider=AI_PROVIDER, base_url=AI_BASE_URL or None) as gemini:
            for queue_index, study in enumerate(queue, start=1):
                sid = study["study_id"]
                title = study.get("title", "")
                doi = study.get("doi", "")
                counters["processed"] += 1
                print(f"[{queue_index}/{len(queue)}] {sid}: {title}")
                timestamp = datetime.now(timezone.utc).isoformat()
                state.upsert(sid, "PROCESSING", current_stage="PREPARING")
                draft_json = ""
                status = "REVIEW_REQUIRED"
                reason = ""
                try:
                    parent, match_reason, parent_override = resolve_zotero_parent(
                        study, doi_index, title_index, items_by_key, zotero_parent_overrides
                    )
                    if parent is None:
                        reason = match_reason
                        counters["review_required"] += 1
                        review_record = {
                            "timestamp_utc": timestamp, "study_id": sid, "title": title,
                            "doi": doi, "status": status, "reason": reason, "draft_json": "",
                        }
                        _record_review(review_path, review_record)
                        _record_manual_entry(manual_entry_path, {
                            **review_record, "processing_status": status,
                        })
                        _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": status, "reason": reason})
                        print(f"  -> REVIEW: {reason}\n")
                        continue

                    parent_data = parent.get("data") if isinstance(parent.get("data"), dict) else {}
                    parent_key = str(parent_data.get("key") or parent.get("key") or "")
                    parent_title = str(parent_data.get("title") or title)
                    parent_doi = str(parent_data.get("DOI") or parent_data.get("doi") or doi)
                    if not parent_key:
                        raise ValueError("Matched Zotero parent item has no item key.")

                    children = zotero.get_children(parent_key)
                    pdfs = _pdfs_from_children(children)
                    selected, pdf_reason = choose_primary_pdf(parent_title, pdfs)
                    if selected is None:
                        reason = pdf_reason
                        counters["review_required"] += 1
                        review_record = {
                            "timestamp_utc": timestamp, "study_id": sid, "title": title,
                            "doi": doi, "status": status, "reason": reason, "draft_json": "",
                        }
                        _record_review(review_path, review_record)
                        _record_manual_entry(manual_entry_path, {
                            **review_record, "processing_status": status,
                        })
                        _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": status, "reason": reason})
                        print(f"  -> REVIEW: {reason}\n")
                        continue

                    selected_data = selected.get("data") if isinstance(selected.get("data"), dict) else {}
                    attachment_key = str(selected_data.get("key") or selected.get("key") or "")
                    if not attachment_key:
                        raise ValueError("Selected PDF attachment has no Zotero key.")
                    attachment_ok, attachment_reason = validate_expected_attachment(parent_override, attachment_key)
                    if not attachment_ok:
                        reason = attachment_reason
                        counters["review_required"] += 1
                        review_record = {
                            "timestamp_utc": timestamp, "study_id": sid, "title": title,
                            "doi": doi, "status": status, "reason": reason, "draft_json": "",
                        }
                        _record_review(review_path, review_record)
                        _record_manual_entry(manual_entry_path, {
                            **review_record, "processing_status": status,
                        })
                        _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": status, "reason": reason})
                        print(f"  -> REVIEW: {reason}\\n")
                        continue
                    pdf_path = zotero.get_attachment_path(attachment_key)
                    pdf_result = extract_pdf_to_text(
                        pdf_path=pdf_path,
                        output_dir=PROJECT_ROOT / "data" / "extracted_text",
                        attachment_key=attachment_key,
                        article_title=parent_title,
                    )
                    article_text = pdf_result.output_path.read_text(encoding="utf-8")
                    if pdf_result.likely_scanned:
                        reason = "PDF contains too little selectable text; OCR/manual review is required."
                        counters["review_required"] += 1
                        review_record = {
                            "timestamp_utc": timestamp, "study_id": sid, "title": title,
                            "doi": doi, "status": status, "reason": reason, "draft_json": "",
                        }
                        _record_review(review_path, review_record)
                        _record_manual_entry(manual_entry_path, {
                            **review_record, "processing_status": status,
                        })
                        _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": status, "reason": reason})
                        print(f"  -> REVIEW: {reason}\n")
                        continue

                    prompt_path = PROJECT_ROOT / "prompts" / "exposure_extraction.txt"
                    extraction_prompt = build_extraction_prompt(
                        prompt_path, article_text, parent_title, parent_doi, sid,
                        study.get("species", "NR"), study.get("common_name", "NR")
                    )
                    checkpoint_dir = PROJECT_ROOT / "data" / "checkpoints"
                    checkpoint_dir.mkdir(parents=True, exist_ok=True)
                    extraction_checkpoint = checkpoint_dir / f"{_safe_name(sid)}_extraction.json"
                    saved_state = state.article(sid) or {}
                    saved_checkpoint = _resume_checkpoint_path(saved_state, extraction_checkpoint, args.resume)
                    def extraction_failure(attempt, classification, delay, exc):
                        state.record_attempt(sid, "EXTRACTION", attempt, "FAILED", error_type=classification.status, http_status=classification.http_status, retry_delay_seconds=delay, error_message=str(exc))
                        state.upsert(sid, "RETRY_PENDING" if classification.transient else classification.status, current_stage="EXTRACTION", retry_count=attempt, last_error=str(exc), error_type=classification.status, http_status=classification.http_status)
                    if args.resume and saved_checkpoint and saved_checkpoint.is_file():
                        payload = json.loads(saved_checkpoint.read_text(encoding="utf-8"))
                        if payload.get("study_id") != sid or payload.get("attachment_key") != attachment_key:
                            raise ValueError("Extraction checkpoint does not match the selected article attachment.")
                        previous_result = payload["model_result"]
                        reports = previous_result.get("species_extraction_reports", []) if isinstance(previous_result, dict) else []
                        has_failed_species = bool(
                            previous_result.get("multi_species_extraction")
                            and any(
                                isinstance(report, dict)
                                and (report.get("failure") or report.get("scope_status") != "PASS")
                                for report in reports
                            )
                        )
                        if has_failed_species:
                            # Reuse species-level successful payloads and call Gemini
                            # only for species without a complete, scope-PASS checkpoint.
                            # The retained group set may change after a failed species
                            # is retried. An audit checkpoint from the earlier partial
                            # extraction would then have the wrong group count/order.
                            stale_audit = Path(saved_state["audit_checkpoint"]) if saved_state.get("audit_checkpoint") else (
                                checkpoint_dir / f"{_safe_name(sid)}_semantic_audit.json"
                            )
                            if stale_audit.is_file():
                                stale_audit.unlink()
                            canonical_audit = checkpoint_dir / f"{_safe_name(sid)}_semantic_audit.json"
                            if canonical_audit != stale_audit and canonical_audit.is_file():
                                canonical_audit.unlink()
                            model_result, location_validation = run_extraction(
                                gemini, extraction_prompt, article_text, sid,
                                study.get("species", "NR"), study.get("common_name", "NR"),
                                resume_result=previous_result,
                                retry_callback=extraction_failure,
                                retry_sleep=time.sleep,
                            )
                            extraction_checkpoint.write_text(json.dumps({
                                "study_id": sid, "attachment_key": attachment_key,
                                "model_result": model_result,
                                "location_validation": location_validation,
                            }, ensure_ascii=False), encoding="utf-8")
                        else:
                            model_result, location_validation = previous_result, payload["location_validation"]
                    else:
                        model_result, location_validation = call_with_retry(
                            lambda: run_extraction(
                                gemini, extraction_prompt, article_text, sid,
                                study.get("species", "NR"), study.get("common_name", "NR"),
                                retry_callback=extraction_failure,
                                retry_sleep=time.sleep,
                            ),
                            extraction_failure, time.sleep,
                        )
                        extraction_checkpoint.write_text(json.dumps({"study_id": sid, "attachment_key": attachment_key, "model_result": model_result, "location_validation": location_validation}, ensure_ascii=False), encoding="utf-8")
                    state.upsert(sid, "PROCESSING", current_stage="SEMANTIC_AUDIT", attachment_key=attachment_key, extraction_checkpoint=str(extraction_checkpoint))
                    all_groups = model_result.get("all_extracted_groups", [])
                    groups = model_result.get("exposure_groups", [])
                    scope_report = model_result.get("exposure_scope_filter", {})
                    # The Studies worksheet remains the single source of truth for
                    # Species and Life_Stage in both retained and excluded audit groups.
                    apply_studies_catalog_metadata(study, all_groups)
                    apply_studies_catalog_metadata(study, groups)
                    # Assign sequential IDs only after out-of-scope groups are filtered.
                    make_treatment_ids(sid, groups)
                    blank_review_flags = normalize_blanks_and_collect_flags(groups)
                    all_structural_issues = validate_group_structure(sid, groups) if groups else []
                    hard_structural_issues, structural_review_flags = split_structural_issues(all_structural_issues)
                    print(
                        "  Exposure scope: "
                        f"policy={scope_report.get('policy', 'UNKNOWN')} | "
                        f"retained_target_species_in_vivo={len(groups)} | "
                        f"excluded={scope_report.get('excluded_out_of_scope_group_count', 0)} | "
                        f"unresolved={scope_report.get('unresolved_group_count', 0)}"
                    )

                    semantic_audit = None
                    semantic_passed = False
                    semantic_gate_passed = False
                    semantic_issues: list[str] = []
                    semantic_review_flags: list[dict[str, Any]] = []
                    scope_status = scope_report.get("overall_status")
                    quote_status = location_validation.get("overall_status")
                    # A failed species with no output does not block auditing other
                    # species that independently passed the fish/in-vivo scope gate.
                    # Any returned species groups with unresolved scope still fail closed.
                    can_audit_scope = _can_run_semantic_audit(model_result, scope_status)
                    # Treatment-field quote problems are soft review flags. The second-pass
                    # semantic audit should still run when scope is secure, so it can propose
                    # the most plausible candidate and explain uncertainty.
                    if can_audit_scope and (groups or all_groups) and not hard_structural_issues:
                        audit_groups = all_groups
                        audit_checkpoint = checkpoint_dir / f"{_safe_name(sid)}_semantic_audit.json"
                        saved_audit = Path(saved_state["audit_checkpoint"]) if saved_state.get("audit_checkpoint") else (audit_checkpoint if args.resume and audit_checkpoint.is_file() else None)
                        use_saved_audit = False
                        audit_payload = None
                        if args.resume and saved_audit and saved_audit.is_file():
                            audit_payload = json.loads(saved_audit.read_text(encoding="utf-8"))
                            if audit_payload.get("study_id") != sid or audit_payload.get("attachment_key") != attachment_key:
                                raise ValueError("Semantic-audit checkpoint does not match the selected article attachment.")
                            saved_semantic_audit = audit_payload.get("semantic_audit")
                            # Old monolithic checkpoints must never be trusted after the
                            # chunked-audit architecture change. They are transparently
                            # recomputed and overwritten by the current version.
                            use_saved_audit = (
                                audit_payload.get("semantic_audit_version") == SEMANTIC_AUDIT_VERSION
                                and isinstance(saved_semantic_audit, dict)
                                and saved_semantic_audit.get("audit_version") == SEMANTIC_AUDIT_VERSION
                            )
                        if use_saved_audit:
                            semantic_audit = saved_semantic_audit
                            semantic_passed, _strict_semantic_issues = evaluate_semantic_audit_with_review_policy(
                                semantic_audit, audit_groups,
                                study.get("species", "NR"), study.get("common_name", "NR"),
                                article_text=article_text,
                            )[0], []
                        else:
                            def audit_failure(attempt, classification, delay, exc):
                                state.record_attempt(sid, "SEMANTIC_AUDIT", attempt, "FAILED", error_type=classification.status, http_status=classification.http_status, retry_delay_seconds=delay, error_message=str(exc))
                                state.upsert(sid, "RETRY_PENDING" if classification.transient else classification.status, current_stage="SEMANTIC_AUDIT", retry_count=attempt, last_error=str(exc), error_type=classification.status, http_status=classification.http_status)
                            semantic_audit, semantic_passed, _strict_semantic_issues = call_with_retry(
                                lambda: run_semantic_audit(gemini, article_text, parent_title, parent_doi, sid, audit_groups, study.get("species", "NR"), study.get("common_name", "NR")), audit_failure, time.sleep)
                            audit_checkpoint.write_text(json.dumps({"study_id": sid, "attachment_key": attachment_key, "semantic_audit_version": SEMANTIC_AUDIT_VERSION, "semantic_audit": semantic_audit}, ensure_ascii=False), encoding="utf-8")
                        state.upsert(sid, "PROCESSING", current_stage="DECISION", audit_checkpoint=str(audit_checkpoint))
                        semantic_gate_passed, semantic_review_flags, semantic_issues = evaluate_semantic_audit_with_review_policy(
                            semantic_audit, audit_groups,
                            study.get("species", "NR"), study.get("common_name", "NR"),
                            article_text=article_text,
                        )
                    else:
                        semantic_issues.append(
                            "Second-pass semantic audit was not run because fish/in-vivo scope or a hard structural check did not pass."
                        )

                    quote_review_flags, quote_hard_issues = collect_quote_review_flags(location_validation, groups)
                    review_flags = blank_review_flags + structural_review_flags + quote_review_flags

                    # Semantic audit indexes all extracted groups (including excluded non-fish
                    # groups). Remap its group indexes onto the retained fish-only export rows.
                    original_index_by_identity = {id(group): i for i, group in enumerate(all_groups, start=1)}
                    retained_index_by_identity = {id(group): i for i, group in enumerate(groups, start=1)}
                    for flag in semantic_review_flags:
                        original_index = int(flag.get("group_index", 0) or 0)
                        if 1 <= original_index <= len(all_groups):
                            original_group = all_groups[original_index - 1]
                            retained_index = retained_index_by_identity.get(id(original_group))
                            if retained_index:
                                mapped = dict(flag)
                                mapped["group_index"] = retained_index
                                review_flags.append(mapped)

                    # Preserve extractor review_notes inside the relevant row Notes when
                    # they are explicitly group-indexed. Unscoped notes remain in JSON.
                    for review_note in model_result.get("review_notes", []) or []:
                        text_note = str(review_note)
                        note_match = re.match(r"\s*Group\s+(\d+)\s*:\s*(.*)", text_note, flags=re.IGNORECASE)
                        if note_match:
                            original_index = int(note_match.group(1))
                            if 1 <= original_index <= len(all_groups):
                                retained_index = retained_index_by_identity.get(id(all_groups[original_index - 1]))
                                if retained_index:
                                    review_flags.append({
                                        "group_index": retained_index,
                                        "field": "Notes",
                                        "candidate_value": "existing candidate retained",
                                        "reason": note_match.group(2),
                                        "source": "extractor_review_note",
                                        "requires_human_review": True,
                                    })

                    # The selected candidate values are retained. Every uncertainty is made
                    # visible in Notes and in the draft-level human_review_flags collection.
                    apply_review_flags_to_notes(groups, review_flags)

                    hard_gates_passed = _passes_import_gate(
                        scope_status,
                        semantic_gate_passed,
                        hard_structural_issues,
                        quote_hard_issues,
                        groups,
                    )
                    import_eligible = hard_gates_passed
                    import_result = None
                    if (
                        scope_status == "OUT_OF_SCOPE"
                        and not scope_report.get("unresolved_group_count")
                        and semantic_gate_passed
                    ):
                        status = "OUT_OF_SCOPE"
                        counters["out_of_scope"] += 1
                        reason = "No in-vivo fish exposure groups matched the Studies catalog; excluded groups were recorded in the audit."
                    elif import_eligible and args.auto_import:
                        status = "IMPORT_PENDING"
                    elif import_eligible:
                        status = "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED" if review_flags else "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED"
                        counters["eligible_not_imported"] += 1
                        if review_flags:
                            counters["eligible_with_review_notes"] += 1
                            reason = f"Hard gates passed; {len(review_flags)} treatment-field uncertainty flag(s) were retained in Notes for human review."
                        else:
                            reason = "All hard gates passed; dry-run mode left the workbook unchanged."
                    else:
                        status = "REVIEW_REQUIRED"
                        counters["review_required"] += 1
                        reason_parts = semantic_issues + hard_structural_issues + quote_hard_issues
                        if scope_status == "REVIEW_REQUIRED":
                            unresolved_count = scope_report.get("unresolved_group_count", 0)
                            scope_messages = scope_report.get("issues", []) or []
                            reason_parts.append(f"Fish/in-vivo scope unresolved for {unresolved_count} group(s).")
                            reason_parts.extend(str(item) for item in scope_messages)
                        reason = " | ".join(reason_parts) or "A hard eligibility gate did not pass."

                    # Persist the full draft before any workbook write, so an import failure
                    # can never leave a committed study without its evidence/audit artifact.
                    json_path, csv_path = _write_draft(
                        study, parent_key, attachment_key, pdf_path, pdf_result,
                        model_result, location_validation, semantic_audit, semantic_passed,
                        semantic_issues, hard_structural_issues, import_result, run_stamp,
                        semantic_gate_passed=semantic_gate_passed,
                        review_flags=review_flags,
                        auto_import_eligible=import_eligible,
                    )
                    draft_json = str(json_path)

                    if status == "IMPORT_PENDING":
                        if backup_path is None:
                            backup_path = create_workbook_backup(workbook_path)
                        import_rows = [
                            {
                                **{column: group.get(column, "") for column in EXCEL_COLUMNS},
                                # Internal gate metadata. workbook_manager verifies
                                # this key but deliberately does not write it to Excel.
                                "Exposure_Model": group.get("Exposure_Model", ""),
                                "Focal_Organism": group.get("Focal_Organism", ""),
                                "Focal_Organism_Class": group.get("Focal_Organism_Class", ""),
                            }
                            for group in groups
                        ]
                        import_result = append_exposure_rows(
                            workbook_path,
                            import_rows,
                            backup_path=backup_path,
                            create_backup=False,
                        )
                        status = "IMPORTED_WITH_HUMAN_REVIEW_NOTES" if review_flags else "IMPORTED"
                        counters["imported"] += 1
                        if review_flags:
                            _record_review(review_path, {
                                "timestamp_utc": timestamp, "study_id": sid, "title": title,
                                "doi": doi, "status": status,
                                "reason": f"Imported with {len(review_flags)} HUMAN REVIEW REQUIRED note(s) in Exposure_Groups.Notes.",
                                "draft_json": draft_json,
                            })
                        else:
                            _remove_review(review_path, sid)
                        # Update the saved audit with the actual committed row range.
                        json_path, csv_path = _write_draft(
                            study, parent_key, attachment_key, pdf_path, pdf_result,
                            model_result, location_validation, semantic_audit, semantic_passed,
                            semantic_issues, hard_structural_issues, import_result, run_stamp,
                            semantic_gate_passed=semantic_gate_passed,
                            review_flags=review_flags,
                            auto_import_eligible=import_eligible,
                        )
                        draft_json = str(json_path)

                    if status in {"REVIEW_REQUIRED", "OUT_OF_SCOPE", "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"}:
                        review_record = {
                            "timestamp_utc": timestamp, "study_id": sid, "title": title,
                            "doi": doi, "status": status,
                            "reason": reason or "Automatic gates did not all pass.",
                            "draft_json": draft_json,
                        }
                        _record_review(review_path, review_record)
                        if _requires_manual_entry(status):
                            _record_manual_entry(manual_entry_path, {
                                **review_record, "processing_status": status,
                            })
                        else:
                            _remove_manual_entry(manual_entry_path, sid)
                    elif status == "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED":
                        _remove_review(review_path, sid)
                        _remove_manual_entry(manual_entry_path, sid)
                    _append_jsonl(log_path, {
                        "timestamp_utc": timestamp, "study_id": sid, "title": title,
                        "doi": doi, "zotero_parent_key": parent_key,
                        "zotero_attachment_key": attachment_key,
                        "pdf_selection": pdf_reason,
                        "quote_location_status": location_validation.get("overall_status"),
                        "exposure_scope_filter": scope_report,
                        "semantic_audit_passed": semantic_passed,
                        "semantic_gate_passed_with_review_policy": semantic_gate_passed,
                        "human_review_flags": review_flags,
                        "hard_structural_issues": hard_structural_issues,
                        "soft_structural_review_flags": structural_review_flags,
                        "quote_hard_issues": quote_hard_issues,
                        "status": status, "reason": reason,
                        "draft_json": draft_json,
                        "draft_csv": str(csv_path),
                        "import_result": import_result,
                    })
                    state.upsert(
                        sid, status, current_stage="COMPLETE", attachment_key=attachment_key,
                        import_status=(import_result or {}).get("status"),
                        expected_treatment_ids=[group.get("Treatment_ID") for group in groups],
                        last_error=None, error_type=None, http_status=None, next_retry_at=None,
                    )
                    print(
                        f"  -> {status} | groups={len(groups)} | "
                        f"quotes={location_validation.get('overall_status')} | "
                        f"scope={scope_status} | semantic={'PASS' if semantic_gate_passed and not semantic_review_flags else ('PASS_WITH_REVIEW_NOTES' if semantic_gate_passed else 'REVIEW')}"
                    )
                    if review_flags:
                        print(f"     Human review flags retained in Notes: {len(review_flags)}")
                    repair_count = len(model_result.get("evidence_repair_log", []))
                    if repair_count:
                        print(f"     Evidence repairs applied (all source-page checked): {repair_count}")
                    if import_result:
                        print(
                            f"     Excel rows {import_result['first_row']}-{import_result['last_row']} added; "
                            f"backup: {import_result.get('backup_path')}"
                        )
                    elif reason:
                        print(f"     {reason[:240]}")
                    print(f"     Draft: {draft_json}\n")

                except (ZoteroResourceNotFoundError, ZoteroAttachmentUnavailableError) as exc:
                    counters["review_required"] += 1
                    reason = f"Zotero resource/PDF is unavailable for this study: {exc}"
                    review_record = {
                        "timestamp_utc": timestamp, "study_id": sid, "title": title,
                        "doi": doi, "status": "REVIEW_REQUIRED", "reason": reason,
                        "draft_json": draft_json,
                    }
                    _record_review(review_path, review_record)
                    _record_manual_entry(manual_entry_path, {
                        **review_record, "processing_status": "REVIEW_REQUIRED",
                    })
                    _append_jsonl(log_path, {
                        "timestamp_utc": timestamp, "study_id": sid,
                        "status": "REVIEW_REQUIRED", "reason": reason,
                    })
                    print(f"  -> REVIEW: {reason[:260]}\n")
                except (ZoteroConnectionError, WorkbookContractError, WorkbookImportError) as exc:
                    counters["failed"] += 1
                    reason = f"Fatal batch dependency error: {type(exc).__name__}: {exc}"
                    state.upsert(sid, "FAILED_PERMANENT", current_stage="BATCH_DEPENDENCY", last_error=str(exc), error_type=type(exc).__name__)
                    review_record = {
                        "timestamp_utc": timestamp, "study_id": sid, "title": title,
                        "doi": doi, "status": "FAILED", "reason": reason, "draft_json": draft_json,
                    }
                    _record_review(review_path, review_record)
                    _record_manual_entry(manual_entry_path, {
                        **review_record, "processing_status": "FAILED",
                    })
                    _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": "FAILED", "reason": reason})
                    print(f"  -> FATAL: {reason}\n")
                    break
                except GeminiGenerationError as exc:
                    counters["failed"] += 1
                    reason = f"Gemini generation failed: {exc}"
                    saved_failure_state = state.article(sid) or {}
                    if saved_failure_state.get("status") not in {"RETRY_PENDING", "API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR"}:
                        state.upsert(
                            sid, "FAILED_PERMANENT", current_stage=saved_failure_state.get("current_stage") or "EXTRACTION",
                            last_error=str(exc), error_type="GENERATION_OR_PARSE_FAILURE",
                            http_status=getattr(exc, "http_status", None),
                        )
                    raw_response_file = ""
                    raw_response_text = getattr(exc, "raw_response_text", None)
                    finish_reason = getattr(exc, "finish_reason", None) or ""
                    if raw_response_text:
                        try:
                            failure_dir = PROJECT_ROOT / "data" / "model_failures"
                            failure_dir.mkdir(parents=True, exist_ok=True)
                            raw_path = failure_dir / (
                                f"{_safe_name(sid)}_{_safe_name(run_stamp)}_raw_response.txt"
                            )
                            raw_path.write_text(raw_response_text, encoding="utf-8")
                            raw_response_file = str(raw_path)
                            reason += (
                                f" | Raw model response saved locally to {raw_path.relative_to(PROJECT_ROOT)}"
                                f" (finish_reason={finish_reason or 'unknown'})."
                            )
                        except OSError as write_error:
                            reason += f" | Could not save raw model response: {write_error}"
                    review_record = {
                        "timestamp_utc": timestamp, "study_id": sid, "title": title,
                        "doi": doi, "status": "FAILED", "reason": reason, "draft_json": draft_json,
                        "raw_response_file": raw_response_file,
                        "finish_reason": finish_reason,
                    }
                    _record_review(review_path, review_record)
                    _record_manual_entry(manual_entry_path, {
                        **review_record, "processing_status": "FAILED",
                    })
                    _append_jsonl(log_path, {
                        "timestamp_utc": timestamp, "study_id": sid, "status": "FAILED",
                        "reason": reason, "raw_response_file": raw_response_file,
                        "finish_reason": finish_reason,
                        "raw_response_chars": len(raw_response_text) if raw_response_text else 0,
                    })
                    print(f"  -> FAILED: {reason[:360]}\n")
                    if "HTTP 429" in str(exc):
                        print(
                            f"Stopping batch because Gemini returned 429 after retries. "
                            f"After quota reset, resume from this study with: "
                            f"python run_batch.py --start {sid} --auto-import --retry-review"
                        )
                        break
                except (FileNotFoundError, ValueError, OSError) as exc:
                    counters["failed"] += 1
                    reason = f"{type(exc).__name__}: {exc}"
                    state.upsert(sid, "FAILED_PERMANENT", current_stage="LOCAL_PROCESSING", last_error=str(exc), error_type=type(exc).__name__)
                    review_record = {
                        "timestamp_utc": timestamp, "study_id": sid, "title": title,
                        "doi": doi, "status": "FAILED", "reason": reason, "draft_json": draft_json,
                    }
                    _record_review(review_path, review_record)
                    _record_manual_entry(manual_entry_path, {
                        **review_record, "processing_status": "FAILED",
                    })
                    _append_jsonl(log_path, {"timestamp_utc": timestamp, "study_id": sid, "status": "FAILED", "reason": reason})
                    print(f"  -> FAILED: {reason}\n")

                if args.delay and queue_index < len(queue):
                    time.sleep(args.delay)

    except KeyboardInterrupt:
        print("\nBatch cancelled by user. Previously imported studies remain committed and logged.")
    except (ZoteroConnectionError, WorkbookContractError, GeminiConfigurationError, GeminiGenerationError, OSError) as exc:
        counters["failed"] += 1
        reason = f"Batch startup/dependency failure: {type(exc).__name__}: {exc}"
        _append_jsonl(log_path, {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "status": "FAILED",
            "reason": reason,
        })
        print(f"\nBATCH STOPPED: {reason}")
    finally:
        zotero.session.close()

    print("\nBATCH SUMMARY")
    for key, value in counters.items():
        print(f"{key.replace('_', ' ').title()}: {value}")
    print(f"Run log: {log_path}")
    print(f"Review queue: {review_path}")
    print(f"Deferred manual-entry queue: {manual_entry_path} ({len(_read_manual_entry_records(manual_entry_path))} pending article(s))")
    print("Manual entry is deferred until the full automated article batch is complete; no manual-entry form is created during processing.")
    if backup_path:
        print(f"Pre-batch backup: {backup_path}")
    print("Only fish in-vivo groups passing hard scope/design/workbook gates can be imported; uncertain treatment fields are retained with HUMAN REVIEW REQUIRED in Notes.")
    return 0 if counters["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
