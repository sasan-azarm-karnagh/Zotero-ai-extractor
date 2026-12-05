import run_batch


def test_scope_gate_accepts_passed_fish_in_vivo_study_with_review_note():
    assert run_batch._passes_import_gate("PASS", True, [], [], [{"Notes": "HUMAN REVIEW REQUIRED"}])


def test_scope_gate_rejects_non_pass_scope_even_with_review_note():
    assert not run_batch._passes_import_gate("OUT_OF_SCOPE", True, [], [], [{"Notes": "NR"}])
