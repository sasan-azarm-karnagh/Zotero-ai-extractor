"""Read the master workbook and append validated Exposure_Groups safely.

The master file contains Excel connections, custom XML, tables, data validations,
and formula-based identifiers. To avoid stripping unsupported Excel features,
imports patch only the Exposure_Groups worksheet XML and its table range inside
the XLSX ZIP package. All other package parts are copied byte-for-byte.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import posixpath
import re
import shutil
import tempfile
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile
from xml.sax.saxutils import escape

from core.exposure_schema import EXCEL_COLUMNS
from core.exposure_scope import normalize_exposure_model


class WorkbookContractError(RuntimeError):
    """The workbook does not match the expected structure or data contract."""


class WorkbookImportError(RuntimeError):
    """A validated batch could not be safely committed to the workbook."""


_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _clean(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _column_index(cell_ref: str) -> int:
    match = re.match(r"([A-Z]+)\d+$", cell_ref)
    if not match:
        raise WorkbookContractError(f"Invalid cell reference in worksheet: {cell_ref!r}")
    number = 0
    for char in match.group(1):
        number = number * 26 + ord(char) - 64
    return number - 1


def _workbook_sheet_paths(zip_file: ZipFile) -> dict[str, str]:
    workbook_root = ET.fromstring(zip_file.read("xl/workbook.xml"))
    rels_root = ET.fromstring(zip_file.read("xl/_rels/workbook.xml.rels"))
    rel_map = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in rels_root.findall(f"{{{_PACKAGE_REL_NS}}}Relationship")
    }
    paths: dict[str, str] = {}
    sheets_node = workbook_root.find(f"{{{_MAIN_NS}}}sheets")
    if sheets_node is None:
        raise WorkbookContractError("Workbook package has no sheets collection.")
    for sheet_node in sheets_node.findall(f"{{{_MAIN_NS}}}sheet"):
        name = sheet_node.attrib.get("name", "")
        rel_id = sheet_node.attrib.get(f"{{{_OFFICE_REL_NS}}}id", "")
        target = rel_map.get(rel_id)
        if not name or not target:
            raise WorkbookContractError(f"Missing worksheet relationship for sheet {name!r}.")
        sheet_path = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.normpath(posixpath.join("xl", target))
        )
        paths[name] = sheet_path
    return paths


def _load_shared_strings(zip_file: ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zip_file.namelist():
        return []
    root = ET.fromstring(zip_file.read("xl/sharedStrings.xml"))
    values: list[str] = []
    for item in root.findall(f"{{{_MAIN_NS}}}si"):
        values.append("".join(node.text or "" for node in item.iter(f"{{{_MAIN_NS}}}t")))
    return values


def _cell_value(cell: ET.Element, shared_strings: list[str]) -> Any:
    cell_type = cell.attrib.get("t", "")
    value_node = cell.find(f"{{{_MAIN_NS}}}v")
    if cell_type == "inlineStr":
        inline = cell.find(f"{{{_MAIN_NS}}}is")
        return "".join(node.text or "" for node in inline.iter(f"{{{_MAIN_NS}}}t")) if inline is not None else ""
    if value_node is None or value_node.text is None:
        formula = cell.find(f"{{{_MAIN_NS}}}f")
        return f"={formula.text}" if formula is not None and formula.text else None

    raw = value_node.text
    if cell_type == "s":
        try:
            return shared_strings[int(raw)]
        except (ValueError, IndexError):
            raise WorkbookContractError(f"Invalid shared-string index {raw!r} in cell {cell.attrib.get('r')}.")
    if cell_type == "str" or cell_type == "e":
        return raw
    if cell_type == "b":
        return raw == "1"
    if cell_type in {"", "n"}:
        try:
            number = float(raw)
            return int(number) if number.is_integer() else number
        except ValueError:
            return raw
    return raw


def _read_sheet_rows(zip_file: ZipFile, sheet_path: str, shared_strings: list[str]) -> list[tuple[int, list[Any]]]:
    root = ET.fromstring(zip_file.read(sheet_path))
    sheet_data = root.find(f"{{{_MAIN_NS}}}sheetData")
    if sheet_data is None:
        raise WorkbookContractError(f"Worksheet {sheet_path} has no sheetData element.")
    result: list[tuple[int, list[Any]]] = []
    for row_node in sheet_data.findall(f"{{{_MAIN_NS}}}row"):
        try:
            row_number = int(row_node.attrib["r"])
        except (KeyError, ValueError) as exc:
            raise WorkbookContractError(f"Invalid row number in {sheet_path}.") from exc
        cells: dict[int, Any] = {}
        max_column = 0
        for cell in row_node.findall(f"{{{_MAIN_NS}}}c"):
            index = _column_index(cell.attrib.get("r", ""))
            cells[index] = _cell_value(cell, shared_strings)
            max_column = max(max_column, index + 1)
        values = [None] * max_column
        for index, value in cells.items():
            values[index] = value
        result.append((row_number, values))
    return result


def _resolve_cell_value(value: Any, row_number: int) -> Any:
    """Resolve generated Study_ID formula values when a cached result is absent."""
    if isinstance(value, str) and value.startswith("="):
        normalized = re.sub(r"\s+", "", value).casefold()
        if normalized == '="s"&text(row()-1,"0000")':
            return f"S{row_number - 1:04d}"
    return value


def _resolve_treatment_id(value: Any, study_id: str, sequence: int) -> str:
    """Resolve the table's calculated-column Treatment_ID formula for duplicate checks."""
    if isinstance(value, str) and value.startswith("="):
        normalized = re.sub(r"\s+", "", value).casefold()
        if "countif(" in normalized and '"_t"' in normalized:
            return f"{study_id}_T{sequence}"
    return _clean(value)


