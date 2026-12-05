from core.batch_utils import make_treatment_ids, validate_group_structure
from core.evidence_repair import repair_exposure_group_evidence
from core.extraction_validator import validate_groups
from core.exposure_extractor import run_extraction


def _group():
    return {
        "Study_ID": "S0001", "Treatment_ID": "S0001_T1",
        "Species": "NR", "Life_Stage": "NR",
        "Exposure_Route": "waterborne", "Polymer_Type": "PS",
        "Particle_Size_Value": "10", "Particle_Size_Unit": "µm",
        "Particle_Shape": "spherical", "Concentration_Value": "200",
        "Concentration_Unit": "µg/L", "Exposure_Duration_Value": "21",
        "Exposure_Duration_Unit": "days", "Co_Exposure": "YES",
        "Co_Exposure_Details": "cadmium 10 µg/L", "Notes": "Pristine particles",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Focal_Organism_Class": "Fish",
        "evidence": [
            {"field": "Exposure_Model", "quote": "Whole fish were exposed", "page": 1},
            {"field": "Focal_Organism", "quote": "Whole fish were exposed", "page": 1},
        ],
    }


def _minimal_group():
    group = _group()
    for field in (
        "Exposure_Route", "Polymer_Type", "Particle_Size_Value", "Particle_Size_Unit",
        "Particle_Shape", "Concentration_Value", "Concentration_Unit",
        "Exposure_Duration_Value", "Exposure_Duration_Unit", "Co_Exposure",
        "Co_Exposure_Details",
    ):
        group[field] = "NR"
    group["Notes"] = ""
    return group


