import csv

from run_batch import _read_review_records, _record_review, _remove_review


def _record(status, reason):
    return {
        "timestamp_utc": "2026-11-07T00:00:00+00:00",
        "study_id": "S0028",
        "title": "Example paper",
        "doi": "10.1000/example",
        "status": status,
        "reason": reason,
        "draft_json": "data/extraction_drafts/example.json",
    }


def test_review_queue_upserts_latest_state_and_removes_imported_study(tmp_path):
    path = tmp_path / "review_queue.csv"
    _record_review(path, _record("REVIEW_REQUIRED", "quote issue"))
    _record_review(path, _record("FAILED", "temporary error"))

    records = _read_review_records(path)
    assert len(records) == 1
    assert records[0]["status"] == "FAILED"
    assert records[0]["reason"] == "temporary error"

    _remove_review(path, "S0028")
    assert _read_review_records(path) == []

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        assert next(csv.reader(handle))[0] == "timestamp_utc"



def test_semantic_audit_runs_for_scope_passed_species_when_another_species_call_failed():
    from run_batch import _can_run_semantic_audit

    result = {
        "multi_species_extraction": True,
        "species_extraction_reports": [
            {"species": "Danio rerio", "group_count": 8, "scope_status": "PASS", "validation_status": "REVIEW_REQUIRED"},
            {"species": "Oryzias melastigma", "group_count": 0, "scope_status": "REVIEW_REQUIRED", "failure": "HTTP 503"},
        ],
    }
    assert _can_run_semantic_audit(result, "REVIEW_REQUIRED") is True


def test_semantic_audit_remains_blocked_when_any_returned_species_has_unresolved_scope():
    from run_batch import _can_run_semantic_audit

    result = {
        "multi_species_extraction": True,
        "species_extraction_reports": [
            {"species": "Danio rerio", "group_count": 8, "scope_status": "PASS"},
            {"species": "Oryzias melastigma", "group_count": 2, "scope_status": "REVIEW_REQUIRED"},
        ],
    }
    assert _can_run_semantic_audit(result, "REVIEW_REQUIRED") is False


def test_resume_review_ids_are_read_from_review_queue_when_sqlite_is_empty(tmp_path):
    from run_batch import _review_study_ids, _record_review

    path = tmp_path / "review_queue.csv"
    _record_review(path, {**_record("REVIEW_REQUIRED", "temporary API failure"), "study_id": "S0096"})
    assert _review_study_ids(path) == {"S0096"}


def test_resume_uses_canonical_checkpoint_when_sqlite_pointer_is_missing(tmp_path):
    from run_batch import _resume_checkpoint_path

    checkpoint = tmp_path / "S0096_extraction.json"
    checkpoint.write_text("{}", encoding="utf-8")
    assert _resume_checkpoint_path({}, checkpoint, True) == checkpoint
    assert _resume_checkpoint_path({}, checkpoint, False) is None


def test_deferred_manual_entry_queue_upserts_full_article_and_marks_after_batch(tmp_path):
    from run_batch import _read_manual_entry_records, _record_manual_entry

    path = tmp_path / "manual_entry_queue.csv"
    base = {
        "timestamp_utc": "2026-11-16T15:00:00+00:00",
        "study_id": "S0096",
        "title": "Multi-species paper",
        "doi": "10.1000/example",
        "status": "FAILED",
        "reason": "Oryzias melastigma: HTTP 503",
        "draft_json": "draft.json",
        "processing_status": "FAILED",
    }
    _record_manual_entry(path, base)
    _record_manual_entry(path, {**base, "reason": "Updated failure reason"})

    records = _read_manual_entry_records(path)
    assert len(records) == 1
    assert records[0]["study_id"] == "S0096"
    assert records[0]["manual_entry_status"] == "PENDING_AFTER_BATCH"
    assert records[0]["manual_entry_timing"] == "AFTER_ALL_ARTICLES_PROCESSED"
    assert records[0]["reason"] == "Updated failure reason"


