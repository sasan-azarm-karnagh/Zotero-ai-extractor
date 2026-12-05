from core.extraction_validator import validate_groups


def test_valid_quote_on_page():
    text = "================== PAGE 1 ==================\nFish were exposed to 10 mg/L polystyrene for 7 days."
    groups = [{
        "Species": "Fish",
        "Life_Stage": "NR",
        "Exposure_Route": "NR",
        "Polymer_Type": "polystyrene",
        "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR",
        "Particle_Shape": "NR",
        "Concentration_Value": "10",
        "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7",
        "Exposure_Duration_Unit": "days",
        "Co_Exposure": "NR",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "evidence": [
            {"field": "Species", "quote": "Fish were exposed", "page": 1},
            {"field": "Polymer_Type", "quote": "polystyrene", "page": 1},
            {"field": "Concentration_Value", "quote": "10 mg/L", "page": 1},
            {"field": "Concentration_Unit", "quote": "10 mg/L", "page": 1},
            {"field": "Exposure_Duration_Value", "quote": "7 days", "page": 1},
            {"field": "Exposure_Duration_Unit", "quote": "7 days", "page": 1},
        ],
    }]
    report = validate_groups(groups, text)
    assert report["overall_status"] == "QUOTE_LOCATION_PASS"
    assert report["semantic_support_verified"] is False
    assert report["quote_location_pass_count"] == 1
    assert "verified_group_count" not in report


def test_bad_legacy_catalog_quote_is_flagged_when_supplied():
    text = "================== PAGE 1 ==================\nFish were exposed to 10 mg/L."
    groups = [{
        "Species": "Fish",
        "evidence": [{"field": "Species", "quote": "Fish were exposed to 100 mg/L", "page": 1}],
    }]
    report = validate_groups(groups, text)
    assert report["overall_status"] == "REVIEW_REQUIRED"
    assert any("was not found" in item["issue"] for item in report["issues"])


def test_unicode_ligatures_and_micro_symbol_are_normalized():
    text = "================== PAGE 1 ==================\nAdult zebraﬁsh were exposed to polystyrene at 1.0 μm."
    groups = [{
        "Species": "Danio rerio",
        "Life_Stage": "adult",
        "Exposure_Route": "NR",
        "Polymer_Type": "polystyrene",
        "Particle_Size_Value": "1.0",
        "Particle_Size_Unit": "um",
        "Particle_Shape": "NR",
        "Concentration_Value": "NR",
        "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR",
        "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "evidence": [
            {"field": "Species", "quote": "Adult zebrafish", "page": 1},
            {"field": "Life_Stage", "quote": "Adult", "page": 1},
            {"field": "Polymer_Type", "quote": "polystyrene", "page": 1},
            {"field": "Particle_Size_Value", "quote": "1.0 μm", "page": 1},
            {"field": "Particle_Size_Unit", "quote": "1.0 μm", "page": 1},
        ],
    }]
    report = validate_groups(groups, text)
    assert report["overall_status"] == "QUOTE_LOCATION_PASS"


def test_ellipsis_quote_is_not_accepted_as_verbatim():
    text = "================== PAGE 1 ==================\nFish were exposed to 10 mg/L polystyrene for 7 days."
    groups = [{
        "Species": "NR", "Life_Stage": "NR", "Exposure_Route": "NR",
        "Polymer_Type": "polystyrene", "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "10", "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7", "Exposure_Duration_Unit": "days",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR", "Notes": "",
        "evidence": [{"field": "Polymer_Type", "quote": "Fish were exposed ... polystyrene", "page": 1}],
    }]
    report = validate_groups(groups, text)
    assert report["overall_status"] == "REVIEW_REQUIRED"
    assert any("ellipsis" in item["issue"] for item in report["issues"])


def test_spelled_out_concentration_unit_quote_is_located_verbatim():
    text = (
        "================== PAGE 6 ==================\n"
        "Fish received 1% wet weight (ww) of particles in the diet."
    )
    group = {
        "Exposure_Route": "dietary", "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish", "Focal_Organism_Class": "Fish",
        "Polymer_Type": "PE", "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "1", "Concentration_Unit": "% ww",
        "Exposure_Duration_Value": "NR", "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR", "Notes": "",
        "evidence": [
            {"field": "Exposure_Model", "quote": "Fish received 1% wet weight (ww) of particles in the diet", "page": 6},
            {"field": "Focal_Organism", "quote": "Fish received 1% wet weight (ww) of particles in the diet", "page": 6},
            {"field": "Polymer_Type", "quote": "particles", "page": 6},
            {"field": "Concentration_Value", "quote": "1% wet weight (ww)", "page": 6},
            {"field": "Concentration_Unit", "quote": "1% wet weight (ww)", "page": 6},
            {"field": "Exposure_Route", "quote": "Fish received 1% wet weight (ww) of particles in the diet", "page": 6},
        ],
    }
    report = validate_groups([group], text)
    assert report["overall_status"] == "QUOTE_LOCATION_PASS"
    assert report["groups"][0]["field_issues"] == {}
