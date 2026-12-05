from core.extraction_validator import validate_groups
from core.review_policy import (
    apply_review_flags_to_notes,
    annotate_groups_for_review,
    collect_quote_review_flags,
    normalize_blanks_and_collect_flags,
    split_structural_issues,
   
)
from core.semantic_auditor import (
    evaluate_semantic_audit_with_review_policy,
    evaluate_semantic_audit_with_review_policy as evaluate_review_policy,
)


def _group(**changes):
    group = {
        "Treatment_ID": "S1_T1", "Study_ID": "S1",
        "Species": "Danio rerio", "Life_Stage": "Adult",
        "Exposure_Route": "Waterborne", "Polymer_Type": "PS",
        "Particle_Size_Value": "2", "Particle_Size_Unit": "µm",
        "Particle_Shape": "Spherical", "Concentration_Value": "10",
        "Concentration_Unit": "mg/L", "Exposure_Duration_Value": "7",
        "Exposure_Duration_Unit": "days", "Co_Exposure": "NO",
        "Co_Exposure_Details": "NR", "Notes": "",
        "Exposure_Model": "In vivo", "Focal_Organism": "Danio rerio",
        "Focal_Organism_Class": "Fish", "evidence": [],
    }
    group.update(changes)
    return group


def test_quote_location_field_failure_becomes_soft_flag_for_treatment_field():
    text = "================ PAGE 1 ==================\nAdult zebrafish were exposed to polystyrene."
    group = _group(evidence=[
        {"field": "Exposure_Model", "quote": "Adult zebrafish were exposed", "page": 1},
        {"field": "Focal_Organism", "quote": "Adult zebrafish", "page": 1},
        {"field": "Exposure_Route", "quote": "immersed in test water", "page": 1},
    ])
    validation = validate_groups([group], text)
    flags, hard = collect_quote_review_flags(validation, [group])
    assert hard == []
    assert any(flag["field"] == "Exposure_Route" for flag in flags)


def test_quote_failure_for_scope_field_becomes_human_review_flag():
    text = "================ PAGE 1 ==================\nFish were exposed to PS."
    group = _group(evidence=[{"field": "Exposure_Model", "quote": "Fish were fed PS", "page": 1}])
    validation = validate_groups([group], text)
    flags, hard = collect_quote_review_flags(validation, [group])
    assert hard == []
    assert any(flag["field"] == "Exposure_Model" for flag in flags)


def test_structural_duplicate_and_coexposure_conflict_are_soft_warnings():
    issues = [
        "Group 2: duplicate exposure-condition signature within the same study.",
        "Group 1: Co_Exposure=YES but Co_Exposure_Details is missing/NR.",
    ]
    hard, soft = split_structural_issues(issues)
    assert hard == []
    assert len(soft) == 2


def test_structural_scope_and_identifier_issues_remain_hard():
    issues = [
        "Group 1: only Fish focal organisms may proceed to Exposure_Groups validation.",
        "Group 2: Treatment_ID must match S0001_T<number> ('').",
    ]
    hard, soft = split_structural_issues(issues)
    assert len(hard) == 2
    assert soft == []


def test_ambiguous_treatment_field_becomes_review_flag_not_hard_block():
    group = _group()
    audit = {
        "overall_status": "REVIEW_REQUIRED", "design_status": "PASS", "design_issues": [],
        "groups": [{
            "group_index": 1, "status": "REVIEW_REQUIRED", "issues": [],
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "Fish exposed alive."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
                {"field": "Exposure_Route", "verdict": "AMBIGUOUS", "reason": "Could be waterborne or dietary; Methods suggests waterborne."},
            ],
        }],
    }
    passed, flags, hard = evaluate_semantic_audit_with_review_policy(audit, [group], "Danio rerio")
    assert passed is True
    assert hard == []
    route_flags = [flag for flag in flags if flag["field"] == "Exposure_Route"]
    assert len(route_flags) == 1
    assert route_flags[0]["candidate_value"] == "Waterborne"


