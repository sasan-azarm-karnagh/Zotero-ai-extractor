from core.semantic_auditor import evaluate_semantic_audit_with_review_policy


def test_unexplained_aggregate_review_is_soft_review_not_hard_blocker():
    group = {"Species": "Danio rerio", "Exposure_Model": "In vivo",
        "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish"}
    audit = {"overall_status": "REVIEW_REQUIRED", "design_status": "PASS",
        "design_issues": [], "groups": [{"group_index": 1, "status": "PASS",
        "field_checks": [{"field": field, "verdict": "SUPPORTED", "reason": "Supported"}
            for field in ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"]], "issues": []}]}
    passed, flags, hard_issues = evaluate_semantic_audit_with_review_policy(
        audit, [group], target_species="Danio rerio")
    assert passed is True
    assert hard_issues == []
    assert flags == []
