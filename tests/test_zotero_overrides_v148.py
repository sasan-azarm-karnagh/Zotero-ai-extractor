from __future__ import annotations

import json

from core.zotero_overrides import (
    load_zotero_parent_overrides,
    resolve_zotero_parent,
    validate_expected_attachment,
)


def _study():
    return {
        "study_id": "S0036",
        "doi": "10.1016/j.chemosphere.2024.141643",
        "title": "Alteration of shoaling behavior and dysbiosis in the gut of medaka (Oryzias latipes) exposed to 2-μm polystyrene microplastics",
    }


def _parent(title=None, doi=None):
    return {
        "key": "BJHAUS7I",
        "data": {
            "key": "BJHAUS7I",
            "itemType": "journalArticle",
            "title": title or _study()["title"],
            "DOI": doi or _study()["doi"],
        },
    }


def test_local_zotero_override_resolves_ambiguous_doi_without_fuzzy_guess(tmp_path):
    path = tmp_path / "overrides.json"
    path.write_text(json.dumps({
        "overrides": {
            "S0036": {
                "parent_key": "BJHAUS7I",
                "expected_attachment_key": "CIALTCYJ",
                "doi": _study()["doi"],
                "title": _study()["title"],
            }
        }
    }), encoding="utf-8")
    overrides = load_zotero_parent_overrides(path)
    selected, reason, override = resolve_zotero_parent(
        _study(), {}, {}, {"BJHAUS7I": _parent()}, overrides
    )
    assert selected is not None
    assert selected["key"] == "BJHAUS7I"
    assert "validated local" in reason
    assert override["expected_attachment_key"] == "CIALTCYJ"


def test_zotero_override_blocks_wrong_doi(tmp_path):
    path = tmp_path / "overrides.json"
    path.write_text(json.dumps({
        "overrides": {
            "S0036": {
                "parent_key": "BJHAUS7I",
                "doi": "10.1000/wrong",
                "title": _study()["title"],
            }
        }
    }), encoding="utf-8")
    selected, reason, _ = resolve_zotero_parent(
        _study(), {}, {}, {"BJHAUS7I": _parent()}, load_zotero_parent_overrides(path)
    )
    assert selected is None
    assert "does not match the DOI in the Studies catalog" in reason


def test_zotero_override_blocks_wrong_title(tmp_path):
    path = tmp_path / "overrides.json"
    path.write_text(json.dumps({
        "overrides": {
            "S0036": {
                "parent_key": "BJHAUS7I",
                "doi": _study()["doi"],
                "title": "Different article title",
            }
        }
    }), encoding="utf-8")
    selected, reason, _ = resolve_zotero_parent(
        _study(), {}, {}, {"BJHAUS7I": _parent()}, load_zotero_parent_overrides(path)
    )
    assert selected is None
    assert "does not match the title in the Studies catalog" in reason


def test_expected_attachment_key_is_enforced():
    override = {"expected_attachment_key": "CIALTCYJ"}
    assert validate_expected_attachment(override, "CIALTCYJ") == (True, "")
    ok, reason = validate_expected_attachment(override, "OTHERKEY")
    assert not ok
    assert "expected PDF attachment CIALTCYJ" in reason


def test_no_override_keeps_existing_strict_matcher(monkeypatch):
    study = _study()
    # With no explicit override, use the strict unique matcher unchanged.
    parent = _parent()
    doi_index = {study["doi"]: [parent]}
    selected, reason, override = resolve_zotero_parent(
        study, doi_index, {}, {"BJHAUS7I": parent}, {}
    )
    assert selected is parent
    assert override is None
    assert "unique" in reason.lower() or "exact" in reason.lower()


def test_override_must_match_studies_catalog_doi():
    study = _study()
    override = {
        "S0036": {
            "parent_key": "BJHAUS7I",
            "doi": "10.1000/different-doi",
            "title": study["title"],
        }
    }
    selected, reason, _ = resolve_zotero_parent(
        study, {}, {}, {"BJHAUS7I": _parent(doi="10.1000/different-doi")}, override
    )
    assert selected is None
    assert "does not match the DOI in the Studies catalog" in reason


def test_override_must_match_studies_catalog_title():
    study = _study()
    override = {
        "S0036": {
            "parent_key": "BJHAUS7I",
            "doi": study["doi"],
            "title": "Another title",
        }
    }
    selected, reason, _ = resolve_zotero_parent(
        study, {}, {}, {"BJHAUS7I": _parent(title="Another title")}, override
    )
    assert selected is None
    assert "does not match the title in the Studies catalog" in reason