def _study_sort_key(study_id: str) -> tuple[int, str]:
    match = re.fullmatch(r"S(\d+)", study_id.strip(), flags=re.IGNORECASE)
    if not match:
        raise ValueError(f"Invalid Study_ID format: {study_id!r}; expected S followed by digits.")
    return int(match.group(1)), study_id.upper()


def load_workbook_snapshot(workbook_path: Path) -> dict[str, Any]:
    """Read the study catalog and existing exposure IDs using standard OOXML parsing."""
    workbook_path = Path(workbook_path)
    if not workbook_path.is_file():
        raise FileNotFoundError(
            f"Master workbook was not found: {workbook_path}. Set WORKBOOK_PATH in .env."
        )
    try:
        with ZipFile(workbook_path, "r") as zip_file:
            bad_file = zip_file.testzip()
            if bad_file:
                raise WorkbookContractError(f"XLSX package failed ZIP integrity check at {bad_file}.")
            sheet_paths = _workbook_sheet_paths(zip_file)
            required_sheets = {"Studies", "Exposure_Groups", "Codebook"}
            missing = required_sheets.difference(sheet_paths)
            if missing:
                raise WorkbookContractError(
                    "Master workbook is missing required sheet(s): " + ", ".join(sorted(missing))
                )
            shared_strings = _load_shared_strings(zip_file)
            studies_rows = _read_sheet_rows(zip_file, sheet_paths["Studies"], shared_strings)
            exposure_rows = _read_sheet_rows(zip_file, sheet_paths["Exposure_Groups"], shared_strings)
    except WorkbookContractError:
        raise
    except Exception as exc:
        raise WorkbookContractError(f"Could not read master XLSX package: {type(exc).__name__}: {exc}") from exc

    def row_by_number(rows: list[tuple[int, list[Any]]], number: int) -> list[Any]:
        return next((values for row_number, values in rows if row_number == number), [])

    study_headers = [_clean(value) for value in row_by_number(studies_rows, 1)]
    # Species and Life_Stage are mandatory catalog-owned fields for this project.
    # Do not silently omit them: the batch runner must copy their exact values
    # into Exposure_Groups for every treatment row.
    required_study_headers = ["Study_ID", "Title", "DOI", "Species", "Life_Stage"]
    missing_study_headers = [name for name in required_study_headers if name not in study_headers]
    if missing_study_headers:
        raise WorkbookContractError(
            "Studies sheet is missing required catalog column(s): "
            + ", ".join(missing_study_headers)
            + ". Species and Life_Stage must be read from Studies, not extracted by Gemini."
        )
    study_idx = {name: study_headers.index(name) for name in required_study_headers}
    if "Common_Name" in study_headers:
        study_idx["Common_Name"] = study_headers.index("Common_Name")

    catalog: list[dict[str, str]] = []
    seen_study_ids: set[str] = set()
    for row_number, values in studies_rows:
        if row_number == 1:
            continue
        padded = values + [None] * max(0, len(study_headers) - len(values))
        study_id = _clean(_resolve_cell_value(padded[study_idx["Study_ID"]], row_number))
        if not study_id:
            continue
        if study_id in seen_study_ids:
            raise WorkbookContractError(f"Duplicate Study_ID in Studies sheet: {study_id}")
        seen_study_ids.add(study_id)
        catalog.append({
            "study_id": study_id,
            "title": _clean(padded[study_idx["Title"]]),
            "doi": _clean(padded[study_idx["DOI"]]),
            "species": _clean(padded[study_idx["Species"]]),
            "common_name": _clean(padded[study_idx["Common_Name"]]) if "Common_Name" in study_idx else "",
            "life_stage": _clean(padded[study_idx["Life_Stage"]]),
        })

    exposure_headers = [_clean(value) for value in row_by_number(exposure_rows, 1)]
    if exposure_headers[:len(EXCEL_COLUMNS)] != EXCEL_COLUMNS:
        raise WorkbookContractError(
            "Exposure_Groups headers do not match the 16-column extraction schema.\n"
            f"Expected: {EXCEL_COLUMNS}\nFound: {exposure_headers}"
        )
    study_id_col = EXCEL_COLUMNS.index("Study_ID")
    treatment_id_col = EXCEL_COLUMNS.index("Treatment_ID")
    existing_study_ids: set[str] = set()
    existing_treatment_ids: set[str] = set()
    existing_rows_by_treatment_id: dict[str, dict[str, str]] = {}
    existing_treatment_ids_by_study: dict[str, set[str]] = {}
    treatment_sequence: dict[str, int] = {}
    exposure_row_count = 0
    last_exposure_row = 1
    for row_number, row in exposure_rows:
        if row_number == 1:
            continue
        padded = row + [None] * max(0, len(EXCEL_COLUMNS) - len(row))
        sid = _clean(padded[study_id_col])
        if not sid:
            continue
        existing_study_ids.add(sid)
        exposure_row_count += 1
        last_exposure_row = max(last_exposure_row, row_number)
        treatment_sequence[sid] = treatment_sequence.get(sid, 0) + 1
        tid_value = padded[treatment_id_col]
        tid = _resolve_treatment_id(tid_value, sid, treatment_sequence[sid])
        suffix = re.search(r"_T(\d+)$", tid, flags=re.IGNORECASE)
        if suffix:
            treatment_sequence[sid] = max(treatment_sequence[sid], int(suffix.group(1)))
        if tid:
            existing_treatment_ids.add(tid)
            existing_treatment_ids_by_study.setdefault(sid, set()).add(tid)
            existing_rows_by_treatment_id[tid] = {
                header: _clean(padded[index])
                for index, header in enumerate(EXCEL_COLUMNS)
            }

    return {
        "catalog": sorted(catalog, key=lambda r: _study_sort_key(r["study_id"])),
        "study_ids": seen_study_ids,
        "existing_study_ids": existing_study_ids,
        "existing_treatment_ids": existing_treatment_ids,
        "existing_treatment_ids_by_study": existing_treatment_ids_by_study,
        "existing_rows_by_treatment_id": existing_rows_by_treatment_id,
        "study_count": len(catalog),
        "exposure_row_count": exposure_row_count,
        "last_exposure_row": last_exposure_row,
        "sheet_names": list(sheet_paths),
    }

