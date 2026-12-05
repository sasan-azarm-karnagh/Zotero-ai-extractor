from import_validated_drafts import _draft_block_reason, _rows_for_import


def _payload():
    return {
        "metadata": {
            "study_id": "S0105",
            "catalog_metadata_fields": {
                "Species": "Danio rerio",
                "Life_Stage": "Adult",
            },
        },
        "auto_import_eligible": True,
        "semantic_gate_passed_with_review_policy": True,
        "structural_issues": [],
        "human_review_flags": [
            {"group_index": 1, "field": "Particle_Shape"}
        ],
        "exposure_scope_filter": {
            "overall_status": "PASS",
            "unresolved_group_count": 0,
        },
        # A valid quote-validation payload must include one summary per group.
        "quote_location_validation": {
            "overall_status": "QUOTE_LOCATION_PASS",
            "issues": [],
            "groups": [
                {
                    "issues": [],
                    "field_issues": {},
                }
            ],
        },
        "model_response": {
            "exposure_groups": [
                {
                    "Study_ID": "S0105",
                    "Notes": "NR; HUMAN REVIEW REQUIRED",
                    "Focal_Organism": "Danio rerio",
                }
            ]
        },
    }


def test_valid_draft_with_review_note_is_eligible():
    assert _draft_block_reason(
        _payload(),
        "S0105",
        {"species": "Danio rerio", "common_name": "zebrafish"},
    ) is None

    rows = _rows_for_import(
        _payload(),
        {
            "species": "Danio rerio; Oryzias latipes",
            "life_stage": "Adult",
        },
    )
    assert rows[0]["Study_ID"] == "S0105"
    assert rows[0]["Species"] == "Danio rerio; Oryzias latipes"
    assert rows[0]["Life_Stage"] == "Adult"


def test_draft_with_unresolved_scope_is_blocked():
    payload = _payload()
    payload["exposure_scope_filter"]["overall_status"] = "REVIEW_REQUIRED"

    reason = _draft_block_reason(
        payload, "S0105", {"species": "Danio rerio"}
    )
    assert reason is not None
    assert "scope" in reason.lower()


def test_missing_human_review_note_is_added_before_import():
    payload = _payload()
    payload["model_response"]["exposure_groups"][0]["Notes"] = "NR"

    assert _draft_block_reason(
        payload, "S0105", {"species": "Danio rerio"}
    ) is None
    assert "HUMAN REVIEW REQUIRED" in (
        payload["model_response"]["exposure_groups"][0]["Notes"]
    )


def test_focal_species_is_not_compared_with_authoritative_studies_metadata():
    assert _draft_block_reason(
        _payload(),
        "S0105",
        {
            "species": "Channa punctata",
            "common_name": "spotted snakehead",
        },
    ) is None


def test_gemini_species_and_life_stage_cannot_override_studies_values():
    payload = _payload()
    payload["model_response"]["exposure_groups"][0]["Species"] = "Channa punctata"
    payload["model_response"]["exposure_groups"][0]["Life_Stage"] = "Larva"

    rows = _rows_for_import(
        payload,
        {"species": "Danio rerio", "life_stage": "Adult"},
    )
    assert rows[0]["Species"] == "Danio rerio"
    assert rows[0]["Life_Stage"] == "Adult"


def test_quote_location_field_failure_is_soft_and_does_not_block_import():
    payload = _payload()
    payload["quote_location_validation"] = {
        "groups": [
            {
                "issues": ["Quote location unavailable for Exposure_Route"],
                "field_issues": {
                    "Exposure_Route": ["Quote location unavailable"]
                },
            }
        ]
    }

    reason = _draft_block_reason(payload, "S0105")

    assert reason is None
    notes = payload["model_response"]["exposure_groups"][0]["Notes"]
    assert "HUMAN REVIEW REQUIRED" in notes
    assert "Exposure_Route" in notes


def test_quote_validation_group_count_mismatch_is_reviewed_not_blocked():
    payload = _payload()
    payload["quote_location_validation"] = {"groups": []}

    reason = _draft_block_reason(payload, "S0105")

    assert reason is None
    notes = payload["model_response"]["exposure_groups"][0]["Notes"]
    assert "HUMAN REVIEW REQUIRED" in notes
    assert "Quote-validation summary is missing" in notes


def test_malformed_quote_validation_summary_is_reviewed_not_blocked():
    payload = _payload()
    payload["quote_location_validation"] = {
        "groups": [None]
    }

    reason = _draft_block_reason(payload, "S0105")

    assert reason is None
    notes = payload["model_response"]["exposure_groups"][0]["Notes"]
    assert "HUMAN REVIEW REQUIRED" in notes
    assert "malformed" in notes.lower()


def test_revalidation_hard_issues_block_import(monkeypatch):
    import import_validated_drafts

    def fake_annotate(groups, validation, prior_flags=None):
        return prior_flags or [], [
            "Quote-validation group count does not match retained fish groups."
        ]

    monkeypatch.setattr(
        import_validated_drafts,
        "annotate_groups_for_review",
        fake_annotate,
    )

    payload = _payload()
    reason = import_validated_drafts._draft_block_reason(
        payload, "S0105"
    )

    assert reason is not None
    assert "hard issues" in reason.lower()


def test_reconcile_processing_state_requires_all_expected_treatment_ids(tmp_path):
    from core.processing_state import ProcessingState
    from import_validated_drafts import _reconcile_processing_state

    state = ProcessingState(tmp_path / "state.sqlite3")
    state.upsert(
        "S0110", "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED",
        expected_treatment_ids=["S0110_T1", "S0110_T2"],
    )
    snapshot = {"existing_study_ids": {"S0110"}, "existing_treatment_ids": {"S0110_T1"}}

    count, messages = _reconcile_processing_state(snapshot, state, commit=True)

    assert count == 0
    assert "missing expected Treatment_ID" in messages[0]
    assert state.article("S0110")["status"] == "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED"


def test_reconcile_processing_state_marks_imported_only_when_all_rows_exist(tmp_path):
    from core.processing_state import ProcessingState
    from import_validated_drafts import _reconcile_processing_state

    state = ProcessingState(tmp_path / "state.sqlite3")
    state.upsert(
        "S0110", "AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED",
        expected_treatment_ids=["S0110_T1", "S0110_T2"],
    )
    snapshot = {"existing_study_ids": {"S0110"}, "existing_treatment_ids": {"S0110_T1", "S0110_T2"}}

    count, messages = _reconcile_processing_state(snapshot, state, commit=True)

    assert count == 1
    assert messages == ["SYNCED S0110: AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED -> IMPORTED_WITH_HUMAN_REVIEW_NOTES"]
    record = state.article("S0110")
    assert record["status"] == "IMPORTED_WITH_HUMAN_REVIEW_NOTES"
    assert record["import_status"] == "IMPORTED"


def test_reconcile_processing_state_dry_run_does_not_modify_sqlite(tmp_path):
    from core.processing_state import ProcessingState
    from import_validated_drafts import _reconcile_processing_state

    state = ProcessingState(tmp_path / "state.sqlite3")
    state.upsert("S0113", "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED", expected_treatment_ids=["S0113_T1"])
    snapshot = {"existing_study_ids": {"S0113"}, "existing_treatment_ids": {"S0113_T1"}}

    count, messages = _reconcile_processing_state(snapshot, state, commit=False)

    assert count == 1
    assert messages == ["WOULD SYNC S0113: AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED -> IMPORTED"]
    assert state.article("S0113")["status"] == "AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED"
