"""Uncertainty-aware review policy.

Treatment-field uncertainty is retained as a best-supported candidate and recorded
in Exposure_Groups.Notes. Fish identity and in-vivo scope remain hard eligibility gates.
"""
from __future__ import annotations

from email.mime import message
import re
from typing import Any

from core.exposure_schema import EXCEL_COLUMNS, MODEL_FIELDS

SCOPE_FIELDS = {"Exposure_Model", "Focal_Organism", "Focal_Organism_Class"}


def _value(group: dict[str, Any], field: str) -> str:
    value = group.get(field, "")
    return str(value if value is not None else "").strip()


def _field_from_issue_message(message: str) -> str | None:
    """Map an issue beginning with a field name or its readable label to that field."""
    text = str(message or "").strip()
    match = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\b", text)
    if match:
        field = match.group(1)
        if field in MODEL_FIELDS and field != "Notes":
            return field
        if field in SCOPE_FIELDS:
            return field

    # Gemini may use readable labels (for example, "Exposure route") rather
    # than schema identifiers ("Exposure_Route") in design_issues.
    for field in [*MODEL_FIELDS, *SCOPE_FIELDS]:
        if field == "Notes":
            continue
        label = field.replace("_", " ")
        for candidate in (field, label):
            if re.match(rf"^\s*(?:the\s+)?{re.escape(candidate)}\b", text, flags=re.IGNORECASE):
                return field
    return None


def _flag(group_index: int, field: str, candidate: str, reason: str, source: str) -> dict[str, Any]:
    return {
        "group_index": group_index,
        "field": field,
        "candidate_value": candidate or "NR",
        "reason": reason,
        "source": source,
        "requires_human_review": True,
    }