def write_catalog_json(catalog: list[dict[str, str]], output_path: Path) -> None:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, output_path)


def create_workbook_backup(workbook_path: Path, backup_dir: Path | None = None) -> Path:
    workbook_path = Path(workbook_path)
    if not workbook_path.is_file():
        raise FileNotFoundError(f"Master workbook not found: {workbook_path}")
    target_dir = Path(backup_dir) if backup_dir else workbook_path.parent / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target_dir / f"{workbook_path.stem}_pre_batch_{stamp}{workbook_path.suffix}"
    shutil.copy2(workbook_path, backup_path)
    return backup_path


def _excel_value(value: Any) -> Any:
    """Store simple scalar numbers as numbers while preserving ranges/NR strings."""
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.upper() == "NR":
        return "NR"
    if re.fullmatch(r"[-+]?\d+", text):
        try:
            return int(text)
        except ValueError:
            return text
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\d*\.\d+)(?:[eE][-+]?\d+)?", text):
        try:
            number = float(text)
            return number if math.isfinite(number) else text
        except ValueError:
            return text
    return text


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, rem = divmod(number - 1, 26)
        result = chr(65 + rem) + result
    return result


def _get_ooxml_parts(zip_file: ZipFile, sheet_name: str) -> tuple[str, str]:
    workbook_root = ET.fromstring(zip_file.read("xl/workbook.xml"))
    rels_root = ET.fromstring(zip_file.read("xl/_rels/workbook.xml.rels"))
    rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels_root.findall(f"{{{_PACKAGE_REL_NS}}}Relationship")}
    sheet_node = next(
        (node for node in workbook_root.findall(f"{{{_MAIN_NS}}}sheets/{{{_MAIN_NS}}}sheet")
         if node.attrib.get("name") == sheet_name),
        None,
    )
    if sheet_node is None:
        raise WorkbookContractError(f"Worksheet {sheet_name!r} was not found in workbook.xml.")
    rel_id = sheet_node.attrib.get(f"{{{_OFFICE_REL_NS}}}id")
    target = rel_map.get(rel_id or "")
    if not target:
        raise WorkbookContractError(f"Worksheet relationship is missing for {sheet_name}.")
    sheet_path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
    rels_path = posixpath.join(posixpath.dirname(sheet_path), "_rels", posixpath.basename(sheet_path) + ".rels")
    sheet_rels_root = ET.fromstring(zip_file.read(rels_path))
    table_relationships = [
        rel for rel in sheet_rels_root.findall(f"{{{_PACKAGE_REL_NS}}}Relationship")
        if rel.attrib.get("Type", "").endswith("/table")
    ]
    if len(table_relationships) != 1:
        raise WorkbookContractError(
            f"Expected exactly one structured table relationship on {sheet_name}; found {len(table_relationships)}."
        )
    table_target = table_relationships[0].attrib["Target"]
    # OPC relationship targets beginning with '/' are absolute from the package
    # root, not filesystem paths. ZipFile member names never begin with '/'.
    if table_target.startswith("/"):
        table_path = posixpath.normpath(table_target).lstrip("/")
    else:
        table_path = posixpath.normpath(
            posixpath.join(posixpath.dirname(sheet_path), table_target)
        ).lstrip("/")
    if not table_path or table_path == ".":
        raise WorkbookContractError(
            f"Invalid table relationship target for {sheet_name}: {table_target!r}."
        )
    if table_path not in zip_file.namelist():
        raise WorkbookContractError(
            f"Table relationship for {sheet_name} points to missing package part "
            f"{table_path!r} (Target={table_target!r})."
        )
    return sheet_path, table_path