def test_uncertain_scope_or_design_remains_hard_block():
    group = _group()
    audit = {
        "overall_status": "REVIEW_REQUIRED", "design_status": "PASS", "design_issues": [],
        "groups": [{
            "group_index": 1, "status": "REVIEW_REQUIRED", "issues": [],
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "AMBIGUOUS", "reason": "Unclear."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
        }],
    }
    passed, flags, hard = evaluate_semantic_audit_with_review_policy(audit, [group], "Danio rerio")
    assert passed is False
    assert any("Exposure_Model" in issue for issue in hard)
    assert all(flag["field"] != "Exposure_Model" for flag in flags)


def test_blank_field_becomes_nr_and_is_flagged_then_written_to_notes():
    group = _group(Particle_Size_Value="", Notes="Existing source note")
    flags = normalize_blanks_and_collect_flags([group])
    assert group["Particle_Size_Value"] == ""
    assert len(flags) == 1
    apply_review_flags_to_notes([group], flags)
    assert "Existing source note" in group["Notes"]
    assert "HUMAN REVIEW REQUIRED" in group["Notes"]
    assert "Particle_Size_Value" in group["Notes"]


def test_particle_amorphous_raw_value_is_preserved_and_flagged():
    group = _group(Particle_Shape="amorphous")
    flags = normalize_blanks_and_collect_flags([group])
    assert group["Particle_Shape"] == "amorphous"
    assert any(flag["field"] == "Particle_Shape" for flag in flags)
    apply_review_flags_to_notes([group], flags)
    assert "HUMAN REVIEW REQUIRED" in group["Notes"]
    assert "bulk material structure" in group["Notes"]
    assert "amorphous" in group["Notes"]


def test_concentration_quote_mismatch_keeps_candidate_and_marks_notes():
    text = "================ PAGE 1 ==================\nFish were exposed to 1, 25 and 50 mg/L PS."
    group = _group(evidence=[
        {"field": "Concentration_Value", "quote": "1, 25 and 50 mg/L PS", "page": 1},
        {"field": "Exposure_Model", "quote": "Fish were exposed", "page": 1},
        {"field": "Focal_Organism", "quote": "Fish were exposed", "page": 1},
    ])
    validation = validate_groups([group], text)
    flags, hard = collect_quote_review_flags(validation, [group])
    assert hard == []
    assert any(flag["field"] == "Concentration_Value" for flag in flags)
    assert group["Concentration_Value"] == "10"  # probable candidate is retained, not silently rewritten
    apply_review_flags_to_notes([group], flags)
    assert "Concentration_Value" in group["Notes"]
    assert "10" in group["Notes"]
    assert "HUMAN REVIEW REQUIRED" in group["Notes"]


def test_explicit_nr_fields_are_flagged_and_written_to_notes_but_nonapplicable_coexposure_details_are_not():
    group = _group(Exposure_Route="NR", Particle_Shape="NR", Co_Exposure="NO", Co_Exposure_Details="NR")
    flags = normalize_blanks_and_collect_flags([group])
    fields = {flag["field"] for flag in flags}
    assert "Exposure_Route" in fields
    assert "Particle_Shape" in fields
    assert "Co_Exposure_Details" not in fields
    apply_review_flags_to_notes([group], flags)
    assert "Exposure_Route" in group["Notes"]
    assert "Particle_Shape" in group["Notes"]
    assert "HUMAN REVIEW REQUIRED" in group["Notes"]


def test_design_completeness_issue_becomes_notes_flag_not_import_blocker():
    group = _group()
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "REVIEW_REQUIRED",
        "design_issues": ["The article may have omitted an intermediate exposure arm."],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "issues": [],
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "Whole fish exposed."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
        }],
    }
    passed, flags, hard = evaluate_semantic_audit_with_review_policy(audit, [group], "Danio rerio")
    assert passed is True
    assert hard == []
    assert any(flag["source"] == "design_audit" for flag in flags)
    apply_review_flags_to_notes([group], flags)
    assert "Experimental-design review" in group["Notes"]


