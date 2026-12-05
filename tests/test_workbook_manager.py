from pathlib import Path
import re
import shutil
from zipfile import ZipFile

import pytest

from core.exposure_schema import EXCEL_COLUMNS
from core.workbook_manager import (
    WorkbookImportError,
    append_exposure_rows,
    load_workbook_snapshot,
)


def _row(study_id="S0028", treatment_id=None, concentration="10"):
    return {
        "Treatment_ID": treatment_id or f"{study_id}_T1",
        "Study_ID": study_id,
        "Species": "Danio rerio",
        "Life_Stage": "Adult",
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish",
        "Exposure_Route": "Waterborne",
        "Polymer_Type": "PS",
        "Particle_Size_Value": "1",
        "Particle_Size_Unit": "um",
        "Particle_Shape": "NR",
        "Concentration_Value": concentration,
        "Concentration_Unit": "mg/L",
        "Exposure_Duration_Value": "7",
        "Exposure_Duration_Unit": "day",
        "Co_Exposure": "NO",
        "Co_Exposure_Details": "NR",
        "Notes": "",
    }


def _source_workbook() -> Path | None:
    """Return a clean, deterministic workbook fixture, never the live master.

    Main-Excel.xlsx is user data and changes as studies are imported. Tests that
    exercise first-time imports must use the retained review_data_template.xlsx
    fixture, which contains the Studies catalog but excludes calibration imports.
    """
    project_root = Path(__file__).resolve().parents[1]
    candidates = [
        project_root / "tests" / "fixtures" / "Main-Excel-clean.xlsx",
        project_root / "data" / "review_data_template.xlsx",
    ]
    for source in candidates:
        if source.is_file():
            snapshot = load_workbook_snapshot(source)
            if "S0028" in snapshot["study_ids"] and "S0028" not in snapshot["existing_study_ids"]:
                return source
    raise FileNotFoundError(
        "A clean test workbook fixture is required. Expected tests/fixtures/Main-Excel-clean.xlsx "
        "or data/review_data_template.xlsx with the Studies catalog and no S0028 Exposure_Groups rows."
    )

def _table_path_for_exposure(zip_file: ZipFile) -> str:
    from xml.etree import ElementTree as ET

    ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    rels = ET.fromstring(zip_file.read("xl/worksheets/_rels/sheet2.xml.rels"))
    relation = next(
        item for item in rels.findall(f"{{{ns}}}Relationship")
        if item.attrib.get("Type", "").endswith("/table")
    )
    import posixpath
    return posixpath.normpath(posixpath.join("xl/worksheets", relation.attrib["Target"]))


