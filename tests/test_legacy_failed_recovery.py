from pathlib import Path

from run_batch import _is_legacy_transient_failure, _legacy_retryable_failed_ids, _write_review_records


def test_legacy_transient_http_failure_is_retryable():
    assert _is_legacy_transient_failure({"status": "FAILED", "reason": "Gemini returned HTTP 503 UNAVAILABLE"})
    assert _is_legacy_transient_failure({"status": "FAILED", "reason": "ReadError [WinError 10053] connection aborted"})


def test_max_tokens_and_unknown_failures_are_not_blindly_retried():
    assert not _is_legacy_transient_failure({"status": "FAILED", "reason": "could not be parsed as JSON", "finish_reason": "FinishReason.MAX_TOKENS"})
    assert not _is_legacy_transient_failure({"status": "FAILED", "reason": "Unexpected schema issue"})
    assert not _is_legacy_transient_failure({"status": "REVIEW_REQUIRED", "reason": "HTTP 503"})


def test_legacy_failed_ids_are_deduplicated_and_status_scoped(tmp_path: Path):
    queue = tmp_path / "review.csv"
    _write_review_records(queue, [
        {"study_id": "S0042", "status": "FAILED", "reason": "ReadError connection aborted"},
        {"study_id": "S0042", "status": "FAILED", "reason": "HTTP 503"},
        {"study_id": "S0084", "status": "FAILED", "reason": "MAX_TOKENS JSON parse failure", "finish_reason": "MAX_TOKENS"},
        {"study_id": "S0096", "status": "REVIEW_REQUIRED", "reason": "HTTP 503"},
    ])
    assert _legacy_retryable_failed_ids(queue) == {"S0042"}
