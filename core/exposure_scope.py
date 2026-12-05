"""In-vivo-only scope filter for Exposure_Groups.

Exposure_Model is an internal extraction/audit field. It is never written to the
16-column Exposure_Groups worksheet. Explicit In-vivo candidates are retained even when quote/page evidence needs
human review; those failures are flagged in Notes. Ex vivo, in vitro and in silico
groups are excluded. Unclear scope labels remain unresolved and require human review.
"""
from __future__ import annotations

import re
from typing import Any

from core.extraction_validator import (
    ELLIPSIS_MARKERS,
    _hyphenless_for_linewrap,
    _normalize_for_match,
    split_pages,
)

SCOPE_POLICY = "IN_VIVO_ONLY_FISH_ONLY"
SCOPE_POLICY_VERSION = "1.3"

_SCOPE_ALIASES = {
    "in vivo": "In vivo",
    "in-vivo": "In vivo",
    "invivo": "In vivo",
    "whole organism": "In vivo",
    "whole-animal": "In vivo",
    "whole animal": "In vivo",
    "ex vivo": "Ex vivo",
    "ex-vivo": "Ex vivo",
    "exvivo": "Ex vivo",
    "in vitro": "In vitro",
    "in-vitro": "In vitro",
    "invitro": "In vitro",
    "cell culture": "In vitro",
    "cell-culture": "In vitro",
    "in silico": "In silico",
    "in-silico": "In silico",
    "insilico": "In silico",
    "unclear": "Unclear",
    "nr": "Unclear",
    "not reported": "Unclear",
}

OUT_OF_SCOPE_MODELS = {"Ex vivo", "In vitro", "In silico"}
ALLOWED_MODELS = {"In vivo", *OUT_OF_SCOPE_MODELS, "Unclear"}


def normalize_exposure_model(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip().casefold())
    return _SCOPE_ALIASES.get(text, "Unclear")


def _scope_evidence_status(group: dict[str, Any], pages: dict[int, str]) -> tuple[bool, list[str], list[dict[str, Any]]]:
    evidence = group.get("evidence", [])
    if not isinstance(evidence, list):
        return False, ["Evidence is not a list."], []

    items = [
        item for item in evidence
        if isinstance(item, dict) and str(item.get("field", "")).strip() == "Exposure_Model"
    ]
    if not items:
        return False, ["Exposure_Model has no page-specific evidence."], []

    problems: list[str] = []
    normalized_evidence: list[dict[str, Any]] = []
    for item in items:
        quote = str(item.get("quote", "")).strip()
        if not quote:
            problems.append("Exposure_Model evidence quote is empty.")
            continue
        if any(marker in quote for marker in ELLIPSIS_MARKERS):
            problems.append("Exposure_Model evidence contains an ellipsis; use a contiguous quote.")
            continue
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            problems.append(f"Exposure_Model evidence page is invalid: {item.get('page')!r}.")
            continue
        page_text = pages.get(page_number)
        if page_text is None:
            problems.append(f"Exposure_Model evidence page {page_number} does not exist.")
            continue
        normalized_quote = _normalize_for_match(quote)
        located = normalized_quote in _normalize_for_match(page_text)
        if not located:
            located = _hyphenless_for_linewrap(quote) in _hyphenless_for_linewrap(page_text)
        if not located:
            problems.append(
                f"Exposure_Model quote was not found on cited page {page_number}."
            )
            continue
        normalized_evidence.append({"quote": quote, "page": page_number})

    return not problems and bool(normalized_evidence), problems, normalized_evidence


