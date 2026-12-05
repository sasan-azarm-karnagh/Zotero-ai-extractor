"""Explicit, validated per-study Zotero parent overrides.

Overrides are local project configuration. They do not edit Zotero. A parent
is accepted only when Study_ID, DOI, normalized title, and optional expected
PDF attachment key match exactly. Otherwise the study remains in review.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.study_mapper import normalize_doi, normalize_title

DEFAULT_OVERRIDE_PATH = Path("data") / "zotero_parent_overrides.json"


def load_zotero_parent_overrides(path: Path) -> dict[str, dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"Could not read Zotero parent overrides {path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("overrides", {}), dict):
        raise ValueError("Zotero override file must contain an 'overrides' object.")
    result: dict[str, dict[str, Any]] = {}
    for study_id, item in payload.get("overrides", {}).items():
        sid = str(study_id).strip()
        if not sid or not isinstance(item, dict):
            raise ValueError(f"Invalid Zotero override entry for {study_id!r}.")
        required = ("parent_key", "doi", "title")
        missing = [key for key in required if not str(item.get(key, "")).strip()]
        if missing:
            raise ValueError(f"Zotero override {sid} is missing required fields: {missing}")
        result[sid] = dict(item)
    return result


def _item_key(item: dict[str, Any]) -> str:
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    return str(data.get("key") or item.get("key") or "").strip()


def resolve_zotero_parent(
    study: dict[str, str],
    doi_index: dict[str, list[dict[str, Any]]],
    title_index: dict[str, list[dict[str, Any]]],
    items_by_key: dict[str, dict[str, Any]],
    overrides: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """Resolve the parent from a validated local override or strict unique match."""
    sid = str(study.get("study_id", "")).strip()
    override = overrides.get(sid)
    if override is None:
        from core.batch_utils import match_zotero_parent
        parent, reason = match_zotero_parent(study, doi_index, title_index)
        return parent, reason, None

    parent_key = str(override.get("parent_key", "")).strip()
    parent = items_by_key.get(parent_key)
    if parent is None:
        return None, f"Configured Zotero parent key {parent_key} for {sid} was not found in the current library.", override

    data = parent.get("data") if isinstance(parent.get("data"), dict) else {}
    expected_doi = normalize_doi(str(override.get("doi", "")))
    actual_doi = normalize_doi(str(data.get("DOI") or data.get("doi") or ""))
    expected_title = normalize_title(str(override.get("title", "")))
    actual_title = normalize_title(str(data.get("title", "")))
    study_doi = normalize_doi(str(study.get("doi", "")))
    study_title = normalize_title(str(study.get("title", "")))
    if not expected_doi or expected_doi != study_doi:
        return None, (
            f"Configured Zotero parent override for {sid} does not match the DOI in the Studies catalog "
            f"(override={override.get('doi')!r}, Studies={study.get('doi')!r})."
        ), override
    if not expected_title or expected_title != study_title:
        return None, (
            f"Configured Zotero parent override for {sid} does not match the title in the Studies catalog."
        ), override
    if not expected_doi or actual_doi != expected_doi:
        return None, (
            f"Configured Zotero parent {parent_key} for {sid} failed DOI verification "
            f"(expected {override.get('doi')!r}, found {data.get('DOI') or data.get('doi')!r})."
        ), override
    if not expected_title or actual_title != expected_title:
        return None, (
            f"Configured Zotero parent {parent_key} for {sid} failed title verification."
        ), override
    accepted_types = {"journalArticle", "preprint", "conferencePaper"}
    if data.get("itemType") not in accepted_types:
        return None, f"Configured Zotero parent {parent_key} has unsupported itemType {data.get('itemType')!r}.", override

    return parent, f"validated local Zotero parent override ({parent_key})", override


def validate_expected_attachment(override: dict[str, Any] | None, attachment_key: str) -> tuple[bool, str]:
    if not override:
        return True, ""
    expected = str(override.get("expected_attachment_key", "")).strip()
    if not expected:
        return True, ""
    actual = str(attachment_key or "").strip()
    if actual != expected:
        return False, (
            f"Configured Zotero parent override expected PDF attachment {expected}, "
            f"but the selected attachment was {actual or 'missing'}."
        )
    return True, ""
