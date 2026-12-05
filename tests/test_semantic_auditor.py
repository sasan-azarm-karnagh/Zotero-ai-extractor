from core.semantic_auditor import (
    AUDITABLE_MODEL_FIELDS,
    SEMANTIC_FIELDS,
    evaluate_semantic_audit,
    evaluate_semantic_audit_with_review_policy,
)


ARTICLE_TEXT = (
    "================ PAGE 1 ==================\n"
    "Fish were immersed in test water containing PS particles.\n"
)
ROUTE_QUOTE = "Fish were immersed in test water containing PS particles."


def _group():
    return {
        "Species": "Danio rerio",
        "Life_Stage": "Adult",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish",
        "Exposure_Route": "waterborne",
        "Polymer_Type": "PS",
        "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR",
        "Particle_Shape": "NR",
        "Concentration_Value": "10",
        "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7",
        "Exposure_Duration_Unit": "days",
        "Co_Exposure": "NO",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "evidence": [
            {
                "field": "Exposure_Route",
                "quote": ROUTE_QUOTE,
                "page": 1,
            }
        ],
    }


def _supported_check(field):
    check = {"field": field, "verdict": "SUPPORTED", "reason": "Directly supported."}
    if field == "Exposure_Route":
        check["evidence_quote"] = ROUTE_QUOTE
        check["evidence_page"] = 1
    return check


def test_semantic_gate_requires_supported_checks_for_every_populated_field():
    group = _group()
    fields = ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"] + [key for key in AUDITABLE_MODEL_FIELDS if group.get(key) and str(group.get(key)).upper() != "NR"]
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [
                _supported_check(field)
                for field in fields
            ],
            "issues": [],
        }],
    }
    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio", article_text=ARTICLE_TEXT
    )
    assert passed is True
    assert issues == []


def test_semantic_gate_fails_on_ambiguous_field_even_if_overall_passes():
    group = _group()
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [
                _supported_check(field)
                for field in ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"] + [f for f in AUDITABLE_MODEL_FIELDS if group.get(f) and str(group.get(f)).upper() != "NR"]
            ],
            "issues": [],
        }],
    }
    audit["groups"][0]["field_checks"][0]["verdict"] = "AMBIGUOUS"
    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio", article_text=ARTICLE_TEXT
    )
    assert passed is False
    assert any("AMBIGUOUS" in item for item in issues)


def test_semantic_gate_fails_when_an_extracted_field_is_omitted():
    group = _group()
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [],
            "issues": [],
        }],
    }
    passed, issues = evaluate_semantic_audit(audit, [group], target_species="Danio rerio")
    assert passed is False
    assert any("omitted field" in item for item in issues)


def test_semantic_prompt_applies_in_vivo_only_scope_and_preserves_post_exposure_assays():
    from core.semantic_auditor import build_semantic_audit_prompt

    prompt = build_semantic_audit_prompt(
        article_text="Fish were exposed in vivo; their isolated hearts were later analysed.",
        article_title="Example",
        doi="10.1000/example",
        study_id="S0001",
        groups=[_group()],
        target_species="Danio rerio",
    )
    assert "SCOPE POLICY — IN VIVO FISH ONLY" in prompt
    assert "downstream analytical assay does NOT turn the original exposure into ex vivo or in vitro" in prompt
    assert "Ex vivo, in vitro, and in silico groups" in prompt


def test_semantic_gate_audits_only_scope_for_excluded_groups():
    from core.semantic_auditor import evaluate_semantic_audit

    group = {"Exposure_Model": "Ex vivo", "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish", "Polymer_Type": "PS", "Concentration_Value": "10"}
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [{
                "field": "Exposure_Model", "verdict": "SUPPORTED",
                "reason": "The isolated heart was directly exposed outside the animal.",
            }, {
                "field": "Focal_Organism", "verdict": "SUPPORTED",
                "reason": "The isolated heart is from Danio rerio.",
            }, {
                "field": "Focal_Organism_Class", "verdict": "SUPPORTED",
                "reason": "Danio rerio is a fish.",
            }],
            "issues": [],
        }],
    }
    passed, issues = evaluate_semantic_audit(audit, [group], target_species="Danio rerio")
    assert passed is True
    assert issues == []