def filter_in_vivo_groups(
    groups: list[dict[str, Any]],
    article_text: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Retain explicit In-vivo candidates and report quote evidence for review."""
    pages = split_pages(article_text)
    included: list[dict[str, Any]] = []
    included_indices: list[int] = []
    excluded: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    review_required_groups: list[dict[str, Any]] = []

    for index, group in enumerate(groups, start=1):
        if not isinstance(group, dict):
            unresolved.append({
                "group_index": index,
                "exposure_model": "Unclear",
                "issues": ["Group is not a JSON object."],
            })
            continue

        model_value = str(group.get("Exposure_Model", "") or "").strip()
        model = normalize_exposure_model(model_value)
        evidence_ok, evidence_issues, evidence = _scope_evidence_status(group, pages)
        focal_ok, focal_issues = _focal_organism_evidence_ok(group, pages)
        review_evidence_issues = [*evidence_issues, *focal_issues]
        base = {
            "group_index": index,
            "treatment_id": str(group.get("Treatment_ID", "") or "").strip(),
            "exposure_model": model,
            "focal_organism": str(group.get("Focal_Organism", "") or "").strip(),
            "exposure_route": str(group.get("Exposure_Route", "") or "").strip(),
            "scope_evidence": evidence,
        }

        if model == "Unclear":
            unresolved.append({
                **base,
                "issues": [f"Exposure_Model is missing, unclear, or unsupported ({model_value!r}).", *evidence_issues],
            })
            continue

        if model == "In vivo":
            included.append(group)
            included_indices.append(index)
            if review_evidence_issues:
                review_required_groups.append({**base, "issues": review_evidence_issues})
        else:
            excluded.append({
                **base,
                "reason": f"Excluded by the In vivo-only review scope ({model}).",
            })

    report_issues: list[str] = []
    if not groups:
        # An empty extraction is not evidence that an article is out of scope.
        # Do not silently classify a model omission as a confirmed exclusion.
        overall_status = "REVIEW_REQUIRED"
        report_issues.append(
            "No candidate exposure groups were returned; the workflow cannot distinguish "
            "a true absence of particle exposure from an extraction omission."
        )
    elif unresolved:
        overall_status = "REVIEW_REQUIRED"
    elif included:
        overall_status = "PASS"
    else:
        overall_status = "OUT_OF_SCOPE"

    report = {
        "policy": SCOPE_POLICY,
        "policy_version": SCOPE_POLICY_VERSION,
        "overall_status": overall_status,
        "input_group_count": len(groups),
        "in_vivo_group_count": len(included),
        "excluded_out_of_scope_group_count": len(excluded),
        "unresolved_group_count": len(unresolved),
        "issues": report_issues,
        "included_group_indices": included_indices,
        "excluded_groups": excluded,
        "unresolved_groups": unresolved,
        "review_required_groups": review_required_groups,
        "note": (
            "Groups explicitly classified as In vivo are retained even when quote/page validation needs human review. "
            "Those evidence issues are flagged in Notes. Ex vivo, in vitro and in silico groups are excluded; "
            "unclear or unsupported Exposure_Model classifications remain unresolved."
        ),
    }
    return included, report



def _normalize_species_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _focal_organism_evidence_ok(group: dict[str, Any], pages: dict[int, str]) -> tuple[bool, list[str]]:
    items = [
        item for item in (group.get("evidence") or [])
        if isinstance(item, dict) and str(item.get("field", "")).strip() == "Focal_Organism"
    ]
    if not items:
        return False, ["Focal_Organism has no page-specific evidence."]
    valid = False
    issues: list[str] = []
    for item in items:
        quote = str(item.get("quote", "")).strip()
        if not quote or any(marker in quote for marker in ELLIPSIS_MARKERS):
            issues.append("Focal_Organism evidence is empty or contains an ellipsis.")
            continue
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            issues.append(f"Focal_Organism evidence page is invalid: {item.get('page')!r}.")
            continue
        page_text = pages.get(page_number)
        if page_text is None:
            issues.append(f"Focal_Organism evidence page {page_number} does not exist.")
            continue
        located = _normalize_for_match(quote) in _normalize_for_match(page_text)
        if not located:
            located = _hyphenless_for_linewrap(quote) in _hyphenless_for_linewrap(page_text)
        if located:
            valid = True
        else:
            issues.append(f"Focal_Organism quote was not found on cited page {page_number}.")
    # Fail closed: one valid quote must not conceal an additional invalid citation.
    return bool(items) and not issues and valid, issues


def filter_catalog_species_groups(
    groups: list[dict[str, Any]],
    article_text: str,
    catalog_species: str,
    catalog_common_names: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Retain evidenced in-vivo fish groups without comparing to Studies labels.

    Studies.Species/Common_Name are authoritative export metadata. They are not
    used to accept/reject Gemini's Focal_Organism. Scope is determined only by
    the article evidence and the independently classified Fish/Non-fish status.
    """
    pages = split_pages(article_text)
    included: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []

    for index, group in enumerate(groups, start=1):
        focal = _normalize_species_name(group.get("Focal_Organism", ""))
        fish_class = str(group.get("Focal_Organism_Class", "Unclear") or "Unclear").strip().casefold()
        evidence_ok, evidence_issues = _focal_organism_evidence_ok(group, pages)
        base = {
            "group_index": index,
            "treatment_id": str(group.get("Treatment_ID", "") or ""),
            "focal_organism": str(group.get("Focal_Organism", "") or ""),
            "focal_organism_class": str(group.get("Focal_Organism_Class", "Unclear") or "Unclear"),
        }
        if not focal or focal in {"nr", "unclear", "not reported"}:
            unresolved.append({**base, "issues": ["Focal_Organism is missing or unclear.", *evidence_issues]})
            continue
        if fish_class in {"non-fish", "nonfish", "not fish"}:
            excluded.append({
                **base,
                "reason": "The focal exposed organism is taxonomically non-fish; excluded from this fish-only review.",
                "evidence_located": True,
            })
            continue
        if fish_class != "fish":
            unresolved.append({
                **base,
                "issues": ["Focal_Organism_Class must be Fish or Non-fish; uncertain taxonomy requires human review."],
            })
            continue
        included.append(group)

    if unresolved:
        status = "REVIEW_REQUIRED"
    elif included:
        status = "PASS"
    elif excluded:
        status = "OUT_OF_SCOPE"
    else:
        status = "REVIEW_REQUIRED"

    return included, {
        "policy": "IN_VIVO_FISH_ONLY_EXCEL_METADATA_AUTHORITATIVE",
        "policy_version": "1.4",
        "overall_status": status,
        "catalog_species": str(catalog_species or "NR"),
        "catalog_common_names": str(catalog_common_names or "NR"),
        "catalog_species_used_for_focal_matching": False,
        "input_in_vivo_group_count": len(groups),
        "retained_fish_group_count": len(included),
        "excluded_non_fish_group_count": len(excluded),
        "excluded_non_target_species_group_count": len(excluded),
        "unresolved_group_count": len(unresolved),
        "excluded_groups": excluded,
        "unresolved_groups": unresolved,
        "note": "Studies Species/Common_Name are authoritative export metadata and are never compared with Gemini Focal_Organism. Non-fish focal organisms remain excluded by the fish-only scope policy.",
    }

