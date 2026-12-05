"""Generate offline coverage and failed-recovery reports for the Zotero batch.

This utility performs no Zotero/Gemini requests and never modifies the workbook.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.workbook_manager import load_workbook_snapshot

ROOT = Path(__file__).resolve().parent


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file() or path.stat().st_size == 0:
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_state(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM articles").fetchall()
        except sqlite3.OperationalError:
            return {}
    return {str(row["study_id"]): dict(row) for row in rows}


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create offline operational coverage and failed-recovery reports.")
    parser.add_argument("--workbook", type=Path, default=ROOT / "data" / "Main-Excel.xlsx")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "operational_reports")
    args = parser.parse_args()
    workbook = args.workbook if args.workbook.is_absolute() else (ROOT / args.workbook)
    snapshot = load_workbook_snapshot(workbook)
    state = read_state(ROOT / "data" / "processing_state.sqlite3")
    review = {str(r.get("study_id", "")).strip(): r for r in read_csv(ROOT / "data" / "review_queue" / "review_queue.csv") if r.get("study_id")}
    manual = {str(r.get("study_id", "")).strip(): r for r in read_csv(ROOT / "data" / "review_queue" / "manual_entry_queue.csv") if r.get("study_id")}
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    coverage: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for study in snapshot["catalog"]:
        sid = study["study_id"]
        st = state.get(sid, {})
        rv = review.get(sid, {})
        imported = sid in snapshot["existing_study_ids"]
        status = str(st.get("status") or rv.get("status") or "UNPROCESSED")
        draft = str(rv.get("draft_json") or "")
        draft_path = Path(draft) if draft else None
        draft_exists = bool(draft_path and (draft_path.is_file() or (ROOT / draft_path).is_file() or (ROOT / "data" / "extraction_drafts" / draft_path.name).is_file()))
        if imported:
            bucket = "IMPORTED"
        elif status in {"FAILED", "FAILED_PERMANENT", "RETRY_PENDING", "API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR"}:
            bucket = "FAILED_OR_RECOVERY_PENDING"
        elif status in {"REVIEW_REQUIRED", "OUT_OF_SCOPE"}:
            bucket = status
        elif status.startswith("AUTO_IMPORT_ELIGIBLE"):
            bucket = "ELIGIBLE_NOT_IMPORTED"
        elif status in {"IMPORTED", "IMPORTED_WITH_HUMAN_REVIEW_NOTES"}:
            bucket = "STATE_SAYS_IMPORTED_BUT_WORKBOOK_MISSING"
        elif status == "UNPROCESSED":
            bucket = "UNPROCESSED"
        else:
            bucket = "PROCESSED_OTHER"
        counts[bucket] += 1
        record = {
            "study_id": sid, "title": study.get("title", ""), "doi": study.get("doi", ""),
            "species": study.get("species", ""), "life_stage": study.get("life_stage", ""),
            "coverage_status": bucket, "sqlite_status": st.get("status", ""),
            "sqlite_stage": st.get("current_stage", ""), "review_status": rv.get("status", ""),
            "reason": rv.get("reason") or st.get("last_error") or "",
            "draft_path": draft, "draft_exists": draft_exists,
            "manual_entry_status": manual.get(sid, {}).get("manual_entry_status", ""),
            "import_status": st.get("import_status", ""),
        }
        coverage.append(record)
        if bucket == "FAILED_OR_RECOVERY_PENDING":
            reason = str(record["reason"])
            reason_l = reason.casefold()
            finish = str(rv.get("finish_reason", ""))
            if "max_tokens" in finish.casefold() or "max_tokens" in reason_l or "could not be parsed as json" in reason_l:
                recovery = "NEEDS_TRUNCATION_STRATEGY_NOT_AUTO_RETRY"
            elif any(x in reason_l for x in ("503", "429", "500", "502", "504", "readerror", "connection", "timeout", "timed out", "winerror 10053", "winerror 10054")) or status in {"RETRY_PENDING", "API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR"}:
                recovery = "RETRYABLE_TRANSIENT"
            else:
                recovery = "MANUAL_DIAGNOSIS"
            failed.append({
                "study_id": sid, "title": study.get("title", ""), "doi": study.get("doi", ""),
                "status": status, "recovery_class": recovery, "reason": reason,
                "finish_reason": finish, "raw_response_file": rv.get("raw_response_file", ""),
                "draft_path": draft, "sqlite_stage": st.get("current_stage", ""),
                "retry_count": st.get("retry_count", ""),
            })

    fields = list(coverage[0]) if coverage else ["study_id", "coverage_status"]
    failed_fields = list(failed[0]) if failed else ["study_id", "recovery_class"]
    coverage_path = output_dir / f"article_coverage_{timestamp}.csv"
    failed_path = output_dir / f"failed_recovery_{timestamp}.csv"
    summary_path = output_dir / f"operational_summary_{timestamp}.json"
    write_csv(coverage_path, coverage, fields)
    write_csv(failed_path, failed, failed_fields)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "workbook": str(workbook), "catalog_studies": snapshot["study_count"],
        "exposure_rows": snapshot["exposure_row_count"],
        "represented_studies": len(snapshot["existing_study_ids"]),
        "coverage_counts": dict(counts),
        "failed_or_recovery_records": len(failed),
        "failed_recovery_counts": dict(Counter(r["recovery_class"] for r in failed)),
        "files": {"coverage_csv": str(coverage_path), "failed_recovery_csv": str(failed_path)},
        "note": "Offline report only. No Zotero/Gemini calls and no workbook writes were performed.",
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
