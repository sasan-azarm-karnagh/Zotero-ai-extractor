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


def test_resume_reuses_scope_passed_species_and_calls_model_only_for_failed_species():
    class CountingGeminiClient:
        def __init__(self):
            self.calls = 0

        def generate_json(self, *args, **kwargs):
            self.calls += 1
            return {"article_title": "Resume test", "exposure_groups": [], "review_notes": []}

    article_text = (
        "================ PAGE 1 ==================\n"
        "Danio rerio fish were exposed in vivo to polystyrene particles."
    )
    cached_group = {
        "Study_ID": "S0096", "Treatment_ID": "", "Exposure_Route": "diet",
        "Exposure_Model": "In vivo", "Focal_Organism": "Danio rerio",
        "Focal_Organism_Class": "Fish", "Polymer_Type": "polystyrene",
        "Particle_Size_Value": "NR", "Particle_Size_Unit": "NR", "Particle_Shape": "NR",
        "Concentration_Value": "NR", "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR", "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR", "Co_Exposure_Details": "NR", "Notes": "",
        "evidence": [
            {"field": "Exposure_Model", "quote": "exposed in vivo", "page": 1},
            {"field": "Focal_Organism", "quote": "Danio rerio fish were exposed in vivo to polystyrene particles.", "page": 1},
        ],
    }
    previous = {
        "multi_species_extraction": True,
        "all_extracted_groups": [cached_group],
        "species_extraction_reports": [
            {"species": "Danio rerio", "scope_status": "PASS", "extracted_group_count": 1, "group_count": 1},
            {"species": "Oryzias melastigma", "scope_status": "REVIEW_REQUIRED", "extracted_group_count": 0, "group_count": 0, "failure": "HTTP 503"},
        ],
    }
    client = CountingGeminiClient()
    result, validation = run_extraction(
        client, "Target scientific species from the Studies worksheet (source of truth): Danio rerio ; Oryzias melastigma\n"
        "Target common-name aliases from the Studies worksheet (source of truth): zebrafish ; marine medaka",
        article_text, "S0096", "Danio rerio ; Oryzias melastigma", "zebrafish ; marine medaka",
        resume_result=previous,
    )

    assert client.calls == 1
    assert len(result["exposure_groups"]) == 1
    assert result["species_extraction_reports"][0]["species"] == "Danio rerio"
    assert result["species_extraction_reports"][0]["resumed_from_checkpoint"] is True
    assert result["species_extraction_reports"][1]["species"] == "Oryzias melastigma"


def test_multi_species_retries_only_the_species_that_failed(monkeypatch):
    import core.exposure_extractor as extractor

    class TemporaryGeminiError(RuntimeError):
        http_status = 503
        headers = {}

    calls = {"Danio rerio": 0, "Oryzias melastigma": 0}
    sleeps = []
    retry_events = []

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        calls[species] += 1
        if species == "Oryzias melastigma" and calls[species] == 1:
            raise TemporaryGeminiError("temporary overload")
        group = {"Focal_Organism": species, "Study_ID": study_id}
        return ({
            "all_extracted_groups": [group],
            "exposure_groups": [group],
            "review_notes": [],
            "evidence_repair_log": [],
            "exposure_scope_filter": {"overall_status": "PASS"},
        }, {
            "overall_status": "PASS", "groups": [],
            "issues": [], "quote_location_pass_count": 1,
        })

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, validation = extractor.run_extraction(
        object(), "prompt", "article", "S0096",
        target_species="Danio rerio; Oryzias melastigma",
        target_common_names="zebrafish; marine medaka",
        retry_callback=lambda *args: retry_events.append(args),
        retry_sleep=sleeps.append,
    )

    assert calls == {"Danio rerio": 1, "Oryzias melastigma": 2}
    assert sleeps == [5]
    assert len(retry_events) == 1
    assert result["multi_species_status"] == "PASS"
    assert len(result["exposure_groups"]) == 2
    assert validation["overall_status"] == "QUOTE_LOCATION_PASS"


