from core.batch_utils import apply_studies_catalog_metadata


def test_species_and_life_stage_are_overwritten_from_catalog_values():
    study = {
        "study_id": "S0029",
        "species": "Carassius carassius",
        "life_stage": "Larvae",
    }
    groups = [
        {"Species": "WRONG_FROM_MODEL", "Life_Stage": "WRONG_FROM_MODEL"},
        {},
    ]
    apply_studies_catalog_metadata(study, groups)
    assert groups == [
        {"Species": "Carassius carassius", "Life_Stage": "Larvae"},
        {"Species": "Carassius carassius", "Life_Stage": "Larvae"},
    ]
