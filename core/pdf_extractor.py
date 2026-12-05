"""Extract page-separated PDF text in column-aware reading order using PyMuPDF."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import pymupdf


@dataclass(frozen=True)
class PDFExtractionResult:
    source_path: Path
    output_path: Path
    page_count: int
    extracted_characters: int
    pages_with_text: int

    @property
    def likely_scanned(self) -> bool:
        return self.extracted_characters < 100 or self.pages_with_text == 0


def _safe_filename(value: str, max_length: int = 70) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return (cleaned or "zotero_article")[:max_length]


def _extract_page_text_reading_order(page: Any) -> str:
    """Return text with PDF text blocks ordered by column, then vertically.

    PyMuPDF's ``sort=True`` is top-left-to-bottom-right sorting. On a two-column
    journal page this can alternate left and right column lines. Text blocks keep
    their bounding boxes, allowing the extractor to read the left column fully
    before the right column. Wide, page-spanning blocks are kept separately.
    """
    page_width = float(page.rect.width)
    page_height = float(page.rect.height)
    raw_blocks = page.get_text("blocks", sort=False)

    blocks: list[dict[str, Any]] = []
    for raw in raw_blocks:
        if len(raw) < 5:
            continue
        x0, y0, x1, y1, text = raw[:5]
        text = str(text or "").strip()
        if not text:
            continue
        # PyMuPDF block tuple: x0, y0, x1, y1, text, block_no, block_type.
        block_type = raw[6] if len(raw) > 6 else 0
        if block_type != 0:
            continue
        blocks.append({
            "x0": float(x0), "y0": float(y0), "x1": float(x1),
            "y1": float(y1), "text": text,
        })

    if not blocks:
        return page.get_text("text", sort=False).strip()

    # A genuinely single-column page should retain normal top-to-bottom order.
    narrow = [b for b in blocks if (b["x1"] - b["x0"]) < page_width * 0.72]
    left = [b for b in narrow if (b["x0"] + b["x1"]) / 2 < page_width / 2]
    right = [b for b in narrow if (b["x0"] + b["x1"]) / 2 >= page_width / 2]
    has_two_columns = bool(left and right)

    if not has_two_columns:
        ordered = sorted(blocks, key=lambda b: (b["y0"], b["x0"]))
        return "\n\n".join(b["text"] for b in ordered).strip()

    wide = [b for b in blocks if b not in narrow]
    top_wide = [b for b in wide if b["y0"] < page_height * 0.14]
    bottom_wide = [b for b in wide if b["y1"] > page_height * 0.84]
    middle_wide = [b for b in wide if b not in top_wide and b not in bottom_wide]

    left.sort(key=lambda b: (b["y0"], b["x0"]))
    right.sort(key=lambda b: (b["y0"], b["x0"]))
    top_wide.sort(key=lambda b: (b["y0"], b["x0"]))
    middle_wide.sort(key=lambda b: (b["y0"], b["x0"]))
    bottom_wide.sort(key=lambda b: (b["y0"], b["x0"]))

    # Typical journal-page order: running header, left column, any mid-page
    # spanning element, right column, then figure/table captions at the bottom.
    ordered = top_wide + left + middle_wide + right + bottom_wide
    return "\n\n".join(b["text"] for b in ordered).strip()


def extract_pdf_to_text(
    pdf_path: Path,
    output_dir: Path,
    attachment_key: str,
    article_title: str = "article",
) -> PDFExtractionResult:
    """Extract text page-by-page and write a UTF-8 TXT file.

    Multi-column pages are processed by text block geometry rather than by
    horizontal line sorting. Page labels are preserved for evidence tracing.
    OCR is not performed in this version.
    """
    pdf_path = Path(pdf_path)
    output_dir = Path(output_dir)

    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file does not exist: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError(f"The selected attachment is not a PDF: {pdf_path.name}")

    output_dir.mkdir(parents=True, exist_ok=True)
    output_name = f"{_safe_filename(article_title)}_{_safe_filename(attachment_key, 20)}.txt"
    output_path = output_dir / output_name

    page_sections: list[str] = []
    pages_with_text = 0
    extracted_characters = 0

    try:
        with pymupdf.open(pdf_path) as document:
            if document.is_encrypted and not document.authenticate(""):
                raise ValueError("This PDF is password-protected and could not be opened.")

            page_count = document.page_count
            for page_number, page in enumerate(document, start=1):
                page_text = _extract_page_text_reading_order(page)
                if page_text:
                    pages_with_text += 1
                    extracted_characters += len(page_text)
                page_sections.append(
                    f"{'=' * 18} PAGE {page_number} {'=' * 18}\n{page_text}"
                )
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
        raise ValueError(f"PyMuPDF could not read this PDF: {exc}") from exc

    header = (
        f"ARTICLE TITLE: {article_title}\n"
        f"SOURCE PDF: {pdf_path.name}\n"
        f"ZOTERO ATTACHMENT KEY: {attachment_key}\n"
        f"PAGE COUNT: {page_count}\n"
        f"NOTE: Layout-aware text-block ordering was used for multi-column pages. "
        f"No OCR has been performed.\n\n"
    )
    output_path.write_text(header + "\n\n".join(page_sections), encoding="utf-8")

    return PDFExtractionResult(
        source_path=pdf_path,
        output_path=output_path,
        page_count=page_count,
        extracted_characters=extracted_characters,
        pages_with_text=pages_with_text,
    )
