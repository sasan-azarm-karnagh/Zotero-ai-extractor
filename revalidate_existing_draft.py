"""Revalidate a saved extraction draft without Gemini, Zotero, or Excel access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from core.semantic_auditor import evaluate_semantic_audit_with_review_policy


def _dedupe_flags(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for flag in flags:
        key = (flag.get("group_index"), flag.get("field"), flag.get("reason"), flag.get("source"))
        if key not in seen:
            seen.add(key)
            result.append(flag)
    return result


def _included_original_indices(draft: dict[str, Any], total_groups: int) -> list[int]:
    """Return 1-based source-group indices retained by the scope filter."""
    scope = draft.get("exposure_scope_filter", {})
    if not isinstance(scope, dict):
        scope = {}
    nested = scope.get("in_vivo_filter", {})
    if not isinstance(nested, dict):
        nested = {}
    raw = nested.get("included_group_indices")
    if not isinstance(raw, list):
        raw = scope.get("included_group_indices")
    if isinstance(raw, list):
        valid = []
        for value in raw:
            if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= total_groups:
                valid.append(value)
        if valid:
            return sorted(set(valid))
    return list(range(1, total_groups + 1))


def revalidate_draft(source: Path, destination: Path) -> dict[str, Any]:
    draft = json.loads(source.read_text(encoding="utf-8"))
    metadata = draft.get("metadata", {})
    response = draft.get("model_response", {})
    # The semantic audit is run against all extracted groups, including out-of-scope
    # groups retained for audit transparency. Validate against that same population.
    all_groups = response.get("all_extracted_groups")
    if not isinstance(all_groups, list) or not all_groups:
        all_groups = response.get("exposure_groups", [])
    audit = draft.get("semantic_audit", {})
    catalog = metadata.get("catalog_metadata_fields", {})
    target_species = str(catalog.get("Species", "NR"))
    target_common_names = str(catalog.get("Common_Name", catalog.get("Common name", "NR")))

    passed, semantic_flags, hard_issues = evaluate_semantic_audit_with_review_policy(
        audit,
        all_groups,
        target_species=target_species,
        target_common_names=target_common_names,
        article_text=None,
        skip_route_traceability=True,
    )

    # Semantic audit indices refer to all_extracted_groups. Remap review flags
    # to the retained Exposure_Groups row indices, as run_batch does.
    retained_original_indices = _included_original_indices(draft, len(all_groups))
    retained_index_by_original = {
        original_index: retained_index
        for retained_index, original_index in enumerate(retained_original_indices, start=1)
    }
    remapped_flags: list[dict[str, Any]] = []
    for flag in semantic_flags:
        item = dict(flag)
        original_index = item.get("group_index")
        if isinstance(original_index, int) and original_index in retained_index_by_original:
            item["group_index"] = retained_index_by_original[original_index]
            remapped_flags.append(item)
        # Findings for excluded groups remain visible in the full semantic_audit,
        # but are not attached to exported Exposure_Groups rows.

    existing_flags = draft.get("human_review_flags", [])
    if not isinstance(existing_flags, list):
        existing_flags = []

    # Remove the legacy synthetic Treatment_Condition flag that older versions
    # used to represent an unexplained article-level REVIEW_REQUIRED status.
    # It is not a real extracted field and must not be written into row Notes.
    legacy_aggregate_flags = [
        flag for flag in existing_flags
        if isinstance(flag, dict)
        and flag.get("source") == "semantic_audit_aggregate"
    ]
    existing_flags = [
        flag for flag in existing_flags
        if not (
            isinstance(flag, dict)
            and flag.get("source") == "semantic_audit_aggregate"
        )
    ]
    draft["human_review_flags"] = _dedupe_flags(
        [*existing_flags, *remapped_flags]
    )

    # Preserve unexplained aggregate status as article-level metadata, never
    # as a fabricated field-level review flag.
    audit_groups = audit.get("groups", []) if isinstance(audit, dict) else []
    has_specific_audit_finding = (
        isinstance(audit, dict)
        and (
            bool(audit.get("design_issues", []))
            or any(
                bool(group.get("issues", []))
                or any(
                    str(check.get("verdict", "")).strip().upper() != "SUPPORTED"
                    for check in group.get("field_checks", [])
                    if isinstance(check, dict)
                )
                for group in audit_groups if isinstance(group, dict)
            )
        )
    )
    if (
        isinstance(audit, dict)
        and audit.get("overall_status") == "REVIEW_REQUIRED"
        and not has_specific_audit_finding
        and not remapped_flags
    ):
        draft["semantic_audit_review_notice"] = (
            "The semantic auditor returned REVIEW_REQUIRED without identifying "
            "a field-level or group-level reason. The extracted data are retained "
            "unchanged; human review is required at the article level."
        )
    elif legacy_aggregate_flags:
        draft["semantic_audit_review_notice"] = (
            "A legacy aggregate semantic-review warning was moved from the "
            "field-level review queue to article-level metadata."
        )

    draft["semantic_audit_passed"] = passed
    draft["semantic_gate_passed_with_review_policy"] = passed
    draft["semantic_audit_issues"] = hard_issues

    # This utility never grants import eligibility. Existing quote/scope/structural
    # findings remain untouched and the output is a separate copy for inspection.
    draft["auto_import_eligible"] = False
    draft["import_result"] = None
    draft["human_review_recommended"] = bool(draft["human_review_flags"]) or not passed
    draft["revalidation"] = {
        "performed": True,
        "method": "saved_semantic_audit_only",
        "gemini_called": False,
        "zotero_accessed": False,
        "excel_accessed": False,
        "quote_validation_recomputed": False,
        "semantic_audit_input_group_count": len(all_groups),
        "retained_group_count": len(retained_original_indices),
        "note": "Saved semantic audit was evaluated against all extracted groups; flags were remapped to retained export rows. Quote and scope validation were preserved; no source PDF text was re-read.",
    }

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return draft


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", help="Path to an existing extraction draft JSON")
    parser.add_argument("--output", help="Output JSON path; defaults to <draft>_revalidated.json")
    args = parser.parse_args()
    source = Path(args.draft).expanduser().resolve()
    destination = Path(args.output).expanduser().resolve() if args.output else source.with_name(source.stem + "_revalidated.json")
    result = revalidate_draft(source, destination)
    print(f"Revalidated draft: {destination}")
    print(f"Study ID: {result.get('metadata', {}).get('study_id', 'NR')}")
    print(f"Semantic gate passed: {result.get('semantic_gate_passed_with_review_policy')}")
    print(f"Human review flags: {len(result.get('human_review_flags', []))}")
    print("Auto-import eligible: False")
    print("Gemini/Zotero/Excel accessed: No")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