def _xml_prefix(xml_fragment: str, local_name: str) -> str:
    """Return the namespace prefix used for a local XML element name, including ':'."""
    match = re.search(rf'<(?P<prefix>[A-Za-z_][\w.-]*:)?{re.escape(local_name)}\b', xml_fragment)
    return (match.group("prefix") or "") if match else ""


def _row_pattern(row_number: int, xml_text: str = "") -> re.Pattern[str]:
    # Excel may serialize worksheet elements with a namespace prefix (e.g. x:row).
    prefix = re.escape(_xml_prefix(xml_text, "row"))
    return re.compile(
        rf'<{prefix}row\b(?=[^>]*\br="{row_number}")[^>]*>.*?</{prefix}row>',
        flags=re.DOTALL,
    )


def _cell_pattern(cell_ref: str, prefix: str = "") -> re.Pattern[str]:
    tag = re.escape(prefix)
    return re.compile(
        rf'<{tag}c\b(?=[^>]*\br="{re.escape(cell_ref)}")[^>]*(?:/>|>.*?</{tag}c>)',
        flags=re.DOTALL,
    )


def _style_from_cell(cell_xml: str) -> str:
    match = re.search(r'\bs="([^"]+)"', cell_xml)
    return f' s="{match.group(1)}"' if match else ""