def test_semantic_gate_requires_exposure_model_check_for_all_groups():
    group = _group()
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{"group_index": 1, "status": "PASS", "field_checks": [], "issues": []}],
    }
    passed, issues = evaluate_semantic_audit(audit, [group], target_species="Danio rerio")
    assert passed is False
    assert any("Exposure_Model" in item for item in issues)


def test_semantic_gate_audits_treatment_fields_for_catalog_common_name_alias():
    group = _group()
    group["Focal_Organism"] = "zebrafish"
    fields = ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"] + [
        key for key in AUDITABLE_MODEL_FIELDS if group.get(key) and str(group.get(key)).upper() != "NR"
    ]
    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [
                _supported_check(field)
                for field in fields
            ],
            "issues": [],
        }],
    }
    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio", target_common_names="zebrafish",
        article_text=ARTICLE_TEXT,
    )
    assert passed is True
    assert issues == []



def _supported_audit_for_group(group):
    fields = ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"] + [
        key for key in AUDITABLE_MODEL_FIELDS
        if group.get(key) and str(group.get(key)).strip().upper() != "NR"
    ]
    return {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [_supported_check(field) for field in fields],
            "issues": [],
        }],
    }


def test_exposure_route_supported_without_article_text_fails_strict_gate():
    group = _group()
    audit = _supported_audit_for_group(group)

    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio"
    )

    assert passed is False
    assert any("Article text is unavailable" in issue for issue in issues)


def test_exposure_route_guard_rejects_quote_on_missing_page():
    from core.semantic_auditor import validate_exposure_route_support

    group = _group()
    check = _supported_check("Exposure_Route")
    check["evidence_page"] = 2

    valid, reason = validate_exposure_route_support(group, check, ARTICLE_TEXT)

    assert valid is False
    assert "does not contain page 2" in reason


def test_exposure_route_guard_requires_matching_field_specific_evidence():
    from core.semantic_auditor import validate_exposure_route_support

    group = _group()
    group["evidence"] = [
        item for item in group["evidence"]
        if item.get("field") != "Exposure_Route"
    ]
    check = _supported_check("Exposure_Route")

    valid, reason = validate_exposure_route_support(group, check, ARTICLE_TEXT)

    assert valid is False
    assert "does not match" in reason


def test_exposure_route_nr_does_not_invoke_evidence_guard():
    group = _group()
    group["Exposure_Route"] = "NR"
    audit = _supported_audit_for_group(group)

    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio"
    )

    assert passed is True
    assert issues == []


def test_review_policy_validates_supported_route_when_article_text_is_supplied():
    from core.semantic_auditor import evaluate_semantic_audit_with_review_policy

    group = _group()
    audit = _supported_audit_for_group(group)

    passed, flags, hard_issues = evaluate_semantic_audit_with_review_policy(
        audit, [group], target_species="Danio rerio", article_text=ARTICLE_TEXT
    )

    assert passed is True
    assert hard_issues == []
    assert not any(flag["field"] == "Exposure_Route" for flag in flags)


def test_review_policy_turns_invalid_supported_route_into_review_flag():
    from core.semantic_auditor import evaluate_semantic_audit_with_review_policy

    group = _group()
    audit = _supported_audit_for_group(group)

    passed, flags, hard_issues = evaluate_semantic_audit_with_review_policy(
        audit, [group], target_species="Danio rerio"
    )

    assert passed is True
    assert hard_issues == []
    route_flags = [flag for flag in flags if flag["field"] == "Exposure_Route"]
    assert len(route_flags) == 1
    assert route_flags[0]["requires_human_review"] is True
    assert "Article text is unavailable" in route_flags[0]["reason"]


def test_notes_is_context_only_and_not_a_required_semantic_field():
    from core.semantic_auditor import _expected_fields_for_group

    group = _group()
    group["Notes"] = "UV-aged particles; pending human verification."
    expected = _expected_fields_for_group(group, "Danio rerio")

    assert "Notes" not in expected
    assert "Notes" not in SEMANTIC_FIELDS

    audit = {
        "overall_status": "PASS",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "field_checks": [
                _supported_check(field)
                for field in expected
            ],
            "issues": [],
        }],
    }
    passed, issues = evaluate_semantic_audit(
        audit, [group], target_species="Danio rerio", article_text=ARTICLE_TEXT
    )
    assert passed is True
    assert issues == []