def test_focal_organism_is_not_compared_across_species_passes(monkeypatch):
    import core.exposure_extractor as extractor

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        expected = {"Study_ID": study_id, "Focal_Organism": species,
                    "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo", "Treatment_ID": ""}
        leaked = {"Study_ID": study_id,
                  "Focal_Organism": "Pimephales promelas" if species == "Gambusia affinis" else "Gambusia affinis",
                  "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo", "Treatment_ID": ""}
        return ({"all_extracted_groups": [expected, leaked], "exposure_groups": [expected, leaked],
                 "review_notes": [], "evidence_repair_log": [],
                 "exposure_scope_filter": {"overall_status": "PASS", "unresolved_group_count": 0}},
                {"overall_status": "PASS", "groups": [], "issues": [], "quote_location_pass_count": 1})

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, _ = extractor.run_extraction(
        object(), "prompt", "article", "S0037",
        target_species="Pimephales promelas; Gambusia affinis",
        target_common_names="fathead minnow; mosquitofish",
    )
    assert [g["Focal_Organism"] for g in result["all_extracted_groups"]] == [
        "Pimephales promelas", "Gambusia affinis"
    ]
    assert len(result["exposure_groups"]) == 2
    assert result["multi_species_status"] == "PASS"
    assert result["exposure_scope_filter"]["cross_species_leakage_count"] == 0
    assert result["exposure_scope_filter"]["unresolved_group_count"] == 0
    second = result["species_extraction_reports"][1]
    assert len(second["all_extracted_groups"]) == 2
    assert len(second["accepted_extracted_groups"]) == 0
    assert len(second["cross_species_groups"]) == 0


def test_matching_species_groups_are_not_marked_as_cross_species_leakage(monkeypatch):
    import core.exposure_extractor as extractor

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        group = {"Study_ID": study_id, "Focal_Organism": species, "Exposure_Model": "In vivo"}
        return ({"all_extracted_groups": [group], "exposure_groups": [group],
                 "review_notes": [], "evidence_repair_log": [],
                 "exposure_scope_filter": {"overall_status": "PASS", "unresolved_group_count": 0}},
                {"overall_status": "PASS", "groups": [], "issues": [], "quote_location_pass_count": 1})

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, _ = extractor.run_extraction(
        object(), "prompt", "article", "S0001",
        target_species="Danio rerio; Oryzias latipes",
        target_common_names="zebrafish; Japanese medaka",
    )
    assert len(result["all_extracted_groups"]) == 2
    assert result["multi_species_status"] == "PASS"
    assert result["exposure_scope_filter"]["cross_species_leakage_count"] == 0


def test_retained_groups_are_independently_species_gated_and_ambiguous_groups_are_audited(monkeypatch):
    import core.exposure_extractor as extractor

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        matching = {"Study_ID": study_id, "Focal_Organism": species,
                    "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo"}
        if species == "Danio rerio":
            retained = [matching]
        else:
            leaked = {"Study_ID": study_id, "Focal_Organism": "Danio rerio",
                      "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo"}
            ambiguous = {"Study_ID": study_id, "Focal_Organism": "NR",
                         "Focal_Organism_Class": "Unclear", "Exposure_Model": "In vivo"}
            # Deliberately simulate an upstream scope-filter defect: both invalid
            # groups appear in exposure_groups despite not matching this pass.
            retained = [matching, leaked, ambiguous]
        return ({"all_extracted_groups": [matching], "exposure_groups": retained,
                 "review_notes": [], "evidence_repair_log": [],
                 "exposure_scope_filter": {"overall_status": "PASS", "unresolved_group_count": 0}},
                {"overall_status": "PASS", "groups": [], "issues": [], "quote_location_pass_count": 1})

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, validation = extractor.run_extraction(
        object(), "prompt", "article", "S0001",
        target_species="Danio rerio; Oryzias latipes",
        target_common_names="zebrafish; Japanese medaka",
    )

    assert [g["Focal_Organism"] for g in result["exposure_groups"]] == [
        "Danio rerio", "Oryzias latipes"
    ]
    second = result["species_extraction_reports"][1]
    assert len(second["retained_groups"]) == 3
    assert len(second["accepted_retained_groups"]) == 1
    assert len(second["cross_species_groups"]) == 0
    assert second["ambiguous_focal_organism_count"] == 1
    assert second["ambiguous_focal_organism_groups"][0]["group"]["Focal_Organism"] == "NR"
    assert result["multi_species_status"] == "REVIEW_REQUIRED"
    assert result["exposure_scope_filter"]["cross_species_leakage_count"] == 0
    assert result["exposure_scope_filter"]["ambiguous_focal_organism_count"] == 1
    assert validation["overall_status"] == "REVIEW_REQUIRED"