def _render_cell(cell_ref: str, value: Any, style_attr: str, prefix: str = "") -> str:
    value = _excel_value(value)
    cell_tag = f"{prefix}c"
    inline_tag = f"{prefix}is"
    text_tag = f"{prefix}t"
    value_tag = f"{prefix}v"
    if value is None:
        return f'<{cell_tag} r="{cell_ref}"{style_attr}/>'
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
        return f'<{cell_tag} r="{cell_ref}"{style_attr} t="inlineStr"><{inline_tag}><{text_tag}>{text}</{text_tag}></{inline_tag}></{cell_tag}>'
    if isinstance(value, (int, float)):
        numeric = format(value, ".15g") if isinstance(value, float) else str(value)
        return f'<{cell_tag} r="{cell_ref}"{style_attr}><{value_tag}>{numeric}</{value_tag}></{cell_tag}>'
    text = str(value)
    preserve = ' xml:space="preserve"' if text != text.strip() or "  " in text else ""
    return (
        f'<{cell_tag} r="{cell_ref}"{style_attr} t="inlineStr"><{inline_tag}>'
        f'<{text_tag}{preserve}>{escape(text)}</{text_tag}></{inline_tag}></{cell_tag}>'
    )


def _update_row_xml(row_xml: str, row_number: int, values: list[Any], template_styles: dict[int, str]) -> str:
    prefix = _xml_prefix(row_xml, "row")
    row_close_tag = f"</{prefix}row>"
    for col_number, value in enumerate(values, start=1):
        ref = f"{_column_name(col_number)}{row_number}"
        pattern = _cell_pattern(ref, prefix)
        match = pattern.search(row_xml)
        style_attr = _style_from_cell(match.group(0)) if match else template_styles.get(col_number, "")
        rendered = _render_cell(ref, value, style_attr, prefix)
        if match:
            row_xml = row_xml[:match.start()] + rendered + row_xml[match.end():]
        else:
            row_close = row_xml.rfind(row_close_tag)
            if row_close < 0:
                raise WorkbookImportError(f"Could not add cell {ref}; malformed row XML.")
            row_xml = row_xml[:row_close] + rendered + row_xml[row_close:]
    return row_xml


def _extract_template_styles(row_xml: str) -> dict[int, str]:
    styles: dict[int, str] = {}
    prefix = re.escape(_xml_prefix(row_xml, "row"))
    for match in re.finditer(rf'<{prefix}c\b(?=[^>]*\br="([A-Z]+)\d+")[^>]*(?:/>|>.*?</{prefix}c>)', row_xml, flags=re.DOTALL):
        cell_xml = match.group(0)
        ref = re.search(r'\br="([A-Z]+)\d+"', cell_xml)
        if not ref:
            continue
        letters = ref.group(1)
        col = 0
        for char in letters:
            col = col * 26 + ord(char) - 64
        styles[col] = _style_from_cell(cell_xml)
    return styles


