"""Extract exposure groups from one Zotero article using the configured AI provider."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    AI_PROVIDER,
    AI_BASE_URL,
    AI_API_KEY,
    AI_MODEL,
    PROJECT_ROOT,
    WORKBOOK_PATH,
    ZOTERO_BASE_URL,
    ZOTERO_REQUEST_TIMEOUT,
    ZOTERO_USER_ID,
)
from core.batch_utils import apply_studies_catalog_metadata
from core.exposure_extractor import build_extraction_prompt, run_extraction
from core.exposure_schema import EXCEL_COLUMNS
from core.gemini_client import (
    GeminiConfigurationError,
    GeminiGenerationError,
    GeminiJSONClient,
)
from core.pdf_extractor import extract_pdf_to_text
from core.study_mapper import match_study
from core.workbook_manager import load_workbook_snapshot
from core.zotero_connector import ZoteroConnectionError, ZoteroLocalClient


def get_data(item: dict[str, Any]) -> dict[str, Any]:
    data = item.get("data", {})
    return data if isinstance(data, dict) else {}


def list_pdf_attachments(children: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pdfs = []
    for child in children:
        data = get_data(child)
        filename = str(data.get("filename") or "")
        content_type = str(data.get("contentType") or "").lower()
        if data.get("itemType") == "attachment" and (
            content_type == "application/pdf" or filename.lower().endswith(".pdf")
        ):
            pdfs.append(child)
    return pdfs


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return (cleaned or "unassigned")[:40]


def write_outputs(
    result: dict[str, Any],
    validation: dict[str, Any],
    output_stem: str,
    metadata: dict[str, Any],
) -> tuple[Path, Path]:
    output_dir = PROJECT_ROOT / "data" / "extraction_drafts"
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{output_stem}.json"
    csv_path = output_dir / f"{output_stem}.csv"

    payload = {
        "metadata": metadata,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "model_response": result,
        "validation": validation,
        "human_review_required": True,
        "note": (
            "Draft only. Do not merge into the master workbook until every group, "
            "value, page, and evidence quote has been reviewed by a human."
        ),
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_fields = EXCEL_COLUMNS + ["Evidence_JSON", "Validation_Issues", "Review_Status"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        groups = result.get("exposure_groups", [])
        validation_groups = validation.get("groups", [])
        for index, group in enumerate(groups):
            row = {column: group.get(column, "") for column in EXCEL_COLUMNS}
            row["Evidence_JSON"] = json.dumps(group.get("evidence", []), ensure_ascii=False)
            group_validation = validation_groups[index] if index < len(validation_groups) else {}
            row["Validation_Issues"] = " | ".join(group_validation.get("issues", []))
            row["Review_Status"] = group_validation.get("status", "REVIEW_REQUIRED")
            writer.writerow(row)
    return json_path, csv_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract draft Exposure_Groups records from a Zotero article using the configured AI provider."
    )
    parser.add_argument("parent_key", help="Zotero parent item key, e.g. RYS5PXGX")
    parser.add_argument(
        "--study-id",
        help="Override the Study_ID matched from data/study_catalog.json.",
    )
    parser.add_argument(
        "--pdf-index",
        type=int,
        help="Select a PDF attachment by its displayed 1-based number; defaults to the first.",
    )
    args = parser.parse_args()

    print("Zotero AI Extractor — Exposure_Groups extraction")
    print(f"Zotero API: {ZOTERO_BASE_URL}")
    print(f"AI provider: {AI_PROVIDER} | model: {AI_MODEL}")
    print("Mode: READ ONLY; draft outputs only\n")

    if not AI_API_KEY:
        print("AI_API_KEY is missing. Add it to your local .env file.")
        return 2

    zotero = ZoteroLocalClient(
        base_url=ZOTERO_BASE_URL,
        user_id=ZOTERO_USER_ID,
        timeout=ZOTERO_REQUEST_TIMEOUT,
    )

    try:
        parent = zotero.get_item(args.parent_key)
        item_data = get_data(parent)
        title = str(item_data.get("title") or ZoteroLocalClient.item_title(parent))
        doi = str(item_data.get("DOI") or item_data.get("doi") or "").strip()
        workbook_path = WORKBOOK_PATH if WORKBOOK_PATH.is_absolute() else PROJECT_ROOT / WORKBOOK_PATH
        workbook_snapshot = load_workbook_snapshot(workbook_path)
        catalog = workbook_snapshot["catalog"]
        matched_id, match_reason = match_study(title, doi, catalog)
        study_id = args.study_id.strip() if args.study_id else (matched_id or "")
        catalog_record = next(
            (row for row in catalog if str(row.get("study_id", "")).strip() == study_id),
            None,
        ) if study_id else None

        if args.study_id and catalog_record is None:
            print(f"ERROR: Study_ID {study_id!r} is not present in the Studies worksheet.")
            return 2

        print(f"Article: {title}")
        print(f"DOI: {doi or 'not available in Zotero metadata'}")
        print(f"Study_ID: {study_id or 'UNASSIGNED'} ({'manual override' if args.study_id else match_reason})\n")
        if not study_id:
            print("WARNING: Study_ID could not be matched. Extraction can continue, but the draft will need manual linking.\n")

        children = zotero.get_children(args.parent_key)
        pdfs = list_pdf_attachments(children)
        if not pdfs:
            print("NO PDF ATTACHMENT FOUND for this Zotero article.")
            return 2

        print(f"PDF attachments found: {len(pdfs)}")
        for i, child in enumerate(pdfs, start=1):
            data = get_data(child)
            print(f"{i}. {data.get('filename') or data.get('title') or 'PDF'} (key: {data.get('key') or child.get('key')})")

        if args.pdf_index is not None:
            if not 1 <= args.pdf_index <= len(pdfs):
                print(f"ERROR: --pdf-index must be between 1 and {len(pdfs)}.")
                return 2
            selected = pdfs[args.pdf_index - 1]
        elif len(pdfs) == 1:
            selected = pdfs[0]
        else:
            while True:
                choice = input(f"Choose PDF [1-{len(pdfs)}] (default 1): ").strip() or "1"
                if choice.isdigit() and 1 <= int(choice) <= len(pdfs):
                    selected = pdfs[int(choice) - 1]
                    break
                print("Please enter one of the listed numbers.")

        selected_data = get_data(selected)
        attachment_key = str(selected_data.get("key") or selected.get("key") or "")
        pdf_path = zotero.get_attachment_path(attachment_key)
        text_path = PROJECT_ROOT / "data" / "extracted_text"
        pdf_result = extract_pdf_to_text(
            pdf_path=pdf_path,
            output_dir=text_path,
            attachment_key=attachment_key,
            article_title=title,
        )
        article_text = pdf_result.output_path.read_text(encoding="utf-8")
        if pdf_result.likely_scanned:
            print("ERROR: Very little selectable text was found. OCR is not implemented in this version.")
            return 3

        prompt_path = PROJECT_ROOT / "prompts" / "exposure_extraction.txt"
        prompt = build_extraction_prompt(prompt_path, article_text, title, doi, study_id)
        print("\nPDF text ready")
        print(f"Pages: {pdf_result.page_count}; pages with text: {pdf_result.pages_with_text}")
        print(f"Characters sent for extraction: {len(article_text):,}")
        print("Sending article text to Gemini for structured extraction ...")
        print("Retry policy: up to 6 total attempts with exponential backoff for transient server errors.")

        with GeminiJSONClient(AI_API_KEY, AI_MODEL, provider=AI_PROVIDER, base_url=AI_BASE_URL or None) as gemini:
            result, validation = run_extraction(
            gemini,
            prompt,
            article_text,
            study_id,
            target_species=str((catalog_record or {}).get("species") or "NR"),
            target_common_names=str((catalog_record or {}).get("common_name") or "NR"),
        )

        # Species and Life_Stage are never taken from Gemini. Copy them from the
        # matching row in the live Studies worksheet, not from a possibly stale JSON cache.
        apply_studies_catalog_metadata(catalog_record or {}, result.get("all_extracted_groups", []))
        apply_studies_catalog_metadata(catalog_record or {}, result.get("exposure_groups", []))
        scope_report = result.get("exposure_scope_filter", {})
        print(
            "Exposure scope: "
            f"policy={scope_report.get('policy', 'UNKNOWN')} | "
            f"retained_in_vivo={scope_report.get('in_vivo_group_count', len(result.get('exposure_groups', [])))} | "
            f"excluded={scope_report.get('excluded_out_of_scope_group_count', 0)} | "
            f"unresolved={scope_report.get('unresolved_group_count', 0)}"
        )

        stem = f"{safe_name(study_id)}_{safe_name(attachment_key)}_exposure_draft"
        metadata = {
            "zotero_parent_key": args.parent_key,
            "zotero_attachment_key": attachment_key,
            "article_title": title,
            "doi": doi,
            "study_id": study_id,
            "study_id_match_reason": match_reason,
            "exposure_scope_policy": scope_report.get("policy", "IN_VIVO_ONLY"),
            "exposure_scope_report": scope_report,
            "source_pdf_name": pdf_path.name,
            "source_pdf_page_count": pdf_result.page_count,
            "source_text_file": str(pdf_result.output_path.relative_to(PROJECT_ROOT)),
            "gemini_model": AI_MODEL,
            "catalog_metadata_source": "Studies sheet",
            "catalog_metadata_fields": {
                "Species": (catalog_record or {}).get("species") or "NR",
                "Life_Stage": (catalog_record or {}).get("life_stage") or "NR",
            },
        }
        json_path, csv_path = write_outputs(result, validation, stem, metadata)

        print("\nEXTRACTION REQUEST COMPLETED")
        print(f"Exposure groups returned: {validation['group_count']}")
        print(f"Groups with all evidence quotes located: {validation['groups_with_all_quotes_located']}")
        print(f"Quote-location status: {validation['overall_status']}")
        print("Semantic support: not automatically verified; human review remains required.")
        print(f"JSON draft: {json_path}")
        print(f"CSV draft: {csv_path}")
        if validation["issues"]:
            print("\nEvidence/validation issues requiring review:")
            for issue in validation["issues"][:15]:
                group = issue.get("group_index")
                prefix = f"Group {group}: " if group else "General: "
                print(f"- {prefix}{issue['issue']}")
            if len(validation["issues"]) > 15:
                print(f"... and {len(validation['issues']) - 15} additional issue(s). See JSON report.")
        print("\nNo rows were added to or changed in the master Excel workbook.")
        print("Review every draft record and evidence quote before reuse.")
        return 0

    except (ZoteroConnectionError, GeminiConfigurationError, GeminiGenerationError,
            FileNotFoundError, ValueError, OSError) as exc:
        print("EXTRACTION FAILED")
        print(f"{type(exc).__name__}: {exc}")
        return 1
    except KeyboardInterrupt:
        print("\nCancelled. Zotero and the master workbook were not modified.")
        return 130
    finally:
        zotero.session.close()


if __name__ == "__main__":
    raise SystemExit(main())
