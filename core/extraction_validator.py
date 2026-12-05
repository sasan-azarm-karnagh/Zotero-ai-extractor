"""Locate extracted field evidence on the cited source page."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from core.exposure_schema import CATALOG_FIELDS, EXTRACTION_FIELDS

PAGE_PATTERN = re.compile(
    r"^=+\s*PAGE\s+(\d+)\s*=+\s*\n(.*?)(?=^=+\s*PAGE\s+\d+\s*=+\s*$|\Z)",
    flags=re.MULTILINE | re.DOTALL,
)
ELLIPSIS_MARKERS = ("...", "…")


def _normalize_for_match(value: str) -> str:
    """Strictly normalize typography and line-wrap artifacts in PDF text/quotes."""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    # PyMuPDF/layout-aware extraction may preserve a soft hyphen and insert a
    # space or newline before the remainder of the word (a wrapped word).
    text = re.sub(r"\u00ad\s*", "", text)
    text = text.replace("\u00a0", " ")
    text = text.replace("µ", "u").replace("μ", "u")
    text = text.translate(str.maketrans({
        "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
        "‘": "'", "’": "'", "“": '"', "”": '"',
    }))
    # Preserve a visible hyphen when a PDF wraps immediately after it.
    # The source extractor can emit CRLF (\\r\\n), not only LF. Examples:
    # "PS- \\r\\n MPs" and "post- \\r\\n fertilization".
    # Keeping the hyphen makes this comparison stricter than deleting it;
    # a secondary hyphenless comparison below handles genuine line-break
    # hyphenation such as "micro-\\nplastics".
    text = re.sub(r"(?<=\w)-[ \t]*\r?\n[ \t]*(?=\w)", "-", text)
    # Gemini may preserve a PDF line-end hyphen but flatten the line break to
    # a single space in its quote (e.g. source "PS-\n MPs", quote "PS- MPs").
    # Normalize only whitespace immediately after a word-final hyphen.
    text = re.sub(r"(?<=\w)-[ \t]+(?=\w)", "-", text)
    return " ".join(text.split())


def _hyphenless_for_linewrap(value: str) -> str:
    """Secondary comparison for quotes copied before PDF line-wrap repair.

    Used only after strict matching fails. It does not alter the saved evidence;
    it merely tolerates a hyphen present in a quote but stripped by PDF layout.
    """
    text = _normalize_for_match(value)
    return re.sub(r"(?<=\w)-(?=\w)", "", text)


def _numeric_tokens(value: str) -> list[str]:
    """Return explicit numeric tokens from a simple concentration expression.

    This is a lexical sanity check, not a substitute for scientific review.
    It catches assignments such as value=10 when the field-specific evidence
    only says "1, 25 and 50". English cardinal-number words are handled by
    _number_occurs_as_token for whole-number values from 0 through 99.
    """
    normalized = unicodedata.normalize("NFKC", str(value)).replace("−", "-")
    return re.findall(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?(?![\w.])", normalized)


def _number_occurs_as_token(number: str, text: str) -> bool:
    candidate = unicodedata.normalize("NFKC", str(text)).replace("−", "-")
    token = unicodedata.normalize("NFKC", str(number)).replace("−", "-")
    # Accept comma or point as the decimal separator, but do not accept a
    # shorter number embedded inside a longer one (10 must not match 100).
    token_pattern = re.escape(token).replace(r"\,", r"[.,]").replace(r"\.", r"[.,]")
    if re.search(rf"(?<![\w.]){token_pattern}(?![\w.])", candidate) is not None:
        return True
    # English cardinal words are accepted only as an exact number phrase when
    # the extracted value is an integer from 0 to 99 (e.g. 25 ↔ twenty-five).
    try:
        numeric_value = float(token.replace(",", "."))
        n = int(numeric_value) if numeric_value.is_integer() else -1
    except ValueError:
        n = -1
    ones = {0:"zero",1:"one",2:"two",3:"three",4:"four",5:"five",6:"six",7:"seven",8:"eight",9:"nine",10:"ten",11:"eleven",12:"twelve",13:"thirteen",14:"fourteen",15:"fifteen",16:"sixteen",17:"seventeen",18:"eighteen",19:"nineteen"}
    tens = {20:"twenty",30:"thirty",40:"forty",50:"fifty",60:"sixty",70:"seventy",80:"eighty",90:"ninety"}
    words = None
    if n in ones:
        words = ones[n]
    elif 20 <= n < 100:
        words = tens[(n//10)*10] + (r"[-\s]?" + ones[n%10] if n%10 else "")
    if words:
        return re.search(rf"(?<![a-z]){words}(?![a-z])", candidate, flags=re.IGNORECASE) is not None
    return False


def split_pages(article_text: str) -> dict[int, str]:
    return {
        int(match.group(1)): match.group(2).strip()
        for match in PAGE_PATTERN.finditer(article_text)
    }


def validate_groups(
    groups: list[dict[str, Any]],
    article_text: str,
) -> dict[str, Any]:
    """Locate field evidence and report field-specific uncertainty.

    This is a traceability check, not a semantic verdict. In the uncertainty-aware
    workflow, treatment-field problems are passed to Notes for human review; scope
    fields (Exposure_Model/Focal_Organism) remain hard eligibility controls.
    """
    pages = split_pages(article_text)
    normalized_pages = {number: _normalize_for_match(text) for number, text in pages.items()}
    all_issues: list[dict[str, Any]] = []
    group_summaries: list[dict[str, Any]] = []

    for index, group in enumerate(groups, start=1):
        issues: list[str] = []
        field_issues: dict[str, list[str]] = {}

        def add_issue(message: str, field: str | None = None) -> None:
            issues.append(message)
            if field:
                field_issues.setdefault(field, []).append(message)
            else:
                field_issues.setdefault("Treatment_Evidence", []).append(message)

        evidence = group.get("evidence", [])
        if not isinstance(evidence, list):
            evidence = []
            add_issue("Evidence payload is not a list.")

        located_fields: set[str] = set()
        field_quotes: dict[str, list[str]] = {}
        for item in evidence:
            if not isinstance(item, dict):
                add_issue("An evidence item is not a JSON object.")
                continue
            field = str(item.get("field", ""))
            quote = str(item.get("quote", "")).strip()
            page_number = item.get("page")
            is_catalog_field = field in CATALOG_FIELDS
            if field not in EXTRACTION_FIELDS and not is_catalog_field:
                add_issue(f"Evidence references an unknown field: {field!r}.")
                continue
            # Catalog-owned fields do not require article quotes. If an old draft
            # nevertheless supplies one, validate it so a bad legacy citation is
            # surfaced as a soft audit flag rather than silently ignored.
            if not quote:
                if is_catalog_field:
                    continue
                add_issue(f"Evidence quote is empty for {field}.", field)
                continue
            if any(marker in quote for marker in ELLIPSIS_MARKERS):
                add_issue(
                    f"Evidence quote for {field} contains an ellipsis; a contiguous excerpt is preferred.",
                    field,
                )
                continue
            try:
                page_number = int(page_number)
            except (TypeError, ValueError):
                add_issue(f"Evidence page is invalid for {field}: {page_number!r}.", field)
                continue
            if page_number not in pages:
                add_issue(f"Evidence page {page_number} does not exist for {field}.", field)
                continue
            field_quotes.setdefault(field, []).append(quote)
            normalized_quote = _normalize_for_match(quote)
            page_text = normalized_pages[page_number]
            located = normalized_quote in page_text
            if not located:
                located = (
                    _hyphenless_for_linewrap(quote)
                    in _hyphenless_for_linewrap(pages[page_number])
                )
            if not located:
                other_page_matches = [
                    number for number, candidate_text in normalized_pages.items()
                    if number != page_number and normalized_quote in candidate_text
                ]
                if not other_page_matches:
                    quote_hyphenless = _hyphenless_for_linewrap(quote)
                    other_page_matches = [
                        number for number, candidate_text in pages.items()
                        if number != page_number
                        and quote_hyphenless in _hyphenless_for_linewrap(candidate_text)
                    ]
                if other_page_matches:
                    pages_label = ", ".join(str(number) for number in other_page_matches)
                    add_issue(
                        f"Evidence quote for {field} was not found on cited page {page_number}; "
                        f"an exact/normalized match appears on page(s) {pages_label}.",
                        field,
                    )
                else:
                    add_issue(
                        f"Evidence quote for {field} was not found on cited page {page_number}.",
                        field,
                    )
                continue
            located_fields.add(field)

        for field in EXTRACTION_FIELDS:
            value = str(group.get(field, "")).strip()
            if field == "Notes" and not value:
                continue
            if field == "Focal_Organism_Class":
                continue
            if not value or value.upper() == "NR":
                continue
            if field not in located_fields:
                add_issue(f"Non-empty field {field} has no located evidence quote.", field)

        concentration = str(group.get("Concentration_Value", "")).strip()
        concentration_tokens = _numeric_tokens(concentration)
        concentration_quotes = field_quotes.get("Concentration_Value", [])
        if concentration.upper() != "NR" and concentration_tokens and concentration_quotes:
            combined_concentration_quotes = " ".join(concentration_quotes)
            missing_tokens = [
                token for token in concentration_tokens
                if not _number_occurs_as_token(token, combined_concentration_quotes)
            ]
            if missing_tokens:
                missing_label = ", ".join(missing_tokens)
                add_issue(
                    "Field-specific evidence for Concentration_Value does not contain "
                    f"the extracted numeric value(s): {missing_label}. Verify the group-to-dose mapping.",
                    "Concentration_Value",
                )

        summary = {
            "group_index": index,
            "quote_located_fields": sorted(located_fields),
            "field_issues": field_issues,
            "issues": issues,
            "status": "QUOTE_LOCATION_PASS" if not issues else "REVIEW_REQUIRED",
        }
        group_summaries.append(summary)
        for issue in issues:
            all_issues.append({"group_index": index, "issue": issue})

    if not groups:
        all_issues.append({"group_index": None, "issue": "No exposure groups were returned."})

    groups_with_quotes_located = sum(
        1 for row in group_summaries if row["status"] == "QUOTE_LOCATION_PASS"
    )
    return {
        "page_count_detected": len(pages),
        "group_count": len(groups),
        "groups_with_all_quotes_located": groups_with_quotes_located,
        "quote_location_pass_count": groups_with_quotes_located,
        "groups": group_summaries,
        "issues": all_issues,
        "overall_status": (
            "QUOTE_LOCATION_PASS" if groups and not all_issues else "REVIEW_REQUIRED"
        ),
        "validation_scope": (
            "Checks whether evidence can be located on its cited page after Unicode, whitespace, "
            "and PDF line-wrap normalization. Field-level treatment evidence failures are retained "
            "as human-review flags; fish identity and in-vivo scope remain separately hard-gated."
        ),
        "semantic_support_verified": False,
    }
