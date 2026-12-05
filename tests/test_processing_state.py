from core.processing_state import ProcessingState


def test_state_persists_retry_and_resume_selection(tmp_path):
    path = tmp_path / "state.sqlite3"
    state = ProcessingState(path)
    state.upsert("S0028", "RETRY_PENDING", current_stage="SEMANTIC_AUDIT")
    state.record_attempt("S0028", "SEMANTIC_AUDIT", 1, "FAILED", error_type="SERVER_ERROR", retry_delay_seconds=5)
    assert ProcessingState(path).eligible(retry_failed=True)[0]["study_id"] == "S0028"
    assert ProcessingState(path).status_counts() == {"RETRY_PENDING": 1}


def test_success_and_review_never_enter_retry_queue(tmp_path):
    state = ProcessingState(tmp_path / "state.sqlite3")
    state.upsert("S0028", "SUCCESS")
    state.upsert("S0029", "REVIEW_REQUIRED")
    assert state.eligible(retry_failed=True) == []



def test_resume_can_explicitly_include_review_queue_items(tmp_path):
    state = ProcessingState(tmp_path / "state.sqlite3")
    state.upsert("S0096", "REVIEW_REQUIRED", extraction_checkpoint="draft.json")
    assert state.eligible(resume=True) == []
    assert [row["study_id"] for row in state.eligible(resume=True, include_review=True)] == ["S0096"]