def test_edge_ellipsis_is_trimmed_only_when_exact_remainder_is_on_cited_page():
    text = (
        "================== PAGE 1 ==================\nWhole fish were exposed in tanks.\n"
        "================== PAGE 2 ==================\n"
        "PS+Cd group (200 µg/L PS and 10 µg/L Cd) was exposed."
    )
    group = _minimal_group()
    group["Co_Exposure_Details"] = "Co-agent"
    group["evidence"] = [{
        "field": "Co_Exposure_Details",
        "quote": "...PS+Cd group (200 µg/L PS and 10 µg/L Cd)...",
        "page": 2,
    }, {
        "field": "Exposure_Model", "quote": "Whole fish were exposed in tanks", "page": 1,
    }, {
        "field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1,
    }]
    log = repair_exposure_group_evidence([group], text)
    assert group["evidence"][0]["quote"] == "PS+Cd group (200 µg/L PS and 10 µg/L Cd)"
    assert any(x["action"] == "trimmed_edge_ellipsis_after_exact_page_match" for x in log)
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_internal_ellipsis_is_never_reconstructed():
    text = "================== PAGE 1 ==================\nWhole fish were exposed in tanks. Fish received PS and cadmium." 
    group = _minimal_group()
    group["Co_Exposure_Details"] = "Co-agent"
    group["evidence"] = [
        {"field": "Co_Exposure_Details", "quote": "Fish ... cadmium", "page": 1},
        {"field": "Exposure_Model", "quote": "Whole fish were exposed in tanks", "page": 1},
        {"field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1},
    ]
    repair_exposure_group_evidence([group], text)
    assert group["evidence"][0]["quote"] == "Fish ... cadmium"
    assert validate_groups([group], text)["overall_status"] == "REVIEW_REQUIRED"


def test_amorphous_is_moved_out_of_geometric_shape_and_into_notes_with_source_quote():
    text = (
        "================== PAGE 1 ==================\n"
        "Whole fish were exposed.\n"
        "================== PAGE 5 ==================\n"
        "PS particles were completely amorphous, as was found by XRD and DSC studies."
    )
    group = _minimal_group()
    group["Particle_Shape"] = "amorphous"
    group["evidence"] = [{
        "field": "Particle_Shape",
        "quote": "PS particles were completely amorphous, as was found by XRD and DSC studies",
        "page": 5,
    }, {
        "field": "Exposure_Model", "quote": "Whole fish were exposed", "page": 1,
    }, {
        "field": "Focal_Organism", "quote": "Whole fish were exposed", "page": 1,
    }]
    log = repair_exposure_group_evidence([group], text)
    assert group["Particle_Shape"] == "NR"
    assert "amorphous" in group["Notes"]
    assert any(e["field"] == "Notes" and e["page"] == 5 for e in group["evidence"])
    assert any(x["action"] == "moved_material_structure_to_notes" for x in log)
    assert validate_group_structure("S0001", [group]) == []
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_particle_size_value_evidence_is_reassigned_only_to_quote_with_value_and_unit():
    text = (
        "================== PAGE 1 ==================\nWhole fish were exposed in tanks.\n"
        "================== PAGE 3 ==================\n"
        "Nominal concentrations were 1, 25 and 50 mg/g.\n"
        "================== PAGE 5 ==================\n"
        "Particles ranged from 3 to 12 µm and were characterized by XRD."
    )
    group = _minimal_group()
    group["Particle_Size_Value"] = "3-12"
    group["Particle_Size_Unit"] = "µm"
    group["Particle_Shape"] = "NR"
    group["Concentration_Value"] = "25"
    group["evidence"] = [
        {"field": "Particle_Size_Value", "quote": "Nominal concentrations were 1, 25 and 50 mg/g.", "page": 3},
        {"field": "Exposure_Model", "quote": "Whole fish were exposed in tanks", "page": 1},
        {"field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1},
        {"field": "Particle_Shape", "quote": "Particles ranged from 3 to 12 µm and were characterized by XRD.", "page": 5},
        {"field": "Concentration_Value", "quote": "Nominal concentrations were 1, 25 and 50 mg/g.", "page": 3},
    ]
    log = repair_exposure_group_evidence([group], text)
    size_evidence = [e for e in group["evidence"] if e["field"] == "Particle_Size_Value"]
    unit_evidence = [e for e in group["evidence"] if e["field"] == "Particle_Size_Unit"]
    assert size_evidence[0]["page"] == 5
    assert "3 to 12 µm" in size_evidence[0]["quote"]
    assert unit_evidence[0]["page"] == 5
    assert any(x["action"] == "reassigned_to_exact_value_and_unit_quote" for x in log)


def test_paired_unit_evidence_is_reused_only_when_unit_is_present():
    text = "================== PAGE 1 ==================\nWhole fish were exposed in tanks. Fish received 10 mg/L for 7 days."
    group = _minimal_group()
    group["Concentration_Value"] = "10"
    group["Concentration_Unit"] = "mg/L"
    group["Exposure_Duration_Value"] = "7"
    group["Exposure_Duration_Unit"] = "days"
    group["Particle_Size_Value"] = "NR"
    group["Particle_Size_Unit"] = "NR"
    group["evidence"] = [
        {"field": "Concentration_Value", "quote": "Fish received 10 mg/L", "page": 1},
        {"field": "Exposure_Model", "quote": "Whole fish were exposed in tanks", "page": 1},
        {"field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1},
        {"field": "Exposure_Duration_Value", "quote": "for 7 days", "page": 1},
        {"field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1},
    ]
    repair_exposure_group_evidence([group], text)
    fields = [e["field"] for e in group["evidence"]]
    assert "Concentration_Unit" in fields
    assert "Exposure_Duration_Unit" in fields
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_ec50_spacing_is_repaired_only_if_source_page_confirms():
    text = "================== PAGE 1 ==================\nWhole fish were exposed in tanks.\n================== PAGE 3 ==================\nInvestigation of exposure concentration by EC 50 determination via MTT measurement."
    group = _minimal_group()
    group["Notes"] = "EC50 range-finding"
    group["evidence"] = [{
        "field": "Notes",
        "quote": "Investigation of exposure concentration by EC50 determination via MTT measurement.",
        "page": 3,
    }, {
        "field": "Exposure_Model", "quote": "Whole fish were exposed in tanks", "page": 1,
    }, {
        "field": "Focal_Organism", "quote": "Whole fish were exposed in tanks", "page": 1,
    }]
    log = repair_exposure_group_evidence([group], text)
    assert "EC 50" in group["evidence"][0]["quote"]
    assert any(x["action"] == "matched_source_EC_LC50_spacing" for x in log)
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"



class _FakeGemini:
    def __init__(self, groups):
        self.groups = groups

    def generate_json(self, prompt, response_schema, *, temperature, max_output_tokens):
        return {"exposure_groups": self.groups, "review_notes": []}


def test_run_extraction_integrates_audited_repairs_before_quote_validation():
    text = (
        "================== PAGE 1 ==================\n"
        "Whole fish were exposed.\n"
        "================== PAGE 5 ==================\n"
        "PS particles were completely amorphous, as was found by XRD and DSC studies."
    )
    raw = _minimal_group()
    raw["Particle_Shape"] = "amorphous"
    raw["evidence"] = [{
        "field": "Particle_Shape",
        "quote": "PS particles were completely amorphous, as was found by XRD and DSC studies",
        "page": 5,
    }, {
        "field": "Exposure_Model", "quote": "Whole fish were exposed", "page": 1,
    }, {
        "field": "Focal_Organism", "quote": "Whole fish were exposed", "page": 1,
    }]
    result, validation = run_extraction(_FakeGemini([raw]), "test prompt", text, "S0001", target_species="Fish")
    assert result["exposure_groups"][0]["Particle_Shape"] == "NR"
    assert result["evidence_repair_log"]
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"
