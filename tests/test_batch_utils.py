from core.batch_utils import (
    build_zotero_indexes,
    choose_primary_pdf,
    match_zotero_parent,
    apply_studies_catalog_metadata,
    make_treatment_ids,
    validate_group_structure,
)


def test_zotero_match_prefers_exact_doi_and_does_not_fuzzy_guess():
    items = [
        {"key": "AAAABBBB", "data": {"itemType": "journalArticle", "title": "Other title", "DOI": "10.1000/abc"}},
        {"key": "CCCCDDDD", "data": {"itemType": "journalArticle", "title": "Exact title", "DOI": "10.1000/def"}},
    ]
    doi_index, title_index = build_zotero_indexes(items)
    match, reason = match_zotero_parent(
        {"study_id": "S0001", "title": "Exact title", "doi": "https://doi.org/10.1000/abc"},
        doi_index, title_index,
    )
    assert match["key"] == "AAAABBBB"
    assert reason == "exact DOI"
    no_match, no_reason = match_zotero_parent(
        {"study_id": "S0003", "title": "Exact title with typo", "doi": "10.1000/missing"},
        doi_index, title_index,
    )
    assert no_match is None
    assert no_reason == "no exact DOI or title match in Zotero"


def test_multiple_pdf_attachments_select_unique_main_pdf():
    pdfs = [
        {"data": {"filename": "Authors - Article title.pdf", "contentType": "application/pdf"}},
        {"data": {"filename": "Authors - Supporting Information.pdf", "contentType": "application/pdf"}},
    ]
    selected, reason = choose_primary_pdf("Article title", pdfs)
    assert selected is pdfs[0]
    assert "unique non-supplementary" in reason


def test_multiple_ambiguous_pdfs_go_to_review():
    pdfs = [
        {"data": {"filename": "Full text.pdf", "contentType": "application/pdf"}},
        {"data": {"filename": "Article.pdf", "contentType": "application/pdf"}},
    ]
    selected, reason = choose_primary_pdf("An unrelated long article title", pdfs)
    assert selected is None
    assert "ambiguous" in reason


def _group():
    return {
        "Treatment_ID": "",
        "Study_ID": "S0001",
        "Species": "Danio rerio",
        "Life_Stage": "Adult",
        "Exposure_Route": "Waterborne",
        "Polymer_Type": "PS",
        "Particle_Size_Value": "1",
        "Particle_Size_Unit": "um",
        "Particle_Shape": "NR",
        "Concentration_Value": "10",
        "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7",
        "Exposure_Duration_Unit": "day",
        "Co_Exposure": "NO",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish",
        "evidence": [],
    }


def test_treatment_ids_are_assigned_sequentially_and_structure_passes():
    groups = [_group(), _group()]
    groups[1]["Concentration_Value"] = "20"
    make_treatment_ids("S0001", groups)
    assert [group["Treatment_ID"] for group in groups] == ["S0001_T1", "S0001_T2"]
    assert validate_group_structure("S0001", groups) == []


def test_conflicting_co_exposure_details_are_blocked():
    group = _group()
    group["Co_Exposure_Details"] = "Sodium lauryl sulfate"
    issues = validate_group_structure("S0001", [group])
    assert any("conflicts" in issue for issue in issues)


def test_single_supplementary_pdf_is_not_selected_as_primary():
    pdfs = [
        {"data": {"filename": "Supporting Information.pdf", "contentType": "application/pdf"}},
    ]
    selected, reason = choose_primary_pdf("Article title", pdfs)
    assert selected is None
    assert "supplementary" in reason


def test_required_extraction_fields_cannot_be_silently_blank():
    group = _group()
    group["Concentration_Unit"] = ""
    make_treatment_ids("S0001", [group])
    issues = validate_group_structure("S0001", [group])
    assert any("Concentration_Unit is blank" in issue for issue in issues)


def test_pristine_and_aged_variants_are_not_duplicate_when_notes_differ():
    pristine = _group()
    aged = _group()
    pristine["Notes"] = "Pristine particles"
    aged["Notes"] = "UV-aged particles"
    groups = [pristine, aged]
    make_treatment_ids("S0001", groups)
    assert validate_group_structure("S0001", groups) == []


def test_identical_conditions_with_identical_notes_remain_duplicates():
    first = _group()
    second = _group()
    groups = [first, second]
    make_treatment_ids("S0001", groups)
    issues = validate_group_structure("S0001", groups)
    assert any("duplicate exposure-condition signature" in issue for issue in issues)


def test_species_and_life_stage_are_copied_from_studies_catalog_and_override_model_values():
    first = _group()
    second = _group()
    first["Species"] = "wrong model value"
    first["Life_Stage"] = "average weight 28.6 g"
    second["Species"] = "another wrong value"
    second["Life_Stage"] = "adult"
    groups = [first, second]

    apply_studies_catalog_metadata(
        {"study_id": "S0029", "species": "Carassius carassius", "life_stage": "Larvae"},
        groups,
    )

    assert all(group["Species"] == "Carassius carassius" for group in groups)
    assert all(group["Life_Stage"] == "Larvae" for group in groups)


def test_blank_catalog_species_or_life_stage_is_written_as_nr():
    group = _group()
    apply_studies_catalog_metadata(
        {"study_id": "S9999", "species": "", "life_stage": None},
        [group],
    )
    assert group["Species"] == "NR"
    assert group["Life_Stage"] == "NR"


def test_particle_state_must_not_be_embedded_in_polymer_type():
    group = _group()
    group["Polymer_Type"] = "Aged polystyrene (APS)"
    group["Notes"] = "UV-aged particles"
    make_treatment_ids("S0001", [group])
    issues = validate_group_structure("S0001", [group])
    assert any("Polymer_Type must contain the base polymer only" in issue for issue in issues)




def test_amorphous_is_not_accepted_as_geometric_particle_shape():
    group = _group()
    group["Particle_Shape"] = "amorphous"
    make_treatment_ids("S0001", [group])
    issues = validate_group_structure("S0001", [group])
    assert any("describes material structure/crystallinity" in issue for issue in issues)


def test_same_exposure_conditions_in_two_catalog_species_are_not_duplicates():
    first = _group()
    second = _group()
    first["Focal_Organism"] = "Pimephales promelas"
    second["Focal_Organism"] = "Gambusia affinis"
    groups = [first, second]
    make_treatment_ids("S0001", groups)
    assert validate_group_structure("S0001", groups) == []