def test_design_issue_for_exposure_route_is_attributed_to_route_field_in_semantic_policy():
    group = _group()
    group["Exposure_Route"] = "NR"
    expected = [
        "Exposure_Model", "Focal_Organism", "Focal_Organism_Class",
        *[
            field for field in AUDITABLE_MODEL_FIELDS
            if str(group.get(field, "")).strip()
            and str(group.get(field, "")).strip().upper() != "NR"
        ],
    ]
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "REVIEW_REQUIRED",
        "design_issues": [
            "Exposure route is not explicitly reported in the source text for all groups, requiring human review."
        ],
        "groups": [{
            "group_index": 1,
            "status": "REVIEW_REQUIRED",
            "field_checks": [_supported_check(field) for field in expected],
            "issues": [],
        }],
    }

    passed, flags, hard = evaluate_semantic_audit_with_review_policy(
        audit, [group], target_species="Danio rerio", article_text=ARTICLE_TEXT
    )

    assert passed is True
    assert hard == []
    route_flags = [flag for flag in flags if flag["field"] == "Exposure_Route"]
    assert len(route_flags) == 1
    assert route_flags[0]["candidate_value"] == "NR"
    assert all(flag["field"] != "Treatment_Condition" for flag in flags)


def test_unlisted_fish_still_receives_treatment_field_audit():
    from core.semantic_auditor import _expected_fields_for_group

    group = {
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Salmo salar",
        "Focal_Organism_Class": "Fish",
        "Polymer_Type": "PS",
        "Concentration_Value": "10",
    }
    fields = _expected_fields_for_group(group, target_species="Danio rerio", target_common_names="zebrafish")
    assert "Polymer_Type" in fields
    assert "Concentration_Value" in fields


def _minimal_scope_group(name="Danio rerio"):
    return {
        "Exposure_Model": "In vivo",
        "Focal_Organism": name,
        "Focal_Organism_Class": "Fish",
        "Exposure_Route": "NR",
        "Polymer_Type": "NR",
        "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR",
        "Particle_Shape": "NR",
        "Concentration_Value": "NR",
        "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR",
        "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR",
        "Co_Exposure_Details": "NR",
    }


def _scope_only_chunk(groups, indices):
    return {"groups": [{
        "group_index": index,
        "status": "PASS",
        "field_checks": [
            {"field": field, "verdict": "SUPPORTED", "reason": "Direct article support."}
            for field in ("Exposure_Model", "Focal_Organism", "Focal_Organism_Class")
        ],
        "issues": [],
    } for index in indices]}


class _ChunkedAuditClient:
    def __init__(self, *, corrupt_chunk=None, design=None):
        self.calls = []
        self.corrupt_chunk = corrupt_chunk
        self.design = design or {"design_status": "PASS", "design_issues": []}

    def generate_json(self, prompt, schema, **kwargs):
        self.calls.append((prompt, schema, kwargs))
        if "groups" in schema.get("properties", {}):
            chunk_number = sum(1 for _, item_schema, _ in self.calls[:-1] if "groups" in item_schema.get("properties", {}))
            import re
            matches = re.findall(r'"__semantic_group_index": (\d+)', prompt)
            indices = [int(value) for value in matches]
            result = _scope_only_chunk([], indices)
            if self.corrupt_chunk == chunk_number:
                result["groups"][-1]["group_index"] = result["groups"][0]["group_index"]
            return result
        return self.design


