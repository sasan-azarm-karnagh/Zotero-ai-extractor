"""Offline migration of hard-review records into the deferred manual-entry queue.

Run from the project root: python reconcile_manual_entry_queue.py
Only review_queue.csv and manual_entry_queue.csv are read/written. Gemini,
Zotero, and the Excel workbook are not accessed.
"""
from pathlib import Path
from run_batch import _migrate_review_queue_to_manual_entry, _read_manual_entry_records


def main() -> int:
    queue_dir = Path(__file__).resolve().parent / "data" / "review_queue"
    review_path = queue_dir / "review_queue.csv"
    manual_path = queue_dir / "manual_entry_queue.csv"
    if not review_path.is_file():
        print(f"Review queue not found: {review_path}")
        return 2
    migrated = _migrate_review_queue_to_manual_entry(review_path, manual_path)
    print(f"Synchronized hard-review records: {migrated}")
    print(f"Pending manual-entry records: {len(_read_manual_entry_records(manual_path))}")
    print("No Gemini, Zotero, or Excel workbook access was performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
