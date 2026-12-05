from run_batch import _build_batch_queue


def _catalog(*ids):
    return [{"study_id": sid, "title": sid} for sid in ids]


def _ids(rows):
    return [row["study_id"] for row in rows]


def test_normal_run_skips_any_study_already_recorded_in_sqlite():
    catalog = _catalog("S0028", "S0029", "S0030", "S0031")
    state = {
        "S0028": {"status": "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED"},
        "S0029": {"status": "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"},
        "S0030": {"status": "FAILED_PERMANENT"},
    }

    queue = _build_batch_queue(
        catalog, set(), 28, set(), state,
    )

    assert _ids(queue) == ["S0031"]


def test_normal_run_still_holds_historical_review_queue_records():
    catalog = _catalog("S0028", "S0029", "S0030")
    queue = _build_batch_queue(
        catalog, set(), 28, {"S0029"}, {},
    )
    assert _ids(queue) == ["S0028", "S0030"]


def test_retry_review_selects_only_review_queue_and_review_required_state():
    catalog = _catalog("S0028", "S0029", "S0030", "S0031")
    state = {
        "S0028": {"status": "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"},
        "S0029": {"status": "REVIEW_REQUIRED"},
        "S0030": {"status": "FAILED_PERMANENT"},
    }

    queue = _build_batch_queue(
        catalog, set(), 28, {"S0031"}, state, retry_review=True,
    )

    assert _ids(queue) == ["S0029", "S0031"]


def test_resume_selects_only_requested_interrupted_or_transient_ids():
    catalog = _catalog("S0028", "S0029", "S0030")
    state = {
        "S0028": {"status": "PROCESSING"},
        "S0029": {"status": "RETRY_PENDING"},
        "S0030": {"status": "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED"},
    }

    queue = _build_batch_queue(
        catalog, set(), 28, set(), state,
        requested_ids={"S0028", "S0029"}, resume=True,
    )

    assert _ids(queue) == ["S0028", "S0029"]


def test_retry_failed_selects_only_requested_retryable_ids():
    catalog = _catalog("S0028", "S0029", "S0030")
    state = {
        "S0028": {"status": "API_TIMEOUT"},
        "S0029": {"status": "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED"},
        "S0030": {"status": "FAILED_PERMANENT"},
    }

    queue = _build_batch_queue(
        catalog, set(), 28, set(), state,
        requested_ids={"S0028"}, retry_failed=True,
    )

    assert _ids(queue) == ["S0028"]


def test_queue_respects_workbook_gate_start_and_limit():
    catalog = _catalog("S0027", "S0028", "S0029", "S0030")
    queue = _build_batch_queue(
        catalog, {"S0028"}, 28, set(), {}, limit=1,
    )
    assert _ids(queue) == ["S0029"]
