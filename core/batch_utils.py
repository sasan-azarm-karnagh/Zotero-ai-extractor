"""Utilities shared by the unattended extraction queue."""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from core.study_mapper import normalize_doi, normalize_title

BATCH_RULES_VERSION = "1.4.9"


def build_zotero_indexes(items: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    doi_index: dict[str, list[dict[str, Any]]] = {}
    title_index: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        if data.get("itemType") not in {"journalArticle", "preprint", "conferencePaper"}:
            continue
        doi = normalize_doi(data.get("DOI") or data.get("doi") or "")
        title = normalize_title(data.get("title") or "")
        if doi:
            doi_index.setdefault(doi, []).append(item)
        if title:
            title_index.setdefault(title, []).append(item)
    return doi_index, title_index


def match_zotero_parent(
    study: dict[str, str],
    doi_index: dict[str, list[dict[str, Any]]],
    title_index: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, Any] | None, str]:
    """Return only unique exact DOI/title matches; do not fuzzy-guess identity."""
    doi = normalize_doi(study.get("doi", ""))
    title = normalize_title(study.get("title", ""))
    if doi:
        matches = doi_index.get(doi, [])
        if len(matches) == 1:
            return matches[0], "exact DOI"
        if len(matches) > 1:
            title_matches = [
                item for item in matches
                if normalize_title((item.get("data") or {}).get("title", "")) == title
            ]
            if len(title_matches) == 1:
                return title_matches[0], "exact DOI + title disambiguation"
            return None, f"ambiguous Zotero DOI match ({len(matches)} items)"

    title_matches = title_index.get(title, []) if title else []
    if len(title_matches) == 1:
        return title_matches[0], "exact title"
    if len(title_matches) > 1:
        return None, f"ambiguous exact-title match ({len(title_matches)} items)"
    return None, "no exact DOI or title match in Zotero"


