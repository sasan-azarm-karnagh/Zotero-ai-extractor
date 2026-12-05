"""Map a Zotero article to the user's Studies sheet catalog."""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any


def normalize_doi(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi\s*:\s*", "", text)
    return text.rstrip(" .;,]")


def normalize_title(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def load_catalog(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(
            f"Study catalog was not found: {path}. Keep data/study_catalog.json in the project."
        )
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read study catalog: {exc}") from exc
    if not isinstance(records, list):
        raise ValueError("Study catalog must contain a JSON list.")
    return records


def match_study(
    title: str,
    doi: str,
    catalog: list[dict[str, Any]],
) -> tuple[str | None, str]:
    """Return (Study_ID, match_reason); never guesses using fuzzy matching."""
    normalized_doi = normalize_doi(doi)
    if normalized_doi:
        doi_matches = [
            row for row in catalog
            if normalize_doi(row.get("doi", "")) == normalized_doi
        ]
        if len(doi_matches) == 1:
            return str(doi_matches[0]["study_id"]), "DOI"
        if len(doi_matches) > 1:
            return None, "ambiguous DOI match"

    normalized = normalize_title(title)
    title_matches = [
        row for row in catalog
        if normalize_title(row.get("title", "")) == normalized and normalized
    ]
    if len(title_matches) == 1:
        return str(title_matches[0]["study_id"]), "exact title"
    if len(title_matches) > 1:
        return None, "ambiguous exact-title match"
    return None, "no exact DOI or title match"