def test_design_issue_about_fish_scope_remains_hard_block():
    group = _group()
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "REVIEW_REQUIRED",
        "design_issues": ["Focal organism identity is unclear; fish identity cannot be confirmed."],
        "groups": [{
            "group_index": 1,
            "status": "PASS",
            "issues": [],
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "Whole fish exposed."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
        }],
    }
    passed, flags, hard = evaluate_semantic_audit_with_review_policy(audit, [group], "Danio rerio")
    assert passed is False
    assert any("scope/taxonomy" in item for item in hard)


def test_offline_revalidation_annotation_writes_nr_reasons_and_preserves_existing_notes():
    groups = [
        _group(Exposure_Route="NR", Particle_Shape="NR", Notes="Pristine particles"),
        _group(Treatment_ID="S1_T2", Exposure_Route="NR", Particle_Shape="NR", Notes="UV-aged particles"),
    ]
    validation = {
        "groups": [
            {"issues": [], "field_issues": {}},
            {"issues": [], "field_issues": {}},
        ]
    }

    flags, hard = annotate_groups_for_review(groups, validation)

    assert len(flags) == 4
    assert hard == []
    for group, prior_note in zip(groups, ("Pristine particles", "UV-aged particles")):
        assert prior_note in group["Notes"]
        assert "HUMAN REVIEW REQUIRED" in group["Notes"]
        assert "extracted value indicates" in group["Notes"]
        assert "Exposure_Route" in group["Notes"]
        assert "Particle_Shape" in group["Notes"]
        assert "provisional candidate 'NR'" not in group["Notes"]


def test_offline_revalidation_keeps_nonapplicable_coexposure_details_unflagged():
    groups = [_group(Co_Exposure="NO", Co_Exposure_Details="NR")]
    validation = {"groups": [{"issues": [], "field_issues": {}}]}

    flags, hard = annotate_groups_for_review(groups, validation)

    assert flags == []
    assert hard == []
    assert "HUMAN REVIEW REQUIRED" not in groups[0]["Notes"]


def test_offline_revalidation_prefers_prior_human_flag_for_same_group_field():
    groups = [_group(Exposure_Route="NR", Particle_Shape="NR", Notes="Pristine particles")]
    validation = {"groups": [{"issues": [], "field_issues": {}}]}
    prior = [{
        "group_index": 1,
        "field": "Exposure_Route",
        "candidate_value": "NR",
        "reason": "Pending review of Supplementary Information.",
        "source": "manual_scientific_review",
        "requires_human_review": True,
    }]

    flags, hard = annotate_groups_for_review(groups, validation, prior_flags=prior)

    assert hard == []
    assert len(flags) == 2
    route_flag = next(flag for flag in flags if flag["field"] == "Exposure_Route")
    assert route_flag["source"] == "manual_scientific_review"
    assert "Supplementary Information" in groups[0]["Notes"]
    assert "Particle_Shape" in groups[0]["Notes"]


def test_group_issue_messages_are_attributed_to_their_actual_fields():
    group = _group(
        Exposure_Route="NR",
        Polymer_Type="NR",
        Particle_Size_Value="NR",
        Particle_Size_Unit="NR",
        Particle_Shape="NR",
        Concentration_Value="NR",
        Concentration_Unit="NR",
        Exposure_Duration_Value="NR",
        Exposure_Duration_Unit="NR",
        Co_Exposure="NR",
        Co_Exposure_Details="NR",
        Notes="Contextual note remains in the record.",
    )
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "REVIEW_REQUIRED",
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "In vivo."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
            "issues": [
                "Exposure_Route is NR and requires human verification.",
                "Particle_Shape is NR and requires human verification.",
            ],
        }],
    }

    passed, flags, hard = evaluate_semantic_audit_with_review_policy(
        audit, [group], "Danio rerio"
    )

    assert passed is True
    assert hard == []
    assert {(flag["field"], flag["candidate_value"]) for flag in flags} == {
        ("Exposure_Route", "NR"),
        ("Particle_Shape", "NR"),
    }
    assert all(flag["field"] != "Treatment_Condition" for flag in flags)
    assert all(flag["field"] != "Notes" for flag in flags)


