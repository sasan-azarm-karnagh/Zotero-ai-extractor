import json
from pathlib import Path

from revalidate_existing_draft import revalidate_draft


def _scope_checks():
    return [
        {"field": "Exposure_Model", "verdict": "SUPPORTED", "reason": "supported"},
        {"field": "Focal_Organism", "verdict": "SUPPORTED", "reason": "supported"},
        {"field": "Focal_Organism_Class", "verdict": "SUPPORTED", "reason": "supported"},
    ]


def test_revalidation_uses_all_extracted_groups_and_maps_retained_rows(tmp_path: Path):
    source = tmp_path / "draft.json"
    destination = tmp_path / "draft_revalidated.json"
    in_vivo = {
        "Exposure_Model": "In vivo", "Focal_Organism": "Danio rerio",
        "Focal_Organism_Class": "Fish", "Exposure_Route": "dietary",
        "Particle_Shape": "NR",
    }
    ex_vivo = {
        "Exposure_Model": "Ex vivo", "Focal_Organism": "Danio rerio",
        "Focal_Organism_Class": "Fish", "Exposure_Route": "ex vivo",
    }
    draft = {
        "metadata": {"study_id": "S0028", "catalog_metadata_fields": {"Species": "Danio rerio"}},
        "model_response": {
            "exposure_groups": [in_vivo],
            "all_extracted_groups": [in_vivo, ex_vivo],
        },
        "exposure_scope_filter": {
            "in_vivo_filter": {"included_group_indices": [1]}
        },
        "semantic_audit": {
            "overall_status": "REVIEW_REQUIRED", "design_status": "PASS",
            "design_issues": [],
            "groups": [
                {"group_index": 1, "status": "PASS", "field_checks": _scope_checks() +
                    [{"field": "Exposure_Route", "verdict": "SUPPORTED", "reason": "supported",
                      "evidence_quote": "through diet", "evidence_page": 1}],
                 "issues": []},
                {"group_index": 2, "status": "PASS", "field_checks": _scope_checks(), "issues": []},
            ],
        },
        "human_review_flags": [{"group_index": 1, "field": "Particle_Shape", "reason": "NR"}],
        "quote_location_validation": {"overall_status": "REVIEW_REQUIRED"},
        "auto_import_eligible": False,
    }
    source.write_text(json.dumps(draft), encoding="utf-8")
    result = revalidate_draft(source, destination)

    assert result["semantic_gate_passed_with_review_policy"] is True
    assert result["semantic_audit_issues"] == []
    assert result["revalidation"]["semantic_audit_input_group_count"] == 2
    assert result["revalidation"]["retained_group_count"] == 1
    assert result["auto_import_eligible"] is False
    assert result["quote_location_validation"]["overall_status"] == "REVIEW_REQUIRED"
    assert result["revalidation"]["gemini_called"] is False
    # The saved audit is reused; missing article text must not create a false route flag.
    assert not any(f.get("field") == "Exposure_Route" for f in result["human_review_flags"])
    # The unexplained aggregate REVIEW_REQUIRED is preserved at article level,
    # never as a fabricated Treatment_Condition field flag.
    assert result["semantic_audit_review_notice"]
    assert not any(f.get("source") == "semantic_audit_aggregate" for f in result["human_review_flags"])


def test_revalidation_falls_back_when_all_extracted_groups_absent(tmp_path: Path):
    source = tmp_path / "draft.json"
    destination = tmp_path / "draft_revalidated.json"
    group = {
        "Exposure_Model": "In vivo", "Focal_Organism": "Danio rerio",
        "Focal_Organism_Class": "Fish", "Particle_Shape": "NR",
    }
    draft = {
        "metadata": {"study_id": "S0001", "catalog_metadata_fields": {"Species": "Danio rerio"}},
        "model_response": {"exposure_groups": [group]},
        "semantic_audit": {
            "overall_status": "PASS", "design_status": "PASS", "design_issues": [],
            "groups": [{"group_index": 1, "status": "PASS", "field_checks": _scope_checks(), "issues": []}],
        },
    }
    source.write_text(json.dumps(draft), encoding="utf-8")
    result = revalidate_draft(source, destination)
    assert result["semantic_gate_passed_with_review_policy"] is True
    assert result["revalidation"]["semantic_audit_input_group_count"] == 1
