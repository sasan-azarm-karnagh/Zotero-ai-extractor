"""Find a PDF child attachment in Zotero and extract its text by page."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from config import (
    ZOTERO_BASE_URL,
    ZOTERO_REQUEST_TIMEOUT,
    ZOTERO_USER_ID,
    PROJECT_ROOT,
)
from core.pdf_extractor import extract_pdf_to_text
from core.zotero_connector import ZoteroConnectionError, ZoteroLocalClient


def get_data(item: dict) -> dict:
    data = item.get("data", {})
    return data if isinstance(data, dict) else {}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract page-separated text from a PDF attached to a Zotero item."
    )
    parser.add_argument(
        "parent_key",
        help="Zotero key of the parent journal article (e.g. RYS5PXGX).",
    )
    args = parser.parse_args()

    client = ZoteroLocalClient(
        base_url=ZOTERO_BASE_URL,
        user_id=ZOTERO_USER_ID,
        timeout=ZOTERO_REQUEST_TIMEOUT,
    )

    print("Zotero AI Extractor — PDF text extraction")
    print(f"API: {ZOTERO_BASE_URL}")
    print("Mode: READ ONLY\n")

    try:
        parent = client.get_item(args.parent_key)
        title = client.item_title(parent)
        print(f"Article: {title}")
        print(f"Parent key: {args.parent_key}\n")

        children = client.get_children(args.parent_key)
        pdf_attachments = []
        for child in children:
            data = get_data(child)
            filename = str(data.get("filename") or "")
            content_type = str(data.get("contentType") or "").lower()
            if data.get("itemType") == "attachment" and (
                content_type == "application/pdf" or filename.lower().endswith(".pdf")
            ):
                pdf_attachments.append(child)

        if not pdf_attachments:
            print("NO PDF ATTACHMENT FOUND")
            print("No PDF child attachment was found under this Zotero item.")
            print("Check that the PDF is attached to this article in Zotero.")
            return 2

        print(f"PDF attachments found: {len(pdf_attachments)}")
        for index, child in enumerate(pdf_attachments, start=1):
            data = get_data(child)
            print(
                f"{index}. {data.get('filename') or data.get('title') or 'PDF'} "
                f"(attachment key: {data.get('key') or child.get('key', 'unknown')})"
            )

        selected = pdf_attachments[0]
        if len(pdf_attachments) > 1:
            while True:
                choice = input(
                    f"\nChoose the PDF to extract [1-{len(pdf_attachments)}]: "
                ).strip()
                if choice.isdigit() and 1 <= int(choice) <= len(pdf_attachments):
                    selected = pdf_attachments[int(choice) - 1]
                    break
                print("Please enter one of the listed numbers.")

        selected_data = get_data(selected)
        attachment_key = str(selected_data.get("key") or selected.get("key") or "")
        if not attachment_key:
            raise ZoteroConnectionError("The selected attachment has no Zotero key.")

        pdf_path = client.get_attachment_path(attachment_key)
        print(f"\nSource PDF: {pdf_path.name}")
        print("Extracting text page by page ...")

        output_dir = PROJECT_ROOT / "data" / "extracted_text"
        result = extract_pdf_to_text(
            pdf_path=pdf_path,
            output_dir=output_dir,
            attachment_key=attachment_key,
            article_title=title,
        )

        print("\nPDF TEXT EXTRACTION SUCCESSFUL")
        print(f"Pages: {result.page_count}")
        print(f"Pages containing text: {result.pages_with_text}")
        print(f"Extracted characters: {result.extracted_characters:,}")
        print(f"Text file: {result.output_path}")
        if result.likely_scanned:
            print(
                "\nWARNING: Very little selectable text was found. "
                "This PDF may be scanned; OCR has not been implemented yet."
            )
        print("\nThe Zotero library and source PDF were not modified.")
        return 0

    except (ZoteroConnectionError, FileNotFoundError, ValueError) as exc:
        print("PDF TEXT EXTRACTION FAILED")
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled by user. No Zotero changes were made.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