def test_generic_group_issue_remains_a_treatment_condition_review_flag():
    group = _group(
        Exposure_Route="NR",
        Polymer_Type="NR",
        Particle_Size_Value="NR",
        Particle_Size_Unit="NR",
        Particle_Shape="NR",
        Concentration_Value="NR",
        Concentration_Unit="NR",
        Exposure_Duration_Value="NR",
        Exposure_Duration_Unit="NR",
        Co_Exposure="NR",
        Co_Exposure_Details="NR",
    )
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "PASS",
        "design_issues": [],
        "groups": [{
            "group_index": 1,
            "status": "REVIEW_REQUIRED",
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "In vivo."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
            "issues": ["A duplicate exposure-condition signature was detected."],
        }],
    }

    passed, flags, hard = evaluate_semantic_audit_with_review_policy(
        audit, [group], "Danio rerio"
    )

    assert passed is True
    assert hard == []
    assert len(flags) == 1
    assert flags[0]["field"] == "Treatment_Condition"


def test_design_issue_for_exposure_route_is_attributed_to_route_field():
    group = _group(
        Exposure_Route="NR", Polymer_Type="NR", Particle_Size_Value="NR",
        Particle_Size_Unit="NR", Particle_Shape="NR", Concentration_Value="NR",
        Concentration_Unit="NR", Exposure_Duration_Value="NR",
        Exposure_Duration_Unit="NR", Co_Exposure="NR", Co_Exposure_Details="NR",
    )
    audit = {
        "overall_status": "REVIEW_REQUIRED",
        "design_status": "REVIEW_REQUIRED",
        "design_issues": [
            "Exposure route is not explicitly reported in the source text for all groups, requiring human review."
        ],
        "groups": [{
            "group_index": 1,
            "status": "REVIEW_REQUIRED",
            "issues": [],
            "field_checks": [
                {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "In vivo."},
                {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "Danio rerio."},
                {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "Fish."},
            ],
        }],
    }

    passed, flags, hard = evaluate_review_policy(audit, [group], "Danio rerio")

    assert passed is True
    assert hard == []
    route_flags = [flag for flag in flags if flag["field"] == "Exposure_Route"]
    assert len(route_flags) == 1
    assert route_flags[0]["candidate_value"] == "NR"
    assert all(flag["field"] != "Treatment_Condition" for flag in flags)


def test_quote_validation_count_mismatch_is_review_flag_not_hard_block():
    groups = [_group(), _group(Treatment_ID="S1_T2")]
    flags, hard = collect_quote_review_flags({"groups": []}, groups)
    assert hard == []
    assert len([f for f in flags if f["field"] == "Treatment_Evidence"]) >= 2
    assert any("group count mismatch" in f["reason"].lower() for f in flags)


def test_malformed_quote_summary_is_review_flag_not_hard_block():
    flags, hard = collect_quote_review_flags({"groups": [None]}, [_group()])
    assert hard == []
    assert len(flags) == 1
    assert "malformed" in flags[0]["reason"].lower()


def test_multiple_distinct_reasons_for_same_field_are_preserved():
    groups = [_group(Exposure_Route="NR")]
    validation = {"groups": [{"issues": [
        "Quote A does not support route.",
        "Quote B is from a different section.",
    ], "field_issues": {"Exposure_Route": [
        "Quote A does not support route.",
        "Quote B is from a different section.",
    ]}}]}
    flags, hard = annotate_groups_for_review(groups, validation)
    route_flags = [f for f in flags if f["field"] == "Exposure_Route" and f["source"] == "quote_location"]
    assert hard == []
    assert len(route_flags) == 2
    assert "Quote A" in groups[0]["Notes"]
    assert "Quote B" in groups[0]["Notes"]