def test_deferred_manual_entry_queue_excludes_out_of_scope_and_review_note_only_by_policy(tmp_path):
    from run_batch import _read_manual_entry_records, _record_manual_entry

    path = tmp_path / "manual_entry_queue.csv"
    _record_manual_entry(path, {**_record("REVIEW_REQUIRED", "hard gate failed"), "processing_status": "REVIEW_REQUIRED"})
    _record_manual_entry(path, {**_record("OUT_OF_SCOPE", "not a fish in-vivo study"), "study_id": "S0030", "processing_status": "OUT_OF_SCOPE"})
    _record_manual_entry(path, {**_record("AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED", "limited field flags"), "study_id": "S0031", "processing_status": "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"})
    records = _read_manual_entry_records(path)
    assert [row["study_id"] for row in records] == ["S0028"]


def test_manual_entry_queue_is_reconciled_after_human_import(tmp_path):
    from run_batch import _read_manual_entry_records, _record_manual_entry, _reconcile_manual_entry_queue

    path = tmp_path / "manual_entry_queue.csv"
    _record_manual_entry(path, {**_record("FAILED", "Gemini 503"), "processing_status": "FAILED"})
    _record_manual_entry(path, {**_record("REVIEW_REQUIRED", "incomplete extraction"), "study_id": "S0030", "processing_status": "REVIEW_REQUIRED"})

    _reconcile_manual_entry_queue(path, {"S0028"})
    records = _read_manual_entry_records(path)
    assert [row["study_id"] for row in records] == ["S0030"]


def test_only_failed_or_hard_review_required_articles_need_full_manual_entry():
    from run_batch import _requires_manual_entry

    assert _requires_manual_entry("FAILED") is True
    assert _requires_manual_entry("REVIEW_REQUIRED") is True
    assert _requires_manual_entry("OUT_OF_SCOPE") is False
    assert _requires_manual_entry("AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED") is False
    assert _requires_manual_entry("AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED") is False



def test_migrate_review_queue_to_manual_entry_migrates_only_hard_failures(tmp_path):
    from run_batch import _migrate_review_queue_to_manual_entry, _read_manual_entry_records

    review_path = tmp_path / "review_queue.csv"
    manual_path = tmp_path / "manual_entry_queue.csv"
    records = [
        {**_record("REVIEW_REQUIRED", "incomplete extraction"), "study_id": "S0096", "raw_response_file": "raw.txt", "finish_reason": "MAX_TOKENS"},
        {**_record("FAILED", "Gemini HTTP 503"), "study_id": "S0097"},
        {**_record("OUT_OF_SCOPE", "not an in-vivo fish study"), "study_id": "S0098"},
        {**_record("AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED", "review notes only"), "study_id": "S0099"},
    ]
    from run_batch import _record_review
    for record in records:
        _record_review(review_path, record)

    assert _migrate_review_queue_to_manual_entry(review_path, manual_path) == 2
    migrated = _read_manual_entry_records(manual_path)
    assert {row["study_id"] for row in migrated} == {"S0096", "S0097"}
    s0096 = next(row for row in migrated if row["study_id"] == "S0096")
    assert s0096["processing_status"] == "REVIEW_REQUIRED"
    assert s0096["draft_json"] == records[0]["draft_json"]
    assert s0096["raw_response_file"] == "raw.txt"
    assert s0096["finish_reason"] == "MAX_TOKENS"
    assert s0096["manual_entry_status"] == "PENDING_AFTER_BATCH"


def test_migration_is_idempotent_and_updates_existing_manual_queue_row(tmp_path):
    from run_batch import _migrate_review_queue_to_manual_entry, _read_manual_entry_records, _record_manual_entry, _record_review
    review_path = tmp_path / "review_queue.csv"
    manual_path = tmp_path / "manual_entry_queue.csv"
    _record_review(review_path, {**_record("FAILED", "latest failure"), "processing_status": "FAILED"})
    _record_manual_entry(manual_path, {**_record("FAILED", "old failure"), "processing_status": "FAILED"})
    _migrate_review_queue_to_manual_entry(review_path, manual_path)
    _migrate_review_queue_to_manual_entry(review_path, manual_path)
    migrated = _read_manual_entry_records(manual_path)
    assert len(migrated) == 1
    assert migrated[0]["reason"] == "latest failure"