def split_structural_issues(issues: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """Separate import-integrity/scope blockers from treatment-field warnings."""
    hard: list[str] = []
    soft: list[dict[str, Any]] = []
    hard_markers = (
        "Treatment_ID must match",
        "duplicate Treatment_ID",
        "Study_ID does not match",
        "required field",
        "only Fish focal organisms",
        "only Exposure_Model='In vivo'",
        "Focal_Organism_Class must be",
        "Gemini returned no exposure groups",
    )
    for issue in issues:
        match = re.search(r"Group\s+(\d+):", issue)
        group_index = int(match.group(1)) if match else 0
        if any(marker.casefold() in issue.casefold() for marker in hard_markers):
            hard.append(issue)
            continue
        field_match = re.search(r"(?:field\s+)?([A-Za-z_]+)(?:=|\s+is|\s+must|\s+conflicts|\s+contains)", issue)
        field = field_match.group(1) if field_match else "Treatment_Condition"
        if field not in MODEL_FIELDS and field != "Treatment_Condition":
            field = "Treatment_Condition"
        soft.append(_flag(
            group_index,
            field,
            "",
            issue,
            "structural_validation",
        ))
    return hard, soft


def collect_quote_review_flags(
    validation: dict[str, Any], groups: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert quote-validation defects into review flags without discarding groups.

    Scope eligibility is enforced independently by the semantic/scope gates. A
    missing, incomplete, or inconsistent quote-validation report is a provenance
    warning, not proof that a structurally representable exposure group is invalid.
    """
    flags: list[dict[str, Any]] = []
    if not isinstance(validation, dict):
        validation = {}

    summaries = validation.get("groups", [])
    if not isinstance(summaries, list):
        summaries = []

    for index, group in enumerate(groups, start=1):
        if index > len(summaries):
            flags.append(_flag(
                index, "Treatment_Evidence", "",
                "Quote-validation summary is missing for this extracted group; the group is retained for human verification.",
                "quote_location",
            ))
            continue

        summary = summaries[index - 1]
        if not isinstance(summary, dict):
            flags.append(_flag(
                index, "Treatment_Evidence", "",
                "Quote-validation summary is malformed; extracted values and evidence are retained for human verification.",
                "quote_location",
            ))
            continue

        field_issues = summary.get("field_issues", {})
        if not isinstance(field_issues, dict):
            flags.append(_flag(
                index, "Treatment_Evidence", "",
                "Quote-validation field_issues is malformed; the validation report requires human review.",
                "quote_location",
            ))
            field_issues = {}

        issues = summary.get("issues", []) or []
        if not isinstance(issues, list):
            issues = [str(issues)]

        # Compatibility with diagnostics produced before field_issues was added.
        if not field_issues and issues:
            for issue in issues:
                match = re.search(r"(?:for|field)\\s+([A-Za-z_]+)", str(issue))
                field = match.group(1) if match else "Treatment_Evidence"
                field_issues.setdefault(field, []).append(str(issue))

        for field, messages in field_issues.items():
            messages = messages if isinstance(messages, list) else [str(messages)]
            for message in messages:
                field_name = str(field)
                # Do not let a malformed/unknown field name corrupt the row schema.
                if field_name not in MODEL_FIELDS and field_name not in SCOPE_FIELDS:
                    field_name = "Treatment_Evidence"
                flags.append(_flag(
                    index, field_name, _value(group, field_name), str(message), "quote_location"
                ))

        assigned = {
            str(message)
            for values in field_issues.values()
            for message in (values if isinstance(values, list) else [values])
        }
        for issue in issues:
            if str(issue) not in assigned:
                flags.append(_flag(index, "Treatment_Evidence", "", str(issue), "quote_location"))

    if len(summaries) > len(groups):
        flags.append(_flag(
            1 if groups else 0, "Treatment_Evidence", "",
            f"Quote-validation report contains {len(summaries) - len(groups)} extra group summary item(s) with no matching extracted group.",
            "quote_location",
        )) if groups else None

    if len(summaries) != len(groups) and groups:
        flags.append(_flag(
            1, "Treatment_Evidence", "",
            f"Quote-validation group count mismatch: {len(groups)} extracted group(s), {len(summaries)} validation summary item(s).",
            "quote_location",
        ))

    return flags, []


def collect_semantic_review_flags(
    audit: dict[str, Any] | None,
    groups: list[dict[str, Any]],
    target_species: str = "NR",
    target_common_names: str = "NR",
) -> tuple[bool, list[dict[str, Any]], list[str]]:
    """Keep uncertain treatment values as candidates; block uncertain scope/design.

    Returns (hard_gate_passed, soft_review_flags, hard_issues).
    """
    from core.semantic_auditor import _expected_fields_for_group

    if not isinstance(audit, dict):
        return False, [], ["Semantic audit is missing or invalid."]
    hard: list[str] = []
    flags: list[dict[str, Any]] = []
    design_status = str(audit.get("design_status", "")).strip().upper()
    design_issues = [str(item) for item in (audit.get("design_issues", []) or [])]
    if design_status not in {"PASS", "REVIEW_REQUIRED"}:
        hard.append(f"Semantic audit returned invalid design_status={design_status!r}.")
    if design_status == "REVIEW_REQUIRED" and not design_issues:
        design_issues.append("Experimental-design completeness requires human review; no specific reason was supplied.")
    scope_markers = (
        "focal organism", "non-fish", "nonfish", "fish identity", "taxonomy",
        "exposure model", "unclear in-vivo", "unclear in vivo", "ex vivo",
        "in vitro", "in silico", "scope classification",
    )
    for item in design_issues:
        issue_field = _field_from_issue_message(item)
        if issue_field in SCOPE_FIELDS or any(marker in item.casefold() for marker in scope_markers):
            hard.append(f"Design scope/taxonomy issue: {item}")
            continue
        match = re.search(r"Group\s+(\d+)\s*:", item, flags=re.IGNORECASE)
        indices = [int(match.group(1))] if match else list(range(1, len(groups) + 1))
        for group_index in indices:
            if 1 <= group_index <= len(groups):
                field = issue_field or "Treatment_Condition"
                candidate = _value(groups[group_index - 1], field) if issue_field else ""
                flags.append(_flag(
                    group_index, field, candidate,
                    f"Experimental-design review: {item}", "design_audit"
                ))

    audit_groups = audit.get("groups")
    if not isinstance(audit_groups, list) or len(audit_groups) != len(groups):
        hard.append(
            f"Semantic audit group count mismatch: expected {len(groups)}, "
            f"received {len(audit_groups) if isinstance(audit_groups, list) else 'invalid'}."
        )
        return False, flags, hard

    for index, (group, audit_group) in enumerate(zip(groups, audit_groups), start=1):
        if not isinstance(audit_group, dict) or audit_group.get("group_index") != index:
            hard.append(f"Group {index}: semantic audit index is missing or out of order.")
            continue
        checks = audit_group.get("field_checks")
        if not isinstance(checks, list):
            hard.append(f"Group {index}: semantic audit field_checks is missing or malformed.")
            continue
        check_map = {
            str(check.get("field")): check
            for check in checks if isinstance(check, dict) and check.get("field")
        }
        expected = _expected_fields_for_group(group, target_species, target_common_names)
        missing = [field for field in expected if field not in check_map]
        for field in missing:
            candidate = _value(group, field)
            if field in SCOPE_FIELDS:
                hard.append(f"Group {index}, {field}: semantic audit omitted a scope/taxonomy check.")
            else:
                flags.append(_flag(index, field, candidate, "Semantic auditor did not provide a field verdict; candidate retained for human review.", "semantic_audit"))

        for field in expected:
            check = check_map.get(field)
            if not check:
                continue
            verdict = str(check.get("verdict", "")).upper()
            reason = str(check.get("reason") or "No explanation supplied by semantic auditor.")
            if verdict == "SUPPORTED":
                continue
            candidate = _value(group, field)
            if field in SCOPE_FIELDS:
                hard.append(f"Group {index}, {field}: {verdict or 'MISSING'} — {reason}")
            else:
                flags.append(_flag(index, field, candidate, f"Semantic verdict {verdict or 'MISSING'}: {reason}", "semantic_audit"))

        # General group issues that are not tied to scope or experimental design
        # are preserved as review notes. Design-level issues were already hard-gated.
        for message in audit_group.get("issues", []) or []:
            msg = str(message)
            issue_field = _field_from_issue_message(msg)
            if issue_field in SCOPE_FIELDS or any(token in msg.casefold() for token in (
                "non-fish", "focal organism", "ex vivo",
                "in vitro", "in silico", "unclear exposure model",
            )):
                hard.append(f"Group {index}: {msg}")
            elif issue_field:
                flags.append(_flag(
                    index, issue_field, _value(group, issue_field), msg, "semantic_audit"
                ))
            else:
                flags.append(_flag(index, "Treatment_Condition", "", msg, "semantic_audit"))

    # overall_status can be REVIEW_REQUIRED solely because one or more treatment
    # fields are ambiguous/unsupported. Those are now carried as Notes flags.
    if audit.get("overall_status") not in {"PASS", "REVIEW_REQUIRED"}:
        hard.append("Semantic auditor returned an invalid overall_status.")
    if audit.get("overall_status") == "REVIEW_REQUIRED" and not flags and not hard:
        hard.append("Semantic auditor requested review without field-level findings.")
    return not hard, flags, hard


def normalize_blanks_and_collect_flags(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag missing/NR values while preserving the exact extracted cell values."""
    flags: list[dict[str, Any]] = []
    for index, group in enumerate(groups, start=1):
        for field in EXCEL_COLUMNS:
            if field in {"Treatment_ID", "Study_ID", "Species", "Life_Stage", "Notes"}:
                continue
            current = _value(group, field)
            if field == "Particle_Shape" and current.casefold() in {"amorphous", "crystalline", "semi-crystalline", "semicrystalline"}:
                flags.append(_flag(
                    index, field, current,
                    f"The source describes the material as {current!r}; this may refer to bulk material structure rather than geometric particle shape. The original value is preserved for human review.",
                    "domain_interpretation",
                ))
            elif not current:
                flags.append(_flag(
                    index, field, "",
                    "The extracted value is blank. The blank source value is preserved; human review is required to determine whether the information is genuinely unreported or extraction was incomplete.",
                    "missing_value",
                ))
            elif current.casefold() in {"nr", "not reported", "not available", "not stated"}:
                if field == "Co_Exposure_Details" and _value(group, "Co_Exposure").upper() in {"NO", "NR", ""}:
                    continue
                flags.append(_flag(
                    index, field, current,
                    "The extracted value indicates that information was not reported/available. The original value is retained; human review is required.",
                    "missing_value",
                ))
        if not _value(group, "Notes"):
            group["Notes"] = ""
    return flags


def apply_review_flags_to_notes(
    groups: list[dict[str, Any]], flags: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Append concise, field-specific review warnings to the Excel Notes column."""
    grouped: dict[int, list[str]] = {}
    for flag in flags:
        try:
            index = int(flag.get("group_index", 0))
        except (TypeError, ValueError):
            index = 0
        if index < 1 or index > len(groups):
            continue
        field = str(flag.get("field") or "Treatment_Condition")
        candidate = str(flag.get("candidate_value") or "NR").strip()
        reason = re.sub(r"\s+", " ", str(flag.get("reason") or "Needs human review.")).strip()
        if candidate.casefold() in {"nr", "not reported", "not available", "not stated"}:
            line = (
                f"HUMAN REVIEW REQUIRED — {field}: NR (not explicitly reported in the source). "
                f"Reason: {reason}"
            )
        else:
            line = (
                f"HUMAN REVIEW REQUIRED — {field}: candidate '{candidate}' requires verification. "
                f"Reason: {reason}"
            )
        if line not in grouped.setdefault(index, []):
            grouped[index].append(line)
    for index, lines in grouped.items():
        existing = str(groups[index - 1].get("Notes") or "").strip()
        for line in lines:
            if line not in existing:
                existing = f"{existing} | {line}" if existing else line
        groups[index - 1]["Notes"] = existing[:32000]
    return flags


def annotate_groups_for_review(
    groups: list[dict[str, Any]],
    validation: dict[str, Any],
    prior_flags: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Normalize missing values, collect field-level validation flags, and annotate Notes.

    This is used by offline revalidation as well as batch preparation so that
    review warnings survive into JSON/CSV drafts without changing supported values.
    Scope-field quote failures are returned separately as hard issues; this helper
    does not alter the in-vivo/fish import eligibility gate.
    """
    generated_flags = normalize_blanks_and_collect_flags(groups)
    quote_flags, hard_issues = collect_quote_review_flags(validation, groups)
    generated_flags.extend(quote_flags)

    # Deduplicate only identical findings. Distinct reasons for the same field
    # must all survive so that Notes retains the full review history.
    flags: list[dict[str, Any]] = []
    seen: set[tuple[int, str, str, str, str]] = set()
    prior = [flag for flag in (prior_flags or []) if isinstance(flag, dict)]
    prior_fields = set()
    for item in prior:
        try:
            prior_index = int(item.get("group_index", 0))
        except (TypeError, ValueError):
            continue
        prior_fields.add((prior_index, str(item.get("field") or "Treatment_Condition")))
    for flag in [*prior, *generated_flags]:
        if not isinstance(flag, dict):
            continue
        try:
            group_index = int(flag.get("group_index", 0))
        except (TypeError, ValueError):
            continue
        field = str(flag.get("field") or "Treatment_Condition")
        # A specific prior human decision supersedes only the generic missing-value
        # reminder for that same field; independent quote/design reasons are retained.
        if flag.get("source") == "missing_value" and (group_index, field) in prior_fields:
            continue
        key = (
            group_index, field,
            str(flag.get("candidate_value") or ""),
            str(flag.get("reason") or ""),
            str(flag.get("source") or ""),
        )
        if key in seen or group_index < 1 or group_index > len(groups):
            continue
        seen.add(key)
        flags.append(flag)

    apply_review_flags_to_notes(groups, flags)
    return flags, hard_issues


def split_semantic_flags_by_group(flags: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {}
    for flag in flags:
        try:
            index = int(flag.get("group_index", 0))
        except (TypeError, ValueError):
            continue
        if index > 0:
            result.setdefault(index, []).append(flag)
    return result
