from __future__ import annotations
import argparse
from typing import Any
from config import ZOTERO_BASE_URL, ZOTERO_USER_ID, ZOTERO_REQUEST_TIMEOUT
from core.zotero_connector import ZoteroLocalClient
from core.study_mapper import normalize_doi, normalize_title


def _data(item: dict[str, Any]) -> dict[str, Any]:
    return item.get("data") if isinstance(item.get("data"), dict) else {}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only inspection of duplicate Zotero parent records for one DOI.")
    parser.add_argument("--doi", default="10.1016/j.chemosphere.2024.141643")
    parser.add_argument("--title", default="Alteration of shoaling behavior and dysbiosis in the gut of medaka (Oryzias latipes) exposed to 2-μm polystyrene microplastics")
    parser.add_argument("--timeout", type=float, default=max(30.0, ZOTERO_REQUEST_TIMEOUT))
    args = parser.parse_args()
    target_doi = normalize_doi(args.doi)
    target_title = normalize_title(args.title)
    client = ZoteroLocalClient(ZOTERO_BASE_URL, ZOTERO_USER_ID, args.timeout)
    print("Zotero DOI duplicate inspection — READ ONLY")
    print("DOI:", args.doi)
    print("Target title:", args.title)
    # Zotero's Local API itemType filter accepts one type per request.
    # Query each supported parent type separately, then de-duplicate by Zotero key.
    items_by_key: dict[str, dict[str, Any]] = {}
    for item_type in ("journalArticle", "preprint", "conferencePaper"):
        for item in client.get_all_items(limit=100, item_type=item_type):
            key = str(_data(item).get("key") or item.get("key") or "")
            if key:
                items_by_key[key] = item
    items = list(items_by_key.values())
    matches = [item for item in items if normalize_doi(_data(item).get("DOI") or _data(item).get("doi") or "") == target_doi]
    print(f"Bibliographic parent records scanned: {len(items)}")
    print(f"Exact DOI matches: {len(matches)}")
    for i, item in enumerate(matches, 1):
        d = _data(item)
        key = str(d.get("key") or item.get("key") or "")
        title = str(d.get("title") or "")
        creators = d.get("creators") or []
        author = "; ".join(" ".join(x for x in [c.get("firstName", ""), c.get("lastName", "")] if x).strip() or c.get("name", "") for c in creators[:6])
        print(f"\nMATCH {i}")
        print("key:", key)
        print("title:", title)
        print("exact title match:", normalize_title(title) == target_title)
        for label, field in [("itemType","itemType"),("DOI","DOI"),("date","date"),("publicationTitle","publicationTitle"),("volume","volume"),("issue","issue"),("pages","pages"),("url","url")]:
            print(f"{label}:", d.get(field, ""))
        print("creators:", author)
        try:
            children = client.get_children(key)
        except Exception as exc:
            print("children lookup error:", str(exc))
            continue
        pdfs = []
        for child in children:
            cd = _data(child)
            if cd.get("itemType") == "attachment" and ("pdf" in str(cd.get("contentType", "")).lower() or str(cd.get("filename", "")).lower().endswith(".pdf")):
                pdfs.append(cd)
        print("PDF attachment count:", len(pdfs))
        for pdf in pdfs:
            print("  attachment key:", pdf.get("key", ""))
            print("  filename:", pdf.get("filename", "") or pdf.get("title", ""))
            print("  linkMode:", pdf.get("linkMode", ""))
            print("  contentType:", pdf.get("contentType", ""))
            try:
                path = client.get_attachment_path(str(pdf.get("key") or ""))
                print("  local file available:", path.is_file())
            except Exception as exc:
                print("  local file available: NO (", str(exc), ")")
    if len(matches) == 0:
        print("No exact DOI match was found; inspect Study catalog DOI and Zotero record fields.")
    elif len(matches) == 1:
        print("Unique DOI match found; batch matcher should be able to proceed after refresh.")
    else:
        print("Multiple DOI parents remain. Do not delete or merge anything automatically; select the record only after comparing keys, titles, metadata, and PDFs.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
