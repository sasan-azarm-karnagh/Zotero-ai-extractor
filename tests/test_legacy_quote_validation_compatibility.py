from import_validated_drafts import _draft_block_reason


def _payload(validation):
    return {
        "auto_import_eligible": True,
        "exposure_scope_filter": {
            "overall_status": "PASS",
            "unresolved_group_count": 0,
        },
        "semantic_gate_passed_with_review_policy": True,
        "structural_issues": [],
        "model_response": {
            "exposure_groups": [
                {
                    "Study_ID": "S9999",
                    "Notes": "",
                    "Co_Exposure": "NO",
                    "Co_Exposure_Details": "NR",
                }
            ]
        },
        "validation": validation,
    }


def _legacy(status="QUOTE_LOCATION_PASS", group_status=None, issues=None, top_issues=None):
    group_status = group_status or status
    issues = issues or []
    return {
        "overall_status": status,
        "issues": list(issues if top_issues is None else top_issues),
        "groups": [
            {
                "group_index": 1,
                "quote_located_fields": ["Co_Exposure", "Co_Exposure_Details"],
                "issues": list(issues),
                "status": group_status,
            }
        ],
    }


def test_legacy_quote_location_pass_is_accepted():
    payload = _payload(_legacy())
    assert _draft_block_reason(payload, "S9999") is None


def test_legacy_review_required_is_soft_and_preserved_in_notes():
    issue = "Evidence quote for Co_Exposure_Details was not found on cited page 2."
    payload = _payload(
        _legacy(status="REVIEW_REQUIRED", group_status="REVIEW_REQUIRED", issues=[issue])
    )

    assert _draft_block_reason(payload, "S9999") is None
    notes = payload["model_response"]["exposure_groups"][0]["Notes"]
    assert "HUMAN REVIEW REQUIRED" in notes
    assert "Co_Exposure_Details" in notes
    assert issue in notes


def test_legacy_pending_revalidation_is_blocked():
    payload = _payload(_legacy(status="PENDING_REVALIDATION"))
    reason = _draft_block_reason(payload, "S9999")
    assert reason is not None
    assert "pending revalidation" in reason


def test_legacy_group_count_mismatch_is_blocked():
    validation = _legacy()
    validation["groups"] = []
    payload = _payload(validation)

    reason = _draft_block_reason(payload, "S9999")
    assert reason is not None
    assert "group count" in reason


def test_legacy_group_index_mismatch_is_blocked():
    validation = _legacy()
    validation["groups"][0]["group_index"] = 2
    payload = _payload(validation)

    reason = _draft_block_reason(payload, "S9999")
    assert reason is not None
    assert "group index mismatch" in reason


def test_unassigned_legacy_top_level_issue_is_blocked():
    validation = _legacy()
    validation["issues"] = ["An issue with no group assignment."]
    payload = _payload(validation)

    reason = _draft_block_reason(payload, "S9999")
    assert reason is not None
    assert "unassigned top-level issue" in reason
