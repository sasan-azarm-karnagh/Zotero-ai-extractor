from core.exposure_extractor import run_extraction


class FakeGeminiClient:
    def __init__(self, payload):
        self.payload = payload

    def generate_json(self, *args, **kwargs):
        return self.payload


def test_evidence_is_preserved_and_validated():
    article_text = (
        "================== PAGE 1 ==================\n"
        "Fish were exposed to polystyrene at 10 mg/L for 7 days."
    )
    evidence = [
        {"field": "Exposure_Model", "quote": "Fish were exposed", "page": 1},
        {"field": "Focal_Organism", "quote": "Fish were exposed", "page": 1},
        {"field": "Polymer_Type", "quote": "polystyrene", "page": 1},
        {"field": "Concentration_Value", "quote": "10 mg/L", "page": 1},
        {"field": "Concentration_Unit", "quote": "10 mg/L", "page": 1},
        {"field": "Exposure_Duration_Value", "quote": "7 days", "page": 1},
        {"field": "Exposure_Duration_Unit", "quote": "7 days", "page": 1},
    ]
    fields = {
        "Exposure_Route": "NR",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Focal_Organism_Class": "Fish",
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
    }
    payload = {
        "article_title": "Test article",
        "exposure_groups": [{**fields, "evidence": evidence}],
        "review_notes": [],
    }

    result, validation = run_extraction(
        FakeGeminiClient(payload), "test prompt", article_text, "S0001", target_species="Fish"
    )

    assert result["exposure_groups"][0]["evidence"] == evidence
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"
    assert validation["semantic_support_verified"] is False
    assert validation["quote_location_pass_count"] == 1


def test_unreferenced_optional_notes_are_omitted_and_preserved_for_review():
    article_text = (
        "================== PAGE 1 ==================\n"
        "Fish were exposed to polystyrene at 10 mg/L for 7 days."
    )
    evidence = [
        {"field": "Exposure_Model", "quote": "Fish were exposed", "page": 1},
        {"field": "Focal_Organism", "quote": "Fish were exposed", "page": 1},
        {"field": "Polymer_Type", "quote": "polystyrene", "page": 1},
        {"field": "Concentration_Value", "quote": "10 mg/L", "page": 1},
        {"field": "Concentration_Unit", "quote": "10 mg/L", "page": 1},
        {"field": "Exposure_Duration_Value", "quote": "7 days", "page": 1},
        {"field": "Exposure_Duration_Unit", "quote": "7 days", "page": 1},
    ]
    fields = {
        "Exposure_Route": "NR",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Focal_Organism_Class": "Fish",
        "Polymer_Type": "polystyrene", "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "10", "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7", "Exposure_Duration_Unit": "days",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR",
        "Notes": "Routine summary with no source quote.",
    }
    payload = {
        "article_title": "Test article",
        "exposure_groups": [{**fields, "evidence": evidence}],
        "review_notes": [],
    }

    result, validation = run_extraction(
        FakeGeminiClient(payload), "test prompt", article_text, "S0001", target_species="Fish"
    )

    group = result["exposure_groups"][0]
    assert group["Notes"] == ""
    assert any("unreferenced model note was omitted" in note for note in result["review_notes"])
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"
    assert validation["quote_location_pass_count"] == 1
    assert "verified_group_count" not in validation


def test_nonempty_note_with_located_evidence_is_retained():
    article_text = (
        "================== PAGE 1 ==================\n"
        "Fish were exposed to the coated particles. The coated particle diameter was approximately 1140–1160 nm."
    )
    evidence = [{
        "field": "Exposure_Model", "quote": "Fish were exposed to the coated particles", "page": 1,
    }, {
        "field": "Focal_Organism", "quote": "Fish were exposed to the coated particles", "page": 1,
    }, {
        "field": "Notes",
        "quote": "The coated particle diameter was approximately 1140–1160 nm.",
        "page": 1,
    }]
    fields = {
        "Exposure_Route": "NR",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Focal_Organism_Class": "Fish",
        "Polymer_Type": "NR", "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "NR", "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR", "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR",
        "Notes": "Coated-particle size differs from nominal starting-particle size.",
    }
    payload = {
        "article_title": "Test article",
        "exposure_groups": [{**fields, "evidence": evidence}],
        "review_notes": [],
    }

    result, validation = run_extraction(
        FakeGeminiClient(payload), "test prompt", article_text, "S0001", target_species="Fish"
    )

    assert result["exposure_groups"][0]["Notes"] == fields["Notes"]
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"


def test_extraction_keeps_in_vivo_groups_and_records_but_filters_ex_vivo_groups():
    article_text = (
        "================== PAGE 1 ==================\n"
        "Whole fish were exposed to PS particles in water for 7 days. "
        "Isolated fish hearts were exposed ex vivo to PS particles for 2 hours."
    )
    in_vivo = {
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Focal_Organism_Class": "Fish",
        "Exposure_Route": "waterborne",
        "Polymer_Type": "PS",
        "Particle_Size_Value": "NR", "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "NR", "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR", "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR", "Notes": "",
        "evidence": [
            {"field": "Exposure_Model", "quote": "Whole fish were exposed to PS particles in water", "page": 1},
            {"field": "Focal_Organism", "quote": "Whole fish were exposed to PS particles in water", "page": 1},
            {"field": "Polymer_Type", "quote": "PS particles", "page": 1},
            {"field": "Exposure_Route", "quote": "exposed to PS particles in water", "page": 1},
        ],
    }
    ex_vivo = {
        **in_vivo,
        "Exposure_Model": "Ex vivo",
        "Exposure_Route": "ex vivo",
        "evidence": [{
            "field": "Exposure_Model", "quote": "Isolated fish hearts were exposed ex vivo to PS particles", "page": 1,
        }, {
            "field": "Focal_Organism", "quote": "Isolated fish hearts were exposed ex vivo to PS particles", "page": 1,
        }],
    }
    payload = {"article_title": "Mixed scope test", "exposure_groups": [in_vivo, ex_vivo], "review_notes": []}

    result, validation = run_extraction(
        FakeGeminiClient(payload), "test prompt", article_text, "S0001", target_species="Fish"
    )

    assert len(result["all_extracted_groups"]) == 2
    assert len(result["exposure_groups"]) == 1
    assert result["exposure_groups"][0]["Exposure_Model"] == "In vivo"
    assert result["exposure_scope_filter"]["excluded_out_of_scope_group_count"] == 1
    assert result["exposure_scope_filter"]["overall_status"] == "PASS"
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"


def test_multi_species_catalog_values_are_split_and_prompt_is_species_specific():
    from core.exposure_extractor import _prompt_for_species, _split_catalog_values

    assert _split_catalog_values("Danio rerio ; Oryzias latipes") == [
        "Danio rerio", "Oryzias latipes"
    ]
    assert _split_catalog_values("zebrafish ; Japanese medaka") == [
        "zebrafish", "Japanese medaka"
    ]
    prompt = (
        "Target scientific species from the Studies worksheet (source of truth): Danio rerio ; Oryzias latipes\n"
        "Target common-name aliases from the Studies worksheet (source of truth): zebrafish ; Japanese medaka"
    )
    staged = _prompt_for_species(prompt, "Oryzias latipes", "Japanese medaka")
    assert "Target scientific species from the Studies worksheet (source of truth): Oryzias latipes" in staged
    assert "aliases from the Studies worksheet (source of truth): Japanese medaka" in staged
    assert "Danio rerio ; Oryzias latipes" not in staged
