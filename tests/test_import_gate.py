from run_batch import _passes_import_gate


def _eligible(**overrides):
    values = {
        "scope_status": "PASS",
        "semantic_gate_passed": True,
        "hard_structural_issues": [],
        "quote_hard_issues": [],
        "groups": [{"Study_ID": "S0028", "Notes": "NR"}],
    }
    values.update(overrides)
    return _passes_import_gate(**values)


def test_nr_and_human_review_note_do_not_block_import():
    assert _eligible(groups=[{"Notes": "NR; HUMAN REVIEW REQUIRED: concentration uncertain"}])


def test_hard_failures_block_import():
    assert not _eligible(scope_status="REVIEW_REQUIRED")
    assert not _eligible(semantic_gate_passed=False)
    assert not _eligible(hard_structural_issues=["missing Treatment_ID"])
    assert _eligible(quote_hard_issues=["evidence unavailable"])
