from core.evidence_repair import repair_exposure_group_evidence
from core.extraction_validator import validate_groups


def _minimal_group():
    return {
        "Study_ID": "S0001",
        "Treatment_ID": "",
        "Species": "NR",
        "Life_Stage": "NR",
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
        "Notes": "",
        "evidence": [],
    }


def test_unlocated_polymer_quote_reuses_located_particle_quote_from_same_group():
    text = (
        "================== PAGE 3 ==================\n"
        "PS-MPs (3–12 µm in size) were administered to fish."
    )
    group = _minimal_group()
    group["Polymer_Type"] = "PS"
    group["Particle_Size_Value"] = "3–12"
    group["Particle_Size_Unit"] = "µm"
    group["evidence"] = [
        {"field": "Polymer_Type", "quote": "wrongly reconstructed PS quote", "page": 3},
        {"field": "Particle_Size_Value", "quote": "PS-MPs (3–12 µm in size)", "page": 3},
    ]

    audit = repair_exposure_group_evidence([group], text)

    polymer_evidence = [e for e in group["evidence"] if e["field"] == "Polymer_Type"]
    assert polymer_evidence == [{
        "field": "Polymer_Type",
        "quote": "PS-MPs (3–12 µm in size)",
        "page": 3,
    }]
    assert any(x["action"] == "reused_located_group_quote_that_names_polymer" for x in audit)
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_wrong_coexposure_page_moves_only_to_unique_treatment_design_context():
    text = (
        "================== PAGE 1 ==================\n"
        "Abstract with a brief description of the study.\n"
        "================== PAGE 3 ==================\n"
        "The exposure concentrations of MET were set at 3 and 300 μg/L. "
        "Six experimental groups were set up as follows: 3 μg/L MET +PE group. "
        "Each group included three replicates.\n"
        "================== PAGE 5 ==================\n"
        "The 3 μg/L MET +PE group showed a biological response.\n"
        "================== PAGE 6 ==================\n"
        "The 3 μg/L MET +PE group was compared with other groups."
    )
    group = _minimal_group()
    group["Co_Exposure"] = "YES"
    group["evidence"] = [{
        "field": "Co_Exposure",
        "quote": "3 μg/L MET +PE group",
        "page": 1,
    }]

    audit = repair_exposure_group_evidence([group], text)

    assert group["evidence"][0]["page"] == 3
    assert any(
        x["action"] == "corrected_page_to_unique_treatment_design_context"
        and x["old_page"] == 1 and x["new_page"] == 3
        for x in audit
    )
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_ambiguous_wrong_coexposure_page_is_not_silently_changed():
    text = (
        "================== PAGE 1 ==================\n"
        "Abstract.\n"
        "================== PAGE 3 ==================\n"
        "3 μg/L MET +PE group showed response.\n"
        "================== PAGE 5 ==================\n"
        "3 μg/L MET +PE group was also discussed."
    )
    group = _minimal_group()
    group["Co_Exposure"] = "YES"
    group["evidence"] = [{
        "field": "Co_Exposure",
        "quote": "3 μg/L MET +PE group",
        "page": 1,
    }]

    audit = repair_exposure_group_evidence([group], text)

    assert group["evidence"][0]["page"] == 1
    assert not any(
        x["action"] == "corrected_page_to_unique_treatment_design_context"
        for x in audit
    )
    assert validate_groups([group], text)["overall_status"] == "REVIEW_REQUIRED"


def test_long_notes_quote_is_shortened_to_exact_same_page_variant_polymer_excerpt():
    text = (
        "================== PAGE 2 ==================\n"
        "These specimens were subjected to the relentless irradiation of a "
        "60 W xenon lamp for 45 days to produce aged PS-MPs."
    )
    group = _minimal_group()
    group["Polymer_Type"] = "PS"
    group["Notes"] = "UV-aged particles"
    group["evidence"] = [
        {
            "field": "Polymer_Type",
            "quote": "aged PS-MPs",
            "page": 2,
        },
        {
        "field": "Notes",
        "quote": (
            "These specimens were subjected to the relentless irradiation of a "
            "60 W xenon lamp for a continuous period for 45 days at a constant "
            "temperature of 25 degrees to produce aged PS-MPs"
        ),
        "page": 2,
        },
    ]

    audit = repair_exposure_group_evidence([group], text)

    note_evidence = [e for e in group["evidence"] if e["field"] == "Notes"]
    assert len(note_evidence) == 1
    assert note_evidence[0]["quote"] == "to produce aged PS-MPs"
    assert any(x["action"] == "shortened_to_verbatim_variant_polymer_excerpt" for x in audit)
    assert validate_groups([group], text)["overall_status"] == "QUOTE_LOCATION_PASS"