def test_run_semantic_audit_chunks_groups_and_runs_one_global_design_audit():
    from core.semantic_auditor import run_semantic_audit

    groups = [_minimal_scope_group() for _ in range(8)]
    client = _ChunkedAuditClient()
    audit, passed, issues = run_semantic_audit(
        client, "Article text", "Title", "10.1000/test", "S0001", groups, chunk_size=3
    )

    group_calls = [call for call in client.calls if "groups" in call[1].get("properties", {})]
    design_calls = [call for call in client.calls if "design_status" in call[1].get("properties", {})]
    assert len(group_calls) == 3  # 3 + 3 + 2 groups
    assert len(design_calls) == 1
    assert [item["group_index"] for item in audit["groups"]] == list(range(1, 9))
    assert audit["group_chunk_count"] == 3
    assert audit["audit_version"] >= 2
    assert audit["design_status"] == "PASS"
    assert passed is True
    assert issues == []


def test_run_semantic_audit_fails_closed_on_duplicate_or_wrong_global_chunk_index():
    import pytest
    from core.semantic_auditor import run_semantic_audit

    client = _ChunkedAuditClient(corrupt_chunk=1)
    with pytest.raises(ValueError, match="index mismatch|duplicate"):
        run_semantic_audit(
            client, "Article text", "Title", "10.1000/test", "S0001",
            [_minimal_scope_group() for _ in range(5)], chunk_size=2,
        )


def test_run_semantic_audit_rejects_malformed_global_design_audit():
    import pytest
    from core.semantic_auditor import run_semantic_audit

    client = _ChunkedAuditClient(design={"design_status": "PASS", "design_issues": ["unexpected issue"]})
    with pytest.raises(ValueError, match="PASS with non-empty"):
        run_semantic_audit(
            client, "Article text", "Title", "10.1000/test", "S0001",
            [_minimal_scope_group()], chunk_size=3,
        )


def test_chunk_validation_allows_missing_treatment_check_for_review_policy():
    from core.semantic_auditor import _validate_group_chunk

    group = _group()
    checks = [
        {"field": field, "verdict": "SUPPORTED", "reason": "Supported."}
        for field in ("Exposure_Model", "Focal_Organism", "Focal_Organism_Class")
    ]
    result = _validate_group_chunk({"groups": [{
        "group_index": 1, "status": "PASS", "field_checks": checks, "issues": [],
    }]}, [group], [1], "Danio rerio", "zebrafish", ARTICLE_TEXT)
    assert result[0]["group_index"] == 1
    passed, flags, hard = evaluate_semantic_audit_with_review_policy(
        {"overall_status": "PASS", "design_status": "PASS", "design_issues": [], "groups": result},
        [group], "Danio rerio", "zebrafish", article_text=ARTICLE_TEXT,
    )
    assert passed is True
    assert hard == []
    assert any(flag["field"] == "Exposure_Route" for flag in flags)


def test_global_design_review_is_aggregated_as_review_flag_not_group_loss():
    from core.semantic_auditor import run_semantic_audit

    client = _ChunkedAuditClient(design={
        "design_status": "REVIEW_REQUIRED",
        "design_issues": ["Potentially omitted dose arm; verify the complete treatment design."],
    })
    groups = [_minimal_scope_group() for _ in range(4)]
    audit, strict_passed, _strict_issues = run_semantic_audit(
        client, "Article text", "Title", "10.1000/test", "S0001", groups, chunk_size=2,
    )
    policy_passed, flags, hard_issues = evaluate_semantic_audit_with_review_policy(audit, groups)

    assert strict_passed is False
    assert audit["overall_status"] == "REVIEW_REQUIRED"
    assert policy_passed is True
    assert hard_issues == []
    assert len(flags) == len(groups)
    assert all("omitted dose arm" in flag["reason"] for flag in flags)


def test_global_design_scope_issue_remains_a_hard_gate():
    from core.semantic_auditor import run_semantic_audit

    client = _ChunkedAuditClient(design={
        "design_status": "REVIEW_REQUIRED",
        "design_issues": ["Group 2: Exposure_Model is unclear; in vitro or in vivo."],
    })
    groups = [_minimal_scope_group() for _ in range(2)]
    audit, _strict_passed, _strict_issues = run_semantic_audit(
        client, "Article text", "Title", "10.1000/test", "S0001", groups, chunk_size=2,
    )
    policy_passed, _flags, hard_issues = evaluate_semantic_audit_with_review_policy(audit, groups)

    assert policy_passed is False
    assert any("Design scope/taxonomy issue" in issue for issue in hard_issues)