def _append_ooxml_rows(
    workbook_path: Path,
    output_path: Path,
    rows: list[list[Any]],
    start_row: int,
    template_row: int,
) -> None:
    with ZipFile(workbook_path, "r") as source:
        bad_file = source.testzip()
        if bad_file:
            raise WorkbookImportError(f"The master XLSX package failed ZIP integrity check at {bad_file}.")
        sheet_path, table_path = _get_ooxml_parts(source, "Exposure_Groups")
        sheet_xml = source.read(sheet_path).decode("utf-8")
        table_xml = source.read(table_path).decode("utf-8")
        template_match = _row_pattern(template_row, sheet_xml).search(sheet_xml)
        if not template_match:
            raise WorkbookImportError(f"Could not locate template row {template_row} in the worksheet XML.")
        template_row_xml = template_match.group(0)
        template_styles = _extract_template_styles(template_row_xml)
        if len(template_styles) < len(EXCEL_COLUMNS):
            raise WorkbookImportError("The template row does not contain the expected 16 styled columns.")

        new_last_row = start_row + len(rows) - 1
        for offset, values in enumerate(rows):
            row_number = start_row + offset
            row_match = _row_pattern(row_number, sheet_xml).search(sheet_xml)
            if row_match:
                row_xml = _update_row_xml(row_match.group(0), row_number, values, template_styles)
                sheet_xml = sheet_xml[:row_match.start()] + row_xml + sheet_xml[row_match.end():]
            else:
                # Beyond the preformatted table area, clone only the regular data-row structure.
                row_prefix = _xml_prefix(template_row_xml, "row")
                template_open = re.search(rf'<{re.escape(row_prefix)}row\b[^>]*>', template_row_xml).group(0)
                row_open = re.sub(r'\br="\d+"', f'r="{row_number}"', template_open, count=1)
                cells = "".join(
                    _render_cell(f"{_column_name(col)}{row_number}", values[col - 1], template_styles.get(col, ""), row_prefix)
                    for col in range(1, len(EXCEL_COLUMNS) + 1)
                )
                new_row_xml = row_open + cells + f"</{row_prefix}row>"
                sheet_data_close = f"</{row_prefix}sheetData>"
                sheet_data_end = sheet_xml.find(sheet_data_close)
                if sheet_data_end < 0:
                    raise WorkbookImportError("The Exposure_Groups worksheet has no sheetData element.")
                sheet_xml = sheet_xml[:sheet_data_end] + new_row_xml + sheet_xml[sheet_data_end:]

        # Grow the worksheet dimension only when the preallocated range is exceeded.
        dimension_prefix = re.escape(_xml_prefix(sheet_xml, "dimension"))
        dimension = re.search(rf'<{dimension_prefix}dimension\b[^>]*\bref="A1:P(\d+)"[^>]*/>', sheet_xml)
        dimension_last = int(dimension.group(1)) if dimension else 0
        if dimension and new_last_row > dimension_last:
            sheet_xml = sheet_xml[:dimension.start()] + dimension.group(0).replace(
                f"A1:P{dimension_last}", f"A1:P{new_last_row}"
            ) + sheet_xml[dimension.end():]

        # Extend the Co_Exposure list validation range if the existing table capacity is exceeded.
        if new_last_row > 1022:
            sheet_xml = re.sub(r'(?<=N2:N)\d+', str(new_last_row), sheet_xml, count=1)

        # Extend the structured Exposure_Groups table and its filter when required.
        table_ref = re.search(r'\bref="A1:P(\d+)"', table_xml)
        if not table_ref:
            raise WorkbookImportError("Could not locate the Exposure_Groups table range in its XML.")
        current_table_last = int(table_ref.group(1))
        if new_last_row > current_table_last:
            table_xml = re.sub(r'(?<=ref="A1:P)\d+(?=")', str(new_last_row), table_xml)
            sheet_workbook_xml = source.read("xl/workbook.xml").decode("utf-8")
            sheet_workbook_xml = re.sub(
                r'(Exposure_Groups!\$A\$1:\$P\$)\d+',
                rf'\g<1>{new_last_row}',
                sheet_workbook_xml,
            )
        else:
            sheet_workbook_xml = None

        replacements = {sheet_path: sheet_xml.encode("utf-8")}
        if new_last_row > current_table_last:
            replacements[table_path] = table_xml.encode("utf-8")
        if sheet_workbook_xml is not None:
            replacements["xl/workbook.xml"] = sheet_workbook_xml.encode("utf-8")

        with ZipFile(output_path, "w", compression=ZIP_DEFLATED) as destination:
            for info in source.infolist():
                data = replacements.get(info.filename)
                if data is None:
                    data = source.read(info.filename)
                destination.writestr(info, data)


