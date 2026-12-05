from core.evidence_repair import repair_exposure_group_evidence
from core.extraction_validator import validate_groups


def test_greek_mu_confusable_repaired_only_when_exact_source_page_match():
    text = "ARTICLE\n================ PAGE 2 ================\nThe particle size was 10-90 μm and original PE (PE, 100 μg/L).\n"
    groups = [{
        "Particle_Size_Value":"10-90", "Particle_Size_Unit":"μm", "Polymer_Type":"PE",
        "Concentration_Value":"100", "Concentration_Unit":"μg/L", "Co_Exposure":"NO",
        "Co_Exposure_Details":"NR", "Exposure_Duration_Value":"30", "Exposure_Duration_Unit":"d",
        "Exposure_Route":"waterborne", "Particle_Shape":"spherical", "Notes":"Original PE",
        "Exposure_Model":"In vivo", "Focal_Organism":"Oryzias melastigma",
        "evidence":[
            {"field":"Particle_Size_Value","quote":"10-90 ΅m","page":2},
            {"field":"Particle_Size_Unit","quote":"10-90 ΅m","page":2},
            {"field":"Concentration_Value","quote":"original PE (PE, 100 ΅g/L)","page":2},
            {"field":"Concentration_Unit","quote":"original PE (PE, 100 ΅g/L)","page":2},
            {"field":"Co_Exposure","quote":"original PE (PE, 100 ΅g/L)","page":2},
            {"field":"Exposure_Route","quote":"The particle size was 10-90 μm","page":2},
            {"field":"Polymer_Type","quote":"original PE","page":2},
            {"field":"Exposure_Duration_Value","quote":"The exposure duration was 30 d","page":2},
            {"field":"Exposure_Duration_Unit","quote":"The exposure duration was 30 d","page":2},
            {"field":"Exposure_Model","quote":"Thirty-day-old larval fish were selected for exposure experiments.","page":2},
            {"field":"Focal_Organism","quote":"Thirty-day-old Oryzias melastigma larval fish were selected.","page":2},
        ]
    }]
    log = repair_exposure_group_evidence(groups, text)
    assert len(log) >= 5
    assert all("΅" not in e["quote"] for e in groups[0]["evidence"])
    assert all("μ" in e["quote"] for e in groups[0]["evidence"] if e["field"] in {"Particle_Size_Value","Particle_Size_Unit","Concentration_Value","Concentration_Unit","Co_Exposure"})
