from copy import deepcopy

from core.evidence_repair import repair_ellipsis_evidence
from core.extraction_validator import validate_groups


def _group(duration="21", unit="days"):
    return {
        "Species": "Danio rerio",
        "Life_Stage": "adult",
        "Exposure_Route": "waterborne",
        "Polymer_Type": "polystyrene",
        "Particle_Size_Value": "1.0",
        "Particle_Size_Unit": "um",
        "Particle_Shape": "NR",
        "Concentration_Value": "0.1",
        "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": duration,
        "Exposure_Duration_Unit": unit,
        "Co_Exposure": "NR",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "evidence": [
            {"field": "Species", "quote": "Danio rerio", "page": 1},
            {"field": "Life_Stage", "quote": "adult zebrafish", "page": 1},
            {"field": "Exposure_Route", "quote": "diluted using tap water", "page": 3},
            {"field": "Polymer_Type", "quote": "polystyrene", "page": 1},
            {"field": "Particle_Size_Value", "quote": "1.0 um", "page": 1},
            {"field": "Particle_Size_Unit", "quote": "1.0 um", "page": 1},
            {"field": "Concentration_Value", "quote": "0.1 mg/L", "page": 3},
            {"field": "Concentration_Unit", "quote": "0.1 mg/L", "page": 3},
            {"field": "Exposure_Duration_Value", "quote": "After 14 and 21 days of exposure... after 21-day exposure", "page": 1},
            {"field": "Exposure_Duration_Unit", "quote": "After 14 and 21 days of exposure... after 21-day exposure", "page": 1},
        ],
    }


ARTICLE_TEXT = """================== PAGE 1 ==================
Adult zebrafish (Danio rerio) were used. Polystyrene particles had a nominal mean diameter of 1.0 um.

================== PAGE 3 ==================
2.4. Long-term exposure experiment setup
The concentrations of non-fluorescent PS and PS + BSA suspensions were 0.1 mg/L, diluted using tap water.
After 14 and 21 days of exposure, the body weights of the zebrafish were measured.
"""


def test_repairs_unique_duration_ellipsis_from_methods_page():
    original = {"exposure_groups": [_group()]}
    repaired, audit = repair_ellipsis_evidence(original, ARTICLE_TEXT)

    assert len(audit) == 2
    assert all(item["action"] == "repaired_unique_methods_excerpt" for item in audit)
    for evidence in repaired["exposure_groups"][0]["evidence"]:
        if evidence["field"].startswith("Exposure_Duration_"):
            assert evidence["page"] == 3
            assert evidence["quote"] == (
                "After 14 and 21 days of exposure"
            )
    original_duration_evidence = [
        item for item in original["exposure_groups"][0]["evidence"]
        if item["field"] == "Exposure_Duration_Value"
    ][0]
    assert original_duration_evidence["page"] == 1
    assert "..." in original_duration_evidence["quote"]


def test_repaired_duration_quotes_pass_location_validation():
    repaired, _ = repair_ellipsis_evidence({"exposure_groups": [_group()]}, ARTICLE_TEXT)
    report = validate_groups(repaired["exposure_groups"], ARTICLE_TEXT)
    assert report["overall_status"] == "QUOTE_LOCATION_PASS"
    assert report["groups_with_all_quotes_located"] == 1
    assert report["semantic_support_verified"] is False


def test_ambiguous_methods_candidates_are_not_auto_repaired():
    ambiguous_text = ARTICLE_TEXT + (
        "\nAfter 21 days of exposure, another fish cohort was sampled.\n"
    )
    result, audit = repair_ellipsis_evidence({"exposure_groups": [_group()]}, ambiguous_text)
    assert len(audit) == 2
    assert all(item["action"] == "left_for_human_review" for item in audit)
    for evidence in result["exposure_groups"][0]["evidence"]:
        if evidence["field"].startswith("Exposure_Duration_"):
            assert evidence["page"] == 1
            assert "..." in evidence["quote"]


def test_non_ellipsis_evidence_is_never_changed():
    group = _group()
    for evidence in group["evidence"]:
        if evidence["field"].startswith("Exposure_Duration_"):
            evidence["quote"] = "After 14 and 21 days of exposure"
            evidence["page"] = 3
    original = deepcopy(group)
    result, audit = repair_ellipsis_evidence({"exposure_groups": [group]}, ARTICLE_TEXT)
    assert audit == []
    assert result["exposure_groups"][0] == original