def append_exposure_rows(
    workbook_path: Path,
    rows: list[dict[str, Any]],
    *,
    backup_path: Path | None = None,
    create_backup: bool = True,
    human_review_approved: bool = False,
    fresh_revalidation_passed: bool = False,
) -> dict[str, Any]:
    """Append one hard-gate-validated study's rows; preserve unrelated XLSX parts.

    Legacy approval/revalidation keyword arguments are accepted for caller
    compatibility but are not import preconditions. Any pending review flags must
    remain explained by a HUMAN REVIEW REQUIRED note in the corresponding row.
    """
    workbook_path = Path(workbook_path)
    if not rows:
        raise WorkbookImportError("No rows were provided for Excel import.")

    prepared: list[list[Any]] = []
    study_ids: set[str] = set()
    treatment_ids: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise WorkbookImportError(f"Import row {index} is not an object.")
        pending_review = row.get("__human_review_flags", [])
        if pending_review:
            notes = _clean(row.get("Notes"))
            if "HUMAN REVIEW REQUIRED" not in notes.upper():
                raise WorkbookImportError(
                    f"Import row {index} has review flags but no HUMAN REVIEW REQUIRED explanation in Notes."
                )
        missing = [column for column in EXCEL_COLUMNS if column not in row]
        if missing:
            raise WorkbookImportError(f"Import row {index} is missing columns: {missing}")
        scope_model = normalize_exposure_model(row.get("Exposure_Model"))
        if scope_model != "In vivo":
            raise WorkbookImportError(
                f"Import row {index} is not eligible for the In vivo-only export "
                f"(Exposure_Model={row.get('Exposure_Model')!r})."
            )
        focal_organism = _clean(row.get("Focal_Organism"))
        focal_class = _clean(row.get("Focal_Organism_Class"))
        if focal_class != "Fish":
            raise WorkbookImportError(
                f"Import row {index} is not verified as a fish focal organism (Focal_Organism_Class={focal_class!r})."
            )
        if not focal_organism:
            raise WorkbookImportError(
                f"Import row {index} is missing internal Focal_Organism; focal-organism scope cannot be verified."
            )
        sid = _clean(row.get("Study_ID"))
        tid = _clean(row.get("Treatment_ID"))
        if not sid or not tid:
            raise WorkbookImportError(f"Import row {index} needs Study_ID and Treatment_ID.")
        study_ids.add(sid)
        treatment_ids.add(tid)
        prepared.append([_excel_value(row.get(column)) for column in EXCEL_COLUMNS])

    if len(study_ids) != 1:
        raise WorkbookImportError("One import call may contain rows for exactly one Study_ID.")
    if len(treatment_ids) != len(rows):
        raise WorkbookImportError("Duplicate Treatment_ID values occur within the import batch.")

    target_study_id = next(iter(study_ids))
    snapshot = load_workbook_snapshot(workbook_path)
    if target_study_id not in snapshot["study_ids"]:
        raise WorkbookImportError(f"Study_ID {target_study_id} is not present in Studies sheet.")
    catalog_record = next(
        (record for record in snapshot["catalog"] if record["study_id"] == target_study_id),
        None,
    )
    if catalog_record is None:
        raise WorkbookImportError(f"Study_ID {target_study_id} has no readable Studies catalog record.")
    for index, row in enumerate(rows, start=1):
        if _clean(row.get("Species")) != _clean(catalog_record.get("species")):
            raise WorkbookImportError(
                f"Import row {index} Species differs from Studies catalog; exact catalog value must take priority."
            )
        if _clean(row.get("Life_Stage")) != _clean(catalog_record.get("life_stage")):
            raise WorkbookImportError(
                f"Import row {index} Life_Stage differs from Studies catalog; exact catalog value must take priority."
            )
        # Focal_Organism is an internal Gemini-derived audit field, not a
        # replacement for catalog metadata. Do not compare it with Studies.
    if target_study_id in snapshot["existing_study_ids"]:
        raise WorkbookImportError(
            f"Study_ID {target_study_id} already has Exposure_Groups rows; duplicate study import was blocked."
        )
    duplicates = sorted(snapshot["existing_treatment_ids"].intersection(treatment_ids))
    if duplicates:
        raise WorkbookImportError("Treatment_ID already exists: " + ", ".join(duplicates))

    actual_backup = backup_path
    if create_backup and actual_backup is None:
        actual_backup = create_workbook_backup(workbook_path)
    if actual_backup is not None and not Path(actual_backup).is_file():
        raise WorkbookImportError(f"Requested workbook backup does not exist: {actual_backup}")

    first_row = snapshot["last_exposure_row"] + 1
    last_row = first_row + len(prepared) - 1
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{workbook_path.stem}_", suffix=".tmp.xlsx", dir=str(workbook_path.parent)
    )
    os.close(fd)
    temp_path = Path(tmp_name)
    try:
        _append_ooxml_rows(
            workbook_path,
            temp_path,
            prepared,
            first_row,
            template_row=max(2, snapshot["last_exposure_row"]),
        )
        with ZipFile(workbook_path, "r") as original_zip, ZipFile(temp_path, "r") as check_zip:
            bad_file = check_zip.testzip()
            if bad_file:
                raise WorkbookImportError(f"Post-write XLSX package integrity failed at {bad_file}.")
            if set(original_zip.namelist()) != set(check_zip.namelist()):
                raise WorkbookImportError("The temporary XLSX package changed the set of workbook parts.")
            protected_parts = [
                name for name in original_zip.namelist()
                if name.startswith("customXml/") or name in {"xl/connections.xml", "xl/calcChain.xml"}
            ]
            for part_name in protected_parts:
                if original_zip.read(part_name) != check_zip.read(part_name):
                    raise WorkbookImportError(f"Protected workbook component changed unexpectedly: {part_name}")

        # Verify the temporary workbook fully before atomically replacing the master.
        after = load_workbook_snapshot(temp_path)
        if target_study_id not in after["existing_study_ids"]:
            raise WorkbookImportError("Pre-commit verification could not find the imported Study_ID.")
        if not treatment_ids.issubset(after["existing_treatment_ids"]):
            raise WorkbookImportError("Pre-commit verification could not find all imported Treatment_ID values.")
        if after["exposure_row_count"] != snapshot["exposure_row_count"] + len(prepared):
            raise WorkbookImportError("Pre-commit verification found an unexpected Exposure_Groups row count.")

        os.replace(temp_path, workbook_path)
        temp_path = None
        return {
            "status": "IMPORTED",
            "study_id": target_study_id,
            "rows_added": len(prepared),
            "first_row": first_row,
            "last_row": last_row,
            "total_exposure_rows": after["exposure_row_count"],
            "backup_path": str(actual_backup) if actual_backup else None,
        }
    except PermissionError as exc:
        raise WorkbookImportError(
            "Could not replace the master workbook. Close it in Excel and rerun the batch; "
            "the import was not committed."
        ) from exc
    except WorkbookImportError:
        raise
    except Exception as exc:
        raise WorkbookImportError(f"Safe Excel import failed: {type(exc).__name__}: {exc}") from exc
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
