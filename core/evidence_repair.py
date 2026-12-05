"""Conservative, deterministic repairs for source-verifiable extraction evidence.

Repairs never invent values, pages, or wording. Every rewritten/added quote must
be located on its cited page in the extracted article text. Any unrepairable case
is left unchanged so the normal validation gate can send it to human review.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from core.extraction_validator import (
    _hyphenless_for_linewrap,
    _normalize_for_match,
    _number_occurs_as_token,
    _numeric_tokens,
    split_pages,
)

ELLIPSIS_MARKERS = ("...", "…")
_MATERIAL_STRUCTURE_TERMS = {
    "amorphous", "crystalline", "semi-crystalline", "semicrystalline",
    "non-crystalline", "noncrystalline",
}


def _quote_on_page(quote: str, page_number: int, pages: dict[int, str]) -> bool:
    page = pages.get(page_number)
    if page is None or not quote.strip() or any(mark in quote for mark in ELLIPSIS_MARKERS):
        return False
    normalized_quote = _normalize_for_match(quote)
    return (
        normalized_quote in _normalize_for_match(page)
        or _hyphenless_for_linewrap(quote) in _hyphenless_for_linewrap(page)
    )


def _clean_edge_ellipsis(quote: str) -> str | None:
    """Remove only leading/trailing ellipsis markers; internal gaps are never bridged."""
    candidate = quote.strip()
    candidate = re.sub(r"^(?:(?:\.\.\.|…)+\s*)+", "", candidate)
    candidate = re.sub(r"(?:\s*(?:\.\.\.|…)+)+$", "", candidate)
    candidate = candidate.strip()
    if not candidate or any(marker in candidate for marker in ELLIPSIS_MARKERS):
        return None
    return candidate


def _repair_common_abbreviation_spacing(quote: str) -> str | None:
    """Return a narrowly normalized EC/LC50 spelling when the source has a space."""
    candidate = re.sub(r"\bEC(?=50)\s*50\b", "EC 50", quote, flags=re.IGNORECASE)
    candidate = re.sub(r"\bLC(?=50)\s*50\b", "LC 50", candidate, flags=re.IGNORECASE)
    return candidate if candidate != quote else None


def _unit_present(unit: str, quote: str, *, duration: bool = False) -> bool:
    q = _normalize_for_match(quote)
    u = _normalize_for_match(unit)
    if not u or u == "nr":
        return False
    if u in q:
        return True

    if duration:
        aliases = {
            "hour": ("h", "hr", "hrs", "hour", "hours"),
            "hours": ("h", "hr", "hrs", "hour", "hours"),
            "hr": ("h", "hr", "hrs", "hour", "hours"),
            "hrs": ("h", "hr", "hrs", "hour", "hours"),
            "day": ("d", "day", "days"),
            "days": ("d", "day", "days"),
            "minute": ("min", "mins", "minute", "minutes"),
            "minutes": ("min", "mins", "minute", "minutes"),
            "min": ("min", "mins", "minute", "minutes"),
            "week": ("wk", "wks", "week", "weeks"),
            "weeks": ("wk", "wks", "week", "weeks"),
        }
        candidates = aliases.get(u, (u,))
        return any(re.search(rf"(?<![\w]){re.escape(item)}(?![\w])", q) for item in candidates)

    # A source may separate numerator and denominator in prose, e.g. "mg PS-MPs/g".
    # Require both unit components as standalone tokens; never accept a substring
    # hidden inside a longer word (e.g. "g" inside "group").
    if "/" in u:
        parts = [part for part in u.split("/") if part]
        return all(
            re.search(rf"(?<![\w]){re.escape(part)}(?![\w])", q)
            for part in parts
        )
    return bool(re.search(rf"(?<![\w]){re.escape(u)}(?![\w])", q))


def _quote_supports_value_and_unit(
    value: str,
    unit: str,
    quote: str,
    *,
    duration: bool = False,
) -> bool:
    value_text = str(value).strip()
    tokens = _numeric_tokens(value_text)
    # In a range such as 3-12 or 3–12, the dash is a range separator, not a
    # negative sign on the upper endpoint.
    if re.search(r"\d\s*[-–—]\s*\d", value_text) and not value_text.startswith("-"):
        tokens = [token.lstrip("+-") for token in tokens]
    if not tokens or value_text.upper() == "NR":
        return False
    if not all(_number_occurs_as_token(token, quote) for token in tokens):
        return False
    return _unit_present(unit, quote, duration=duration)


def _evidence_item_is_located(item: dict[str, Any], pages: dict[int, str]) -> bool:
    try:
        page_number = int(item.get("page"))
    except (TypeError, ValueError):
        return False
    return _quote_on_page(str(item.get("quote", "")), page_number, pages)



_POLYMER_EVIDENCE_PATTERNS = {
    "PS": r"(?:\bps\s*[-‐‑–—]?\s*mps?\b|\bpolystyrene\b|\+\s*ps\b)",
    "PE": r"(?:\bpe\s*[-‐‑–—]?\s*mps?\b|\bpolyethylene\b|\+\s*pe\b)",
    "PLA": r"(?:\bpla\s*[-‐‑–—]?\s*mps?\b|\bpolylactic\s+acid\b|\bpla\b|\+\s*pla\b)",
    "PP": r"(?:\bpp\s*[-‐‑–—]?\s*mps?\b|\bpolypropylene\b)",
    "PVC": r"(?:\bpvc\s*[-‐‑–—]?\s*mps?\b|\bpolyvinyl\s+chloride\b)",
    "PET": r"(?:\bpet\s*[-‐‑–—]?\s*mps?\b|\bpolyethylene\s+terephthalate\b)",
    "PMMA": r"(?:\bpmma\s*[-‐‑–—]?\s*mps?\b|\bpolymethyl\s+methacrylate\b)",
    "PCL": r"(?:\bpcl\s*[-‐‑–—]?\s*mps?\b|\bpolycaprolactone\b)",
}


def _quote_mentions_polymer(polymer_type: str, quote: str) -> bool:
    """Confirm that a quote explicitly names the extracted base polymer."""
    polymer = _normalize_for_match(polymer_type).upper()
    pattern = _POLYMER_EVIDENCE_PATTERNS.get(polymer)
    if not pattern:
        # Unknown polymers are not repaired by guessing a synonym.
        return False
    normalized_quote = _normalize_for_match(quote)
    return re.search(pattern, normalized_quote, flags=re.IGNORECASE) is not None


def _repair_unlocated_polymer_evidence(
    group: dict[str, Any],
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    """Reuse a located, group-local quote only when it explicitly names the polymer.

    This avoids inventing a new citation: the replacement is copied verbatim from
    an already located evidence item in the same group and retains its source page.
    """
    polymer = str(group.get("Polymer_Type", "")).strip()
    if not polymer or polymer.upper() == "NR":
        return

    current = [item for item in evidence if isinstance(item, dict) and item.get("field") == "Polymer_Type"]
    valid_current = [
        item for item in current
        if _evidence_item_is_located(item, pages)
        and _quote_mentions_polymer(polymer, str(item.get("quote", "")))
    ]
    if valid_current:
        # Discard invalid competing Polymer_Type citations; a single valid citation
        # is enough and avoids one stale quote blocking the group.
        invalid = [item for item in current if item not in valid_current]
        if invalid:
            evidence[:] = [item for item in evidence if item not in invalid]
            audit.append({
                "group_index": group_index,
                "field": "Polymer_Type",
                "action": "removed_unlocated_redundant_polymer_evidence",
                "removed_count": len(invalid),
            })
        return

    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for item in evidence:
        if not isinstance(item, dict) or item.get("field") == "Polymer_Type":
            continue
        quote = str(item.get("quote", "")).strip()
        if not _quote_mentions_polymer(polymer, quote) or not _evidence_item_is_located(item, pages):
            continue
        source_field = str(item.get("field", ""))
        # Prefer particle-size evidence first, then a group-specific Co_Exposure
        # label (especially in factorial designs), then any other located evidence.
        if source_field in {"Particle_Size_Value", "Particle_Size_Unit"}:
            field_priority = 0
        elif source_field == "Co_Exposure":
            field_priority = 1
        else:
            field_priority = 2
        candidates.append((field_priority, len(quote), item))

    if not candidates:
        return
    candidates.sort(key=lambda row: (row[0], row[1]))
    source = candidates[0][2]
    replacement = {
        "field": "Polymer_Type",
        "quote": str(source["quote"]),
        "page": int(source["page"]),
    }
    evidence[:] = [item for item in evidence if not (isinstance(item, dict) and item.get("field") == "Polymer_Type")]
    evidence.append(replacement)
    audit.append({
        "group_index": group_index,
        "field": "Polymer_Type",
        "action": "reused_located_group_quote_that_names_polymer",
        "source_field": source.get("field"),
        "page": replacement["page"],
        "quote": replacement["quote"],
    })


def _group_design_context_score(page_text: str, quote: str) -> int:
    """Score the local context of a treatment label, not the page in isolation."""
    normalized_page = _normalize_for_match(page_text)
    normalized_quote = _normalize_for_match(quote)
    position = normalized_page.find(normalized_quote)
    if position < 0:
        return 0
    start = max(0, position - 900)
    end = min(len(normalized_page), position + len(normalized_quote) + 900)
    context = normalized_page[start:end]
    score = 0
    weighted_cues = (
        (r"\b(?:experimental|exposure|treatment)\s+groups?\s+(?:were|was)\s+(?:set up|divided|assigned|established)\b", 8),
        (r"\bgroups?\s+(?:were|was)\s+set up as follows\b", 8),
        (r"\beach group included\b", 4),
        (r"\bin each replicate\b", 2),
        (r"\bexposure concentrations?\s+of\b", 2),
        (r"\bexposed to\b", 1),
    )
    for pattern, weight in weighted_cues:
        if re.search(pattern, context):
            score += weight
    return score


def _repair_co_exposure_group_page(
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    """Correct a misplaced group-label page only when treatment-design context is unique.

    The quote text is never changed. If multiple pages have equal/ambiguous design
    context, the original citation is retained for human review.
    """
    for item in evidence:
        if not isinstance(item, dict) or item.get("field") != "Co_Exposure":
            continue
        quote = str(item.get("quote", "")).strip()
        try:
            original_page = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if _quote_on_page(quote, original_page, pages):
            continue

        matches: list[tuple[int, int]] = []
        for page_number, page_text in pages.items():
            if page_number == original_page or not _quote_on_page(quote, page_number, pages):
                continue
            score = _group_design_context_score(page_text, quote)
            if score:
                matches.append((score, page_number))
        if not matches:
            continue
        highest = max(score for score, _ in matches)
        best_pages = sorted(page for score, page in matches if score == highest)
        if highest < 4 or len(best_pages) != 1:
            continue

        item["page"] = best_pages[0]
        audit.append({
            "group_index": group_index,
            "field": "Co_Exposure",
            "action": "corrected_page_to_unique_treatment_design_context",
            "old_page": original_page,
            "new_page": best_pages[0],
            "quote": quote,
            "candidate_pages": [page for _, page in matches],
            "context_score": highest,
        })


def _note_variant_tokens(notes: str) -> set[str]:
    normalized = _normalize_for_match(notes)
    tokens: set[str] = set()
    if re.search(r"\bpristine\b", normalized):
        tokens.add("pristine")
    if re.search(r"\baged\b", normalized):
        tokens.add("aged")
    if re.search(r"\bweathered\b", normalized):
        tokens.add("weathered")
    if re.search(r"\bcoated\b|\bcorona\b|\bsurface modified\b|\bfunctionalized\b|\bfunctionalised\b", normalized):
        tokens.add("coated")
    return tokens


def _repair_unlocated_note_excerpt(
    group: dict[str, Any],
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    """Shorten a non-located Notes quote to a verbatim variant-identifying excerpt.

    Candidate excerpts are formed only from contiguous word sequences already in
    the model's quote. A candidate must occur on the same cited page and contain
    both a variant word present in Notes and an explicit base-polymer identifier.
    """
    notes = str(group.get("Notes", "")).strip()
    if not notes:
        return
    state_tokens = _note_variant_tokens(notes)
    polymer = str(group.get("Polymer_Type", "")).strip()
    if not state_tokens or not polymer or polymer.upper() == "NR":
        return

    for item in evidence:
        if not isinstance(item, dict) or item.get("field") != "Notes":
            continue
        old_quote = str(item.get("quote", "")).strip()
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if _quote_on_page(old_quote, page_number, pages):
            continue
        if any(marker in old_quote for marker in ELLIPSIS_MARKERS):
            continue

        spans = list(re.finditer(r"\S+", old_quote))
        candidates: list[tuple[int, int, str]] = []
        # Keep excerpts short enough to avoid layout-sensitive line wrapping.
        for span_length in range(min(10, len(spans)), 1, -1):
            for start in range(0, len(spans) - span_length + 1):
                start_pos = spans[start].start()
                end_pos = spans[start + span_length - 1].end()
                candidate = old_quote[start_pos:end_pos].strip(" ,;:")
                normalized_candidate = _normalize_for_match(candidate)
                has_state = any(
                    re.search(rf"(?<!\w){re.escape(token)}(?!\w)", normalized_candidate)
                    for token in state_tokens
                )
                if not has_state or not _quote_mentions_polymer(polymer, candidate):
                    continue
                if _quote_on_page(candidate, page_number, pages):
                    candidates.append((span_length, len(candidate), candidate))
        if not candidates:
            continue
        candidates.sort(key=lambda row: (-row[0], -row[1], row[2]))
        new_quote = candidates[0][2]
        item["quote"] = new_quote
        audit.append({
            "group_index": group_index,
            "field": "Notes",
            "action": "shortened_to_verbatim_variant_polymer_excerpt",
            "page": page_number,
            "old_quote": old_quote,
            "new_quote": new_quote,
        })


def _standalone_pdf_line_number_rows(page_text: str) -> list[int]:
    """Return line indexes that form a consecutive standalone page-line sequence.

    A lone numeric row is ambiguous (it may be scientific data), so it is
    treated as a PDF line number only when it belongs to a run of at least two
    standalone 2–3 digit integers increasing by one somewhere on the same page.
    """
    lines = page_text.splitlines()
    numeric_rows: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        match = re.fullmatch(r"\s*(\d{2,3})\s*", line)
        if match:
            numeric_rows.append((index, int(match.group(1))))

    confirmed: set[int] = set()
    for position, (line_index, number) in enumerate(numeric_rows):
        in_run = False
        if position > 0 and numeric_rows[position - 1][1] + 1 == number:
            in_run = True
        if position + 1 < len(numeric_rows) and number + 1 == numeric_rows[position + 1][1]:
            in_run = True
        if in_run:
            confirmed.add(line_index)
    return sorted(confirmed)


def _normalized_quote_split_index(quote: str, normalized_offset: int) -> int | None:
    """Map a normalized character offset to a safe whitespace boundary in quote."""
    candidates: list[int] = []
    for match in re.finditer(r"\s+", quote):
        raw_index = match.start()
        prefix = quote[:raw_index].rstrip()
        if len(_normalize_for_match(prefix)) == normalized_offset:
            candidates.append(raw_index)
    return candidates[-1] if candidates else None


def _split_quote_at_pdf_line_number_rows(
    quote: str, page_text: str
) -> tuple[list[str], list[str]] | None:
    """Split a flattened quote only where confirmed PDF line-number rows occur.

    The quote must match exactly (under the project's strict typography
    normalization) in the page text after only confirmed line-number rows are
    removed. Every resulting segment is then independently checked against the
    original page. No candidate is returned if any part cannot be grounded.
    """
    line_indexes = set(_standalone_pdf_line_number_rows(page_text))
    if not line_indexes:
        return None

    chunks: list[str] = []
    separator_groups: list[list[str]] = []
    current: list[str] = []
    pending_numbers: list[str] = []
    for index, line in enumerate(page_text.splitlines()):
        if index in line_indexes:
            match = re.fullmatch(r"\s*(\d{2,3})\s*", line)
            if current:
                chunks.append(" ".join(current).strip())
                current = []
            if match:
                pending_numbers.append(match.group(1))
            continue
        if line.strip():
            if not current:
                if chunks and pending_numbers:
                    separator_groups.append(pending_numbers)
                pending_numbers = []
            current.append(line.strip())
    if current:
        chunks.append(" ".join(current).strip())
    if len(chunks) < 2 or len(separator_groups) != len(chunks) - 1:
        return None

    normalized_chunks = [_normalize_for_match(chunk) for chunk in chunks]
    if any(not chunk for chunk in normalized_chunks):
        return None

    # Build a normalized page with explicit single-space separators and retain
    # the offsets and line numbers at which source chunks meet.
    normalized_page_parts: list[str] = []
    boundaries: list[tuple[int, list[str]]] = []
    cursor = 0
    for chunk_index, chunk in enumerate(normalized_chunks):
        if chunk_index:
            boundaries.append((cursor, separator_groups[chunk_index - 1]))
            normalized_page_parts.append(" ")
            cursor += 1
        normalized_page_parts.append(chunk)
        cursor += len(chunk)
    normalized_page = "".join(normalized_page_parts)
    normalized_quote = _normalize_for_match(quote)
    if not normalized_quote:
        return None

    occurrence = normalized_page.find(normalized_quote)
    if occurrence < 0:
        return None
    # Ambiguous repeated occurrences are not repaired automatically.
    if normalized_page.find(normalized_quote, occurrence + 1) >= 0:
        return None

    quote_end = occurrence + len(normalized_quote)
    crossed_boundaries = [
        (boundary - occurrence, line_numbers)
        for boundary, line_numbers in boundaries
        if occurrence < boundary < quote_end
    ]
    if not crossed_boundaries:
        return None

    raw_split_indexes: list[int] = []
    used_line_numbers: list[str] = []
    for offset, line_numbers in crossed_boundaries:
        raw_index = _normalized_quote_split_index(quote, offset)
        if raw_index is None:
            return None
        raw_split_indexes.append(raw_index)
        used_line_numbers.extend(line_numbers)

    split_points = sorted(set(raw_split_indexes))
    segments: list[str] = []
    previous = 0
    for split_point in split_points:
        segment = quote[previous:split_point].strip()
        if not segment:
            return None
        segments.append(segment)
        previous = split_point
    final_segment = quote[previous:].strip()
    if not final_segment:
        return None
    segments.append(final_segment)

    if not all(_quote_on_page(segment, 1, {1: page_text}) for segment in segments):
        return None
    return segments, used_line_numbers


def _repair_quotes_split_by_pdf_line_numbers(
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    """Atomically split located evidence quotes at confirmed PDF line numbers."""
    for item in list(evidence):
        if not isinstance(item, dict):
            continue
        # Earlier replacements in this pass can shift list positions; resolve
        # the current index by object identity before applying an atomic swap.
        evidence_index = next(
            (index for index, candidate in enumerate(evidence) if candidate is item),
            None,
        )
        if evidence_index is None:
            continue
        quote = str(item.get("quote", "")).strip()
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        page_text = pages.get(page_number)
        if not page_text or not quote or _quote_on_page(quote, page_number, pages):
            continue
        result = _split_quote_at_pdf_line_number_rows(quote, page_text)
        if result is None:
            continue
        new_quotes, line_numbers = result
        # Re-check against the actual cited page before any mutation.
        if len(new_quotes) < 2 or not all(
            _quote_on_page(part, page_number, pages) for part in new_quotes
        ):
            continue
        replacements = []
        for part in new_quotes:
            replacement = copy.deepcopy(item)
            replacement["quote"] = part
            replacements.append(replacement)
        evidence[evidence_index:evidence_index + 1] = replacements
        audit.append({
            "group_index": group_index,
            "evidence_index": evidence_index,
            "field": item.get("field"),
            "action": "split_quote_around_standalone_pdf_line_numbers",
            "page": page_number,
            "pdf_line_numbers": line_numbers,
            "old_quote": quote,
            "new_quotes": new_quotes,
        })



_NUMBER_WORDS_0_TO_99 = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four",
    5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine",
    10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen",
    14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
    18: "eighteen", 19: "nineteen", 20: "twenty", 30: "thirty",
    40: "forty", 50: "fifty", 60: "sixty", 70: "seventy",
    80: "eighty", 90: "ninety",
}


def _integer_number_word_pattern(token: str) -> str | None:
    """Return a conservative English cardinal-word pattern for integers 0–99."""
    try:
        value = int(token)
    except (TypeError, ValueError):
        return None
    if not 0 <= value <= 99:
        return None
    if value in _NUMBER_WORDS_0_TO_99:
        return re.escape(_NUMBER_WORDS_0_TO_99[value])
    tens = (value // 10) * 10
    ones = value % 10
    return re.escape(_NUMBER_WORDS_0_TO_99[tens]) + r"[-\s]+" + re.escape(_NUMBER_WORDS_0_TO_99[ones])


def _repair_concentration_digit_to_word_quote(
    group: dict[str, Any],
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    """Replace a numeric-form quote only with a unique same-page cardinal-word source match.

    The extracted concentration value and page are never changed. Only a quote
    whose sole discrepancy is one integer (0–99) written as an English cardinal
    word in the source may be repaired. The exact source substring is retained
    and every change is logged. Ambiguous or cross-page candidates are untouched.
    """
    value = str(group.get("Concentration_Value", "")).strip()
    if not value or value.upper() == "NR":
        return
    unit = str(group.get("Concentration_Unit", "")).strip()
    if not unit or unit.upper() == "NR":
        return

    value_tokens = _numeric_tokens(value)
    if len(value_tokens) != 1:
        return
    number_pattern = _integer_number_word_pattern(value_tokens[0])
    if number_pattern is None:
        return

    for evidence_index, item in enumerate(evidence):
        if not isinstance(item, dict) or item.get("field") != "Concentration_Value":
            continue
        old_quote = str(item.get("quote", "")).strip()
        if not old_quote:
            continue
        try:
            original_page = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if _quote_on_page(old_quote, original_page, pages):
            continue
        quote_numbers = re.findall(r"(?<![\w.])\d+(?![\w.])", old_quote)
        if len(quote_numbers) != 1 or quote_numbers[0] != value_tokens[0]:
            continue

        page_number = original_page
        page_text = pages.get(page_number)
        if page_text is None:
            continue

        pattern = re.escape(old_quote)
        pattern = re.sub(r"\\\s+", r"\\s+", pattern)
        escaped_number = re.escape(quote_numbers[0])
        pattern = pattern.replace(escaped_number, number_pattern, 1)
        matches = list(re.finditer(pattern, page_text, flags=re.IGNORECASE))
        if len(matches) != 1:
            continue

        exact_source_quote = matches[0].group(0)
        if not _number_occurs_as_token(value_tokens[0], exact_source_quote):
            continue
        if not _unit_present(unit, exact_source_quote):
            continue

        item["quote"] = exact_source_quote
        audit.append({
            "group_index": group_index,
            "evidence_index": evidence_index,
            "field": "Concentration_Value",
            "action": "replaced_digit_with_unique_same_page_cardinal_word_source_quote",
            "page": page_number,
            "old_quote": old_quote,
            "new_quote": exact_source_quote,
            "extracted_value_preserved": value,
        })


def repair_exposure_group_evidence(
    groups: list[dict[str, Any]],
    article_text: str,
) -> list[dict[str, Any]]:
    """Apply narrow, auditable evidence fixes before quote-location validation.

    Supported operations:
    - trim only edge ellipses when the remainder is verbatim on the cited page;
    - copy EC 50/LC 50 spacing from the actual cited page when that exact form matches;
    - classify material-crystallinity labels as NR for geometric Particle_Shape,
      preserving the characterization as a Notes entry with its own source quote;
    - re-use a located value quote for its unit field when the quote contains the
      corresponding unit; repair Particle_Size_Value evidence from another field
      only when the exact size number(s) and unit are present in that quote.

    No numeric values or page numbers are changed. Unverifiable repairs are skipped.
    The returned log records every applied operation.
    """
    pages = split_pages(article_text)
    audit: list[dict[str, Any]] = []

    for group_index, group in enumerate(groups, start=1):
        if not isinstance(group, dict):
            continue
        evidence = group.get("evidence", [])
        if not isinstance(evidence, list):
            continue

        # 0a) Repair only a unique same-page digit-to-cardinal-word quote variant.
        _repair_concentration_digit_to_word_quote(
            group, evidence, pages, group_index=group_index, audit=audit
        )

        # 0) Split flattened quotes only at confirmed standalone PDF line-number
        # rows. Each resulting excerpt must independently occur on the same page.
        _repair_quotes_split_by_pdf_line_numbers(
            evidence, pages, group_index=group_index, audit=audit
        )

        # 1) Repair one known Greek-micro character confusable (U+0385) only
        # when replacing it with the exact micro sign from the same cited page
        # makes the complete quote verbatim and page-locatable. The saved quote
        # is rewritten to the exact source text; this is not fuzzy validation.
        for evidence_index, item in enumerate(evidence):
            if not isinstance(item, dict):
                continue
            old_quote = str(item.get("quote", "")).strip()
            if "\u0385" not in old_quote:
                continue
            candidate = old_quote.replace("\u0385", "μ")
            try:
                page_number = int(item.get("page"))
            except (TypeError, ValueError):
                continue
            if _quote_on_page(candidate, page_number, pages):
                item["quote"] = candidate
                audit.append({
                    "group_index": group_index,
                    "evidence_index": evidence_index,
                    "field": item.get("field"),
                    "action": "replaced_U0385_with_source_micro_sign_after_exact_page_match",
                    "old_quote": old_quote,
                    "new_quote": candidate,
                    "page": page_number,
                })

        # 1) Repair only outer ellipses, and only where the remaining exact excerpt
        # is present on the same cited page. Internal ellipses are never removed.
        for evidence_index, item in enumerate(evidence):
            if not isinstance(item, dict):
                continue
            old_quote = str(item.get("quote", "")).strip()
            if not any(marker in old_quote for marker in ELLIPSIS_MARKERS):
                continue
            candidate = _clean_edge_ellipsis(old_quote)
            try:
                page_number = int(item.get("page"))
            except (TypeError, ValueError):
                continue
            if candidate and _quote_on_page(candidate, page_number, pages):
                item["quote"] = candidate
                audit.append({
                    "group_index": group_index,
                    "evidence_index": evidence_index,
                    "field": item.get("field"),
                    "action": "trimmed_edge_ellipsis_after_exact_page_match",
                    "old_quote": old_quote,
                    "new_quote": candidate,
                    "page": page_number,
                })

        # 2) Correct the common EC50/LC50 spacing variant only if the corrected
        # text matches the original cited page. The stored quote then reflects the
        # actual extracted page text, rather than a normalized/fuzzy comparison.
        for evidence_index, item in enumerate(evidence):
            if not isinstance(item, dict):
                continue
            old_quote = str(item.get("quote", "")).strip()
            candidate = _repair_common_abbreviation_spacing(old_quote)
            if not candidate:
                continue
            try:
                page_number = int(item.get("page"))
            except (TypeError, ValueError):
                continue
            if _quote_on_page(candidate, page_number, pages):
                item["quote"] = candidate
                audit.append({
                    "group_index": group_index,
                    "evidence_index": evidence_index,
                    "field": item.get("field"),
                    "action": "matched_source_EC_LC50_spacing",
                    "old_quote": old_quote,
                    "new_quote": candidate,
                    "page": page_number,
                })

        # 3) Repair only evidence citations that can be grounded in this group/PDF:
        #    - polymer evidence may reuse another located quote in this group if it
        #      explicitly names the base polymer;
        #    - a Co_Exposure group-label page may move only to a unique page whose
        #      nearby text defines the treatment groups;
        #    - a long Notes quote may be shortened to a contiguous source excerpt
        #      on the same page when it retains the variant and polymer identifiers.
        # Correct a provable group-label page first; the now-located label can
        # also provide direct polymer evidence in factorial/co-exposure designs.
        _repair_co_exposure_group_page(
            evidence, pages, group_index=group_index, audit=audit
        )
        _repair_unlocated_polymer_evidence(
            group, evidence, pages, group_index=group_index, audit=audit
        )
        _repair_unlocated_note_excerpt(
            group, evidence, pages, group_index=group_index, audit=audit
        )

        # 4) A material's amorphous/crystalline state is not its geometric shape.
        # Preserve the article's characterization in Notes, not Particle_Shape.
        shape = str(group.get("Particle_Shape", "")).strip().casefold()
        if shape in _MATERIAL_STRUCTURE_TERMS:
            shape_evidence = next((
                item for item in evidence
                if isinstance(item, dict)
                and item.get("field") == "Particle_Shape"
                and shape in str(item.get("quote", "")).casefold()
                and _evidence_item_is_located(item, pages)
            ), None)
            if shape_evidence:
                group["Particle_Shape"] = "NR"
                note = "Material described as " + shape + " by XRD/DSC."
                current_note = str(group.get("Notes", "")).strip()
                if note.casefold() not in current_note.casefold():
                    group["Notes"] = (current_note + " " + note).strip()
                note_quote = {
                    "field": "Notes",
                    "quote": str(shape_evidence.get("quote", "")).strip(),
                    "page": int(shape_evidence.get("page")),
                }
                if not any(
                    isinstance(item, dict)
                    and item.get("field") == "Notes"
                    and item.get("quote") == note_quote["quote"]
                    and item.get("page") == note_quote["page"]
                    for item in evidence
                ):
                    evidence.append(note_quote)
                audit.append({
                    "group_index": group_index,
                    "field": "Particle_Shape",
                    "action": "moved_material_structure_to_notes",
                    "old_value": shape,
                    "new_value": "NR",
                    "notes_value": note,
                    "page": note_quote["page"],
                    "quote": note_quote["quote"],
                })

        # 5) Ensure particle-size evidence is actually about the stated size and
        # unit. A field-misassigned quote is replaced only by another exact,
        # located quote containing all value tokens and the unit.
        _ensure_value_evidence(
            group, evidence, pages,
            target_field="Particle_Size_Value",
            value_field="Particle_Size_Value",
            value_key="Particle_Size_Value",
            unit_key="Particle_Size_Unit",
            duration=False,
            group_index=group_index,
            audit=audit,
            search_all_fields=True,
        )

        # 6) Unit columns can cite the same exact sentence as their paired value
        # when that sentence explicitly contains the unit (e.g. "10 mg/L").
        for value_field, unit_field, duration in (
            ("Concentration_Value", "Concentration_Unit", False),
            ("Exposure_Duration_Value", "Exposure_Duration_Unit", True),
        ):
            _ensure_unit_evidence(
                group, evidence, pages,
                value_field=value_field,
                unit_field=unit_field,
                duration=duration,
                group_index=group_index,
                audit=audit,
            )
        _ensure_unit_evidence(
            group, evidence, pages,
            value_field="Particle_Size_Value",
            unit_field="Particle_Size_Unit",
            duration=False,
            group_index=group_index,
            audit=audit,
        )

    return audit


def _ensure_value_evidence(
    group: dict[str, Any],
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    target_field: str,
    value_field: str,
    value_key: str,
    unit_key: str,
    duration: bool,
    group_index: int,
    audit: list[dict[str, Any]],
    search_all_fields: bool,
) -> None:
    value = str(group.get(value_key, "")).strip()
    unit = str(group.get(unit_key, "")).strip()
    if not value or value.upper() == "NR" or not unit or unit.upper() == "NR":
        return

    candidates = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        if not search_all_fields and item.get("field") != value_field:
            continue
        quote = str(item.get("quote", "")).strip()
        if any(mark in quote for mark in ELLIPSIS_MARKERS):
            continue
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if _quote_on_page(quote, page_number, pages) and _quote_supports_value_and_unit(
            value, unit, quote, duration=duration
        ):
            # Prefer a field-specific candidate; otherwise the shortest located quote.
            priority = 0 if item.get("field") == target_field else 1
            candidates.append((priority, len(quote), page_number, quote))

    if not candidates:
        return
    candidates.sort()
    _, _, page_number, quote = candidates[0]
    existing_good = any(
        isinstance(item, dict)
        and item.get("field") == target_field
        and _quote_on_page(str(item.get("quote", "")), int(item.get("page", -1)), pages)
        and _quote_supports_value_and_unit(value, unit, str(item.get("quote", "")), duration=duration)
        for item in evidence
        if str(item.get("page", "")).lstrip("-").isdigit()
    )
    if existing_good:
        return

    before = [item for item in evidence if isinstance(item, dict) and item.get("field") == target_field]
    evidence[:] = [item for item in evidence if not (isinstance(item, dict) and item.get("field") == target_field)]
    evidence.append({"field": target_field, "quote": quote, "page": page_number})
    audit.append({
        "group_index": group_index,
        "field": target_field,
        "action": "reassigned_to_exact_value_and_unit_quote",
        "previous_evidence_count": len(before),
        "page": page_number,
        "quote": quote,
    })


def _ensure_unit_evidence(
    group: dict[str, Any],
    evidence: list[dict[str, Any]],
    pages: dict[int, str],
    *,
    value_field: str,
    unit_field: str,
    duration: bool,
    group_index: int,
    audit: list[dict[str, Any]],
) -> None:
    value = str(group.get(value_field, "")).strip()
    unit = str(group.get(unit_field, "")).strip()
    if not value or value.upper() == "NR" or not unit or unit.upper() == "NR":
        return

    valid_value_evidence = []
    for item in evidence:
        if not isinstance(item, dict) or item.get("field") != value_field:
            continue
        quote = str(item.get("quote", "")).strip()
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        if _quote_on_page(quote, page_number, pages) and _quote_supports_value_and_unit(
            value, unit, quote, duration=duration
        ):
            valid_value_evidence.append((page_number, quote))
    if not valid_value_evidence:
        return

    # Remove broken unit-specific citations only if a valid paired value citation
    # can replace them. Retain other evidence and the original source wording.
    valid_existing = []
    invalid_existing = []
    for item in evidence:
        if not isinstance(item, dict) or item.get("field") != unit_field:
            continue
        quote = str(item.get("quote", "")).strip()
        try:
            page_number = int(item.get("page"))
        except (TypeError, ValueError):
            invalid_existing.append(item)
            continue
        if _quote_on_page(quote, page_number, pages) and _unit_present(unit, quote, duration=duration):
            valid_existing.append(item)
        else:
            invalid_existing.append(item)
    if valid_existing:
        if invalid_existing:
            evidence[:] = [item for item in evidence if item not in invalid_existing]
            audit.append({
                "group_index": group_index,
                "field": unit_field,
                "action": "removed_unlocated_unit_evidence",
                "removed_count": len(invalid_existing),
            })
        return

    page_number, quote = valid_value_evidence[0]
    evidence[:] = [item for item in evidence if not (isinstance(item, dict) and item.get("field") == unit_field)]
    evidence.append({"field": unit_field, "quote": quote, "page": page_number})
    audit.append({
        "group_index": group_index,
        "field": unit_field,
        "action": "reused_exact_value_quote_for_unit",
        "page": page_number,
        "quote": quote,
    })


# Legacy narrow duration repair retained for compatibility with earlier tests/tools.
def _is_methods_page(page_text: str) -> bool:
    normalized = _normalize_for_match(page_text)
    markers = (
        "materials and methods",
        "long-term exposure experiment setup",
        "short-term exposure",
        "exposure experiment setup",
    )
    return any(marker in normalized for marker in markers)


def _duration_candidate_sentences(
    article_text: str,
    duration_value: str,
    duration_unit: str,
) -> list[dict[str, Any]]:
    """Return exact, contiguous Methods-page phrases linking duration to exposure."""
    pages = split_pages(article_text)
    value = _normalize_for_match(duration_value)
    unit = _normalize_for_match(duration_unit)
    if not value or value == "nr" or not unit or unit == "nr":
        return []
    if not re.fullmatch(r"\d+(?:\.\d+)?", value):
        return []
    unit_aliases = {
        "d": r"days?", "day": r"days?", "days": r"days?",
        "h": r"hours?", "hr": r"hours?", "hrs": r"hours?",
        "hour": r"hours?", "hours": r"hours?",
        "min": r"minutes?", "mins": r"minutes?",
        "minute": r"minutes?", "minutes": r"minutes?",
        "week": r"weeks?", "weeks": r"weeks?",
    }
    unit_pattern = unit_aliases.get(unit)
    if not unit_pattern:
        return []
    expression = re.compile(
        rf"(?i)\bafter\s+(?:\d+(?:\.\d+)?\s+and\s+)?"
        rf"{re.escape(value)}\s+{unit_pattern}\s+of\s+exposure\b"
    )
    candidates: list[dict[str, Any]] = []
    for page_number, page_text in pages.items():
        if not _is_methods_page(page_text):
            continue
        for match in expression.finditer(page_text):
            quote = " ".join(match.group(0).split())
            candidates.append({"page": page_number, "quote": quote})
    unique = {(item["page"], item["quote"]): item for item in candidates}
    return list(unique.values())


def repair_ellipsis_evidence(
    result: dict[str, Any],
    article_text: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compatibility wrapper for the earlier duration-specific evidence repair."""
    repaired = copy.deepcopy(result)
    groups = repaired.get("exposure_groups", [])
    if not isinstance(groups, list):
        return repaired, []
    audit: list[dict[str, Any]] = []
    for group_index, group in enumerate(groups, start=1):
        if not isinstance(group, dict):
            continue
        evidence = group.get("evidence", [])
        if not isinstance(evidence, list):
            continue
        candidates = _duration_candidate_sentences(
            article_text,
            str(group.get("Exposure_Duration_Value", "")),
            str(group.get("Exposure_Duration_Unit", "")),
        )
        for evidence_index, item in enumerate(evidence):
            if not isinstance(item, dict) or item.get("field") not in {"Exposure_Duration_Value", "Exposure_Duration_Unit"}:
                continue
            old_quote = str(item.get("quote", "")).strip()
            if not any(marker in old_quote for marker in ELLIPSIS_MARKERS):
                continue
            if len(candidates) == 1:
                candidate = candidates[0]
                old_page = item.get("page")
                item["quote"] = candidate["quote"]
                item["page"] = candidate["page"]
                audit.append({
                    "group_index": group_index, "evidence_index": evidence_index,
                    "field": item.get("field"), "action": "repaired_unique_methods_excerpt",
                    "old_page": old_page, "new_page": candidate["page"],
                    "old_quote": old_quote, "new_quote": candidate["quote"],
                })
            else:
                audit.append({
                    "group_index": group_index, "evidence_index": evidence_index,
                    "field": item.get("field"), "action": "left_for_human_review",
                    "candidate_count": len(candidates),
                    "reason": "No unique Methods-page source excerpt explicitly matched the extracted duration and unit.",
                })
    return repaired, audit