def test_species_scope_issue_count_deduplicates_full_overlap():
    from core.exposure_extractor import _unique_species_scope_issue_count

    report = {
        "scope_report": {"unresolved_groups": [
            {"group_index": 2, "focal_organism": "Pimephales promelas"},
        ]},
        "cross_species_groups": [{
            "group_index": 2,
            "observed_focal_organism": "Pimephales promelas",
            "group": {"Focal_Organism": "Pimephales promelas"},
        }],
    }
    assert _unique_species_scope_issue_count(report) == 1


def test_species_scope_issue_count_counts_partial_overlap_as_union():
    from core.exposure_extractor import _unique_species_scope_issue_count

    report = {
        "scope_report": {"unresolved_groups": [
            {"group_index": 1, "focal_organism": "Pimephales promelas"},
            {"group_index": 3, "focal_organism": "Pimephales promelas"},
        ]},
        "cross_species_groups": [{
            "group_index": 2,
            "observed_focal_organism": "Pimephales promelas",
            "group": {"Focal_Organism": "Pimephales promelas"},
        }, {
            "group_index": 3,
            "observed_focal_organism": "Pimephales promelas",
            "group": {"Focal_Organism": "Pimephales promelas"},
        }],
    }
    assert _unique_species_scope_issue_count(report) == 3


def test_species_scope_issue_count_counts_independent_issues_separately():
    from core.exposure_extractor import _unique_species_scope_issue_count

    report = {
        "scope_report": {"unresolved_groups": [
            {"group_index": 1, "focal_organism": "NR"},
        ]},
        "cross_species_groups": [{
            "group_index": 2,
            "observed_focal_organism": "Pimephales promelas",
            "group": {"Focal_Organism": "Pimephales promelas"},
        }],
    }
    assert _unique_species_scope_issue_count(report) == 2


def test_species_report_distinguishes_raw_and_accepted_extracted_counts(monkeypatch):
    import core.exposure_extractor as extractor

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        matching = {"Study_ID": study_id, "Focal_Organism": species,
                    "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo"}
        leaked = {"Study_ID": study_id, "Focal_Organism": "Pimephales promelas",
                  "Focal_Organism_Class": "Fish", "Exposure_Model": "In vivo"}
        groups = [matching] if species == "Pimephales promelas" else [matching, leaked]
        return ({"all_extracted_groups": groups, "exposure_groups": [matching],
                 "review_notes": [], "evidence_repair_log": [],
                 "exposure_scope_filter": {"overall_status": "PASS", "unresolved_group_count": 0}},
                {"overall_status": "PASS", "groups": [], "issues": [], "quote_location_pass_count": 1})

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, _ = extractor.run_extraction(
        object(), "prompt", "article", "S0037",
        target_species="Pimephales promelas; Gambusia affinis",
        target_common_names="fathead minnow; mosquitofish",
    )
    gambusia = result["species_extraction_reports"][1]
    assert gambusia["extracted_group_count"] == 2
    assert gambusia["accepted_extracted_group_count"] == 1


def test_multispecies_extraction_does_not_create_cross_species_mismatch_flags(monkeypatch):
    import core.exposure_extractor as extractor

    def fake_single_species(client, prompt, article_text, study_id, species, common_name):
        group = {
            "Study_ID": study_id,
            "Focal_Organism": "Salmo salar" if species == "Danio rerio" else "Danio rerio",
            "Focal_Organism_Class": "Fish",
            "Exposure_Model": "In vivo",
            "Treatment_ID": "S0001_T1" if species == "Danio rerio" else "S0001_T2",
        }
        return ({"all_extracted_groups": [group], "exposure_groups": [group],
                 "review_notes": [], "evidence_repair_log": [],
                 "exposure_scope_filter": {"overall_status": "PASS", "unresolved_group_count": 0}},
                {"overall_status": "PASS", "groups": [], "issues": [], "quote_location_pass_count": 1})

    monkeypatch.setattr(extractor, "_run_single_species_extraction", fake_single_species)
    result, _ = extractor.run_extraction(
        object(), "prompt", "article", "S0001",
        target_species="Danio rerio; Oryzias latipes",
        target_common_names="zebrafish; Japanese medaka",
    )
    assert len(result["exposure_groups"]) == 2
    assert result["multi_species_status"] == "PASS"
    assert result["exposure_scope_filter"]["cross_species_leakage_count"] == 0