def test_master_workbook_snapshot_and_safe_append_preserves_other_parts(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_master.xlsx"
    shutil.copy2(source, workbook)

    before = load_workbook_snapshot(workbook)
    assert before["study_count"] >= 28
    assert "S0028" in before["study_ids"]
    assert "S0028" not in before["existing_study_ids"]

    # Catalog-owned metadata must be read from the Studies worksheet.
    catalog_by_id = {row["study_id"]: row for row in before["catalog"]}
    expected_catalog_metadata = {
        "S0028": ("Danio rerio", "Adult"),
        "S0029": ("Carassius carassius", "Larvae"),
        "S0030": ("Danio rerio", "Larvae"),
        "S0031": ("Danio rerio", "Embryo"),
        "S0032": ("Danio rerio", "Adult"),
    }
    for study_id, (species, life_stage) in expected_catalog_metadata.items():
        assert catalog_by_id[study_id]["species"] == species
        assert catalog_by_id[study_id]["life_stage"] == life_stage

    result = append_exposure_rows(workbook, [_row()], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["status"] == "IMPORTED"
    assert result["rows_added"] == 1
    assert Path(result["backup_path"]).is_file()

    after = load_workbook_snapshot(workbook)
    assert "S0028" in after["existing_study_ids"]
    assert "S0028_T1" in after["existing_treatment_ids"]
    assert after["exposure_row_count"] == before["exposure_row_count"] + 1

    # The OOXML importer must retain every package component outside the target sheet/table.
    with ZipFile(source) as original_zip, ZipFile(workbook) as updated_zip:
        assert set(original_zip.namelist()) == set(updated_zip.namelist())
        for protected in [
            name for name in original_zip.namelist()
            if name.startswith("customXml/")
            or name in {"xl/connections.xml", "xl/calcChain.xml", "xl/worksheets/sheet1.xml"}
        ]:
            assert original_zip.read(protected) == updated_zip.read(protected)

    try:
        append_exposure_rows(workbook, [_row()], human_review_approved=True, fresh_revalidation_passed=True)
    except WorkbookImportError as exc:
        assert "already has Exposure_Groups" in str(exc)
    else:
        raise AssertionError("Duplicate Study_ID import should be blocked.")


def test_import_resolves_absolute_package_table_relationship_target(tmp_path):
    source = _source_workbook()
    workbook = tmp_path / "test_absolute_table_target.xlsx"

    # Repackage the clean fixture with a package-root absolute table target.
    # This is valid OOXML and must resolve to the same ZIP member as ../tables/table2.xml.
    with ZipFile(source, "r") as original, ZipFile(workbook, "w") as rewritten:
        for info in original.infolist():
            content = original.read(info.filename)
            if info.filename == "xl/worksheets/_rels/sheet2.xml.rels":
                content = content.replace(
                    b'Target="../tables/table2.xml"',
                    b'Target="/xl/tables/table2.xml"',
                )
                assert b'Target="/xl/tables/table2.xml"' in content
            rewritten.writestr(info, content)

    result = append_exposure_rows(workbook, [_row()], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["status"] == "IMPORTED"
    assert result["rows_added"] == 1
    after = load_workbook_snapshot(workbook)
    assert "S0028" in after["existing_study_ids"]
    assert "S0028_T1" in after["existing_treatment_ids"]


def test_table_and_worksheet_ranges_expand_past_reserved_capacity(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_expand.xlsx"
    shutil.copy2(source, workbook)
    before = load_workbook_snapshot(workbook)

    # Fill from the current last row through row 1023, one row beyond the preformatted table.
    rows_needed = 1023 - before["last_exposure_row"]
    rows = [
        _row("S0028", treatment_id=f"S0028_T{index}", concentration=str(index))
        for index in range(1, rows_needed + 1)
    ]
    result = append_exposure_rows(workbook, rows, human_review_approved=True, fresh_revalidation_passed=True)
    assert result["last_row"] == 1023

    after = load_workbook_snapshot(workbook)
    assert after["last_exposure_row"] == 1023
    assert after["exposure_row_count"] == before["exposure_row_count"] + rows_needed

    with ZipFile(workbook) as zip_file:
        table_path = _table_path_for_exposure(zip_file)
        table_xml = zip_file.read(table_path).decode("utf-8")
        worksheet_xml = zip_file.read("xl/worksheets/sheet2.xml").decode("utf-8")
        workbook_xml = zip_file.read("xl/workbook.xml").decode("utf-8")
        assert 'ref="A1:P1023"' in table_xml
        assert 'ref="A1:P1023"' in worksheet_xml
        assert "N2:N1023" in worksheet_xml
        if "Exposure_Groups!$A$1:$P$" in workbook_xml:
            assert re.search(r"Exposure_Groups!\$A\$1:\$P\$1023", workbook_xml)


def test_workbook_import_rejects_ex_vivo_scope_even_when_excel_columns_are_present(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_scope_block.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row["Exposure_Model"] = "Ex vivo"
    try:
        append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    except WorkbookImportError as exc:
        assert "In vivo-only export" in str(exc)
    else:
        raise AssertionError("Ex vivo rows must be rejected before Excel writing.")


def test_workbook_import_requires_internal_exposure_model_gate(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_scope_missing.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row.pop("Exposure_Model")
    try:
        append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    except WorkbookImportError as exc:
        assert "Exposure_Model" in str(exc)
    else:
        raise AssertionError("Rows without Exposure_Model must fail closed.")


def test_internal_exposure_model_is_not_added_to_the_excel_schema():
    assert EXCEL_COLUMNS[-1] == "Notes"
    assert "Exposure_Model" not in EXCEL_COLUMNS
    assert len(EXCEL_COLUMNS) == 16


def test_workbook_import_requires_internal_focal_organism_gate(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_focal_missing.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row.pop("Focal_Organism")
    try:
        append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    except WorkbookImportError as exc:
        assert "Focal_Organism" in str(exc)
    else:
        raise AssertionError("Rows without Focal_Organism must fail closed.")


def test_workbook_import_does_not_compare_focal_organism_with_studies_species(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_authoritative_catalog.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row["Focal_Organism"] = "Salmo salar"
    result = append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["rows_added"] == 1
    snapshot = load_workbook_snapshot(workbook)
    assert snapshot["catalog"][0]["species"]


def test_workbook_import_rejects_catalog_metadata_override(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_catalog_override.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row["Species"] = "Carassius auratus"
    try:
        append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    except WorkbookImportError as exc:
        assert "Species differs from Studies catalog" in str(exc)
    else:
        raise AssertionError("Model/article species must not override Studies catalog metadata.")


def test_workbook_import_allows_each_species_in_a_semicolon_catalog_list(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "test_multispecies_target.xlsx"
    shutil.copy2(source, workbook)
    snapshot = load_workbook_snapshot(workbook)
    s0037 = next(row for row in snapshot["catalog"] if row["study_id"] == "S0037")
    row = _row("S0037", treatment_id="S0037_T1")
    row["Species"] = s0037["species"]
    row["Life_Stage"] = s0037["life_stage"]
    row["Focal_Organism"] = "Gambusia affinis"
    result = append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["status"] == "IMPORTED"
    assert result["rows_added"] == 1


def test_workbook_import_allows_review_flags_after_approval_when_notes_explain_them(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "review_flagged_import.xlsx"
    shutil.copy2(source, workbook)
    row = _row()
    row["Notes"] = "HUMAN REVIEW REQUIRED — Concentration_Value: candidate 10. Reason: Needs human review."
    row["__human_review_flags"] = [{
        "group_index": 1,
        "field": "Concentration_Value",
        "reason": "Needs human review.",
        "requires_human_review": True,
    }]
    result = append_exposure_rows(workbook, [row], human_review_approved=True, fresh_revalidation_passed=True)
    assert result["status"] == "IMPORTED"
    assert result["rows_added"] == 1


def test_workbook_import_rejects_review_flags_when_notes_do_not_explain_them(tmp_path):
    row = _row()
    row["__human_review_flags"] = [{
        "group_index": 1,
        "field": "Concentration_Value",
        "reason": "Needs human review.",
        "requires_human_review": True,
    }]
    with pytest.raises(WorkbookImportError, match="HUMAN REVIEW REQUIRED explanation in Notes"):
        append_exposure_rows(tmp_path / "must_not_be_created.xlsx", [row], human_review_approved=True, fresh_revalidation_passed=True)
    assert not (tmp_path / "must_not_be_created.xlsx").exists()


def test_workbook_import_does_not_require_preimport_approval_or_revalidation(tmp_path):
    source = _source_workbook()
    if source is None:
        return
    workbook = tmp_path / "post_import_review_policy.xlsx"
    shutil.copy2(source, workbook)
    before = load_workbook_snapshot(workbook)
    result = append_exposure_rows(
        workbook, [_row()], human_review_approved=False,
        fresh_revalidation_passed=False, create_backup=False,
    )
    after = load_workbook_snapshot(workbook)
    assert result["rows_added"] == 1
    assert after["existing_study_ids"] == before["existing_study_ids"] | {"S0028"}
    assert after["exposure_row_count"] == before["exposure_row_count"] + 1