def choose_primary_pdf(parent_title: str, pdfs: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    """Conservatively select a unique main-article PDF; ambiguous cases go to review."""
    if not pdfs:
        return None, "No PDF attachment found."

    def filename(item: dict[str, Any]) -> str:
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        return str(data.get("filename") or data.get("title") or "").strip()

    excluded_terms = (
        "supplement", "supporting information", "graphical abstract", "cover letter",
        "highlights", "correction", "corrigendum", "response to reviewers", "reviewer",
    )
    primary = [
        item for item in pdfs
        if not any(term in filename(item).casefold() for term in excluded_terms)
    ]
    if not primary:
        return None, "All PDF attachments appear to be supplementary or non-primary files."
    if len(primary) == 1:
        reason = "single primary PDF attachment" if len(pdfs) == 1 else "unique non-supplementary PDF attachment"
        return primary[0], reason
    title_tokens = {
        token for token in re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", parent_title).casefold())
        if len(token) > 3 and token not in {"with", "from", "into", "effects", "effect", "study"}
    }
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in primary:
        name = filename(item).casefold()
        name_tokens = set(re.findall(r"[a-z0-9]+", name))
        overlap = len(title_tokens & name_tokens) / max(1, len(title_tokens))
        ratio = SequenceMatcher(None, normalize_title(parent_title), normalize_title(name)).ratio()
        scored.append((max(overlap, ratio), item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if scored and scored[0][0] >= 0.65:
        if len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.12:
            return scored[0][1], f"unique title-matched PDF (score={scored[0][0]:.2f})"
    return None, f"Multiple ambiguous PDF attachments ({len(pdfs)}); manual selection is required."


def make_treatment_ids(study_id: str, groups: list[dict[str, Any]]) -> None:
    for index, group in enumerate(groups, start=1):
        group["Study_ID"] = study_id
        group["Treatment_ID"] = f"{study_id}_T{index}"


def validate_group_structure(study_id: str, groups: list[dict[str, Any]]) -> list[str]:
    issues: list[str] = []
    if not groups:
        return ["Gemini returned no exposure groups; automated no-exposure classification is not supported."]
    seen_signatures: set[tuple[str, ...]] = set()
    for index, group in enumerate(groups, start=1):
        tid = str(group.get("Treatment_ID", "")).strip()
        if tid != f"{study_id}_T{index}":
            issues.append(f"Group {index}: Treatment_ID is missing or non-sequential ({tid!r}).")
        if str(group.get("Study_ID", "")).strip() != study_id:
            issues.append(f"Group {index}: Study_ID does not match the workbook record.")
        required_fields = (
            "Species", "Life_Stage", "Focal_Organism", "Focal_Organism_Class", "Exposure_Route", "Polymer_Type",
            "Particle_Size_Value", "Particle_Size_Unit", "Particle_Shape",
            "Concentration_Value", "Concentration_Unit", "Exposure_Duration_Value",
            "Exposure_Duration_Unit", "Co_Exposure", "Co_Exposure_Details", "Notes",
            "Exposure_Model",
        )
        for field in required_fields:
            if field not in group:
                issues.append(f"Group {index}: required field {field} is missing.")
            elif field != "Notes" and not str(group.get(field, "")).strip():
                issues.append(f"Group {index}: {field} is blank; use NR if the article does not report it.")

        focal_class = str(group.get("Focal_Organism_Class", "Unclear")).strip()
        if focal_class not in {"Fish", "Non-fish", "Unclear"}:
            issues.append(f"Group {index}: Focal_Organism_Class must be Fish, Non-fish, or Unclear.")
        if focal_class != "Fish":
            issues.append(f"Group {index}: only Fish focal organisms may proceed to Exposure_Groups validation.")

        exposure_model = str(group.get("Exposure_Model", "")).strip().casefold()
        if exposure_model != "in vivo":
            issues.append(
                f"Group {index}: only Exposure_Model='In vivo' groups may be validated for Exposure_Groups import."
            )
        polymer = str(group.get("Polymer_Type", "")).strip()
        particle_variant_terms = (
            "pristine", "aged", "photoaged", "photo-aged",
            "weathered", "uv-aged", "coated", "surface-modified",
            "functionalized", "functionalised",
        )
        variant_label = next(
            (term for term in particle_variant_terms
             if re.search(rf"\b{re.escape(term)}\b", polymer, flags=re.IGNORECASE)),
            None,
        )
        if variant_label:
            issues.append(
                f"Group {index}: Polymer_Type must contain the base polymer only; "
                f"record the particle state/variant ({variant_label}) in Notes with direct evidence."
            )

        particle_shape = str(group.get("Particle_Shape", "")).strip().casefold()
        if particle_shape in {"amorphous", "crystalline", "semi-crystalline", "semicrystalline"}:
            issues.append(
                f"Group {index}: Particle_Shape={particle_shape!r} describes material structure/crystallinity, "
                "not a geometric particle shape; use NR unless the article separately reports geometry."
            )

        co = str(group.get("Co_Exposure", "")).strip().upper()
        details = str(group.get("Co_Exposure_Details", "")).strip()
        if co not in {"YES", "NO", "NR"}:
            issues.append(f"Group {index}: Co_Exposure must be YES, NO, or NR (received {co!r}).")
        if co == "YES" and (not details or details.upper() == "NR"):
            issues.append(f"Group {index}: Co_Exposure=YES but Co_Exposure_Details is missing/NR.")
        if co in {"NO", "NR"} and details and details.upper() != "NR":
            issues.append(f"Group {index}: Co_Exposure={co} conflicts with non-empty Co_Exposure_Details.")

        signature_fields = (
            # Notes and Particle_Shape are part of treatment identity when a
            # design compares pristine/aged or otherwise modified particle variants.
            "Exposure_Route", "Polymer_Type", "Particle_Size_Value", "Particle_Size_Unit",
            "Particle_Shape", "Concentration_Value", "Concentration_Unit",
            "Exposure_Duration_Value", "Exposure_Duration_Unit", "Co_Exposure",
            "Co_Exposure_Details", "Notes", "Focal_Organism", "Focal_Organism_Class",
        )
        signature = tuple(str(group.get(field, "")).strip().casefold() for field in signature_fields)
        if signature in seen_signatures:
            issues.append(f"Group {index}: duplicate exposure-condition signature within the same study.")
        seen_signatures.add(signature)
    return issues


def apply_studies_catalog_metadata(study: dict[str, Any], groups: list[dict[str, Any]]) -> None:
    """Copy Species and Life_Stage verbatim from the Studies catalog to every group.

    These two Exposure_Groups columns are catalog-derived, not article/Gemini-derived.
    Blank catalog cells are represented as NR to preserve the workbook codebook.
    Any values supplied by a model or stale draft are deliberately overwritten.
    """
    species = str(study.get("species") or "").strip() or "NR"
    life_stage = str(study.get("life_stage") or "").strip() or "NR"
    for group in groups:
        group["Species"] = species
        group["Life_Stage"] = life_stage
