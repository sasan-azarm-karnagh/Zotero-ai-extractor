from pathlib import Path
from zipfile import ZipFile

from core.workbook_manager import append_exposure_rows, load_workbook_snapshot


def _clean_fixture() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "Main-Excel-clean.xlsx"


def _in_vivo_row() -> dict[str, str]:
    return {
        "Treatment_ID": "S0028_T_ABS_TARGET",
        "Study_ID": "S0028",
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
    }


def test_import_resolves_absolute_package_table_relationship_target(tmp_path):
    source = _clean_fixture()
    assert source.is_file(), "Clean review_data_template.xlsx fixture is required."
    source_snapshot = load_workbook_snapshot(source)
    assert "S0028" in source_snapshot["study_ids"]
    assert "S0028" not in source_snapshot["existing_study_ids"]

    workbook = tmp_path / "absolute_table_target.xlsx"
    changed_relationship = False
    with ZipFile(source, "r") as original, ZipFile(workbook, "w") as rewritten:
        for info in original.infolist():
            content = original.read(info.filename)
            if info.filename == "xl/worksheets/_rels/sheet2.xml.rels":
                old = b'Target="../tables/table2.xml"'
                new = b'Target="/xl/tables/table2.xml"'
                if old in content:
                    content = content.replace(old, new, 1)
                    changed_relationship = True
            rewritten.writestr(info, content)

    assert changed_relationship, "Could not locate the expected Exposure_Groups table relationship."
    result = append_exposure_rows(workbook, [_in_vivo_row()], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["status"] == "IMPORTED"
    assert result["rows_added"] == 1
    after = load_workbook_snapshot(workbook)
    assert "S0028" in after["existing_study_ids"]
    assert "S0028_T_ABS_TARGET" in after["existing_treatment_ids"]

