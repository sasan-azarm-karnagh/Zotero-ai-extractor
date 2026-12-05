from core.exposure_schema import EXPOSURE_RESPONSE_SCHEMA, EXCEL_COLUMNS, INTERNAL_MODEL_FIELDS, MODEL_FIELDS


def test_schema_uses_supported_json_schema_types():
    assert EXPOSURE_RESPONSE_SCHEMA["type"] == "object"
    assert EXPOSURE_RESPONSE_SCHEMA["properties"]["exposure_groups"]["type"] == "array"
    item_schema = EXPOSURE_RESPONSE_SCHEMA["properties"]["exposure_groups"]["items"]
    assert item_schema["type"] == "object"
    assert "Treatment_ID" not in item_schema["properties"]
    assert "Study_ID" not in item_schema["properties"]
    assert "Species" not in item_schema["properties"]
    assert "Life_Stage" not in item_schema["properties"]
    assert "Species" not in MODEL_FIELDS
    assert "Life_Stage" not in MODEL_FIELDS


def test_export_columns_match_the_user_workbook_contract():
    assert EXCEL_COLUMNS == [
        "Treatment_ID", "Study_ID", "Species", "Life_Stage", "Exposure_Route",
        "Polymer_Type", "Particle_Size_Value", "Particle_Size_Unit", "Particle_Shape",
        "Concentration_Value", "Concentration_Unit", "Exposure_Duration_Value",
        "Exposure_Duration_Unit", "Co_Exposure", "Co_Exposure_Details", "Notes",
    ]


def test_exposure_model_is_required_for_extraction_but_never_exported_to_excel():
    item_schema = EXPOSURE_RESPONSE_SCHEMA["properties"]["exposure_groups"]["items"]
    assert "Exposure_Model" in item_schema["properties"]
    assert "Exposure_Model" in item_schema["required"]
    assert "Exposure_Model" in INTERNAL_MODEL_FIELDS
    assert "Exposure_Model" not in EXCEL_COLUMNS
    assert len(EXCEL_COLUMNS) == 16
