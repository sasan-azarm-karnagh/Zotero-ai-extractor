"""Prepare and run the first Gemini-based Exposure_Groups extraction."""
from __future__ import annotations

from pathlib import Path
import time
from typing import TYPE_CHECKING, Any, Callable

from core.retry_manager import call_with_retry

from core.exposure_schema import EXPOSURE_RESPONSE_SCHEMA, EXTRACTION_FIELDS
from core.extraction_validator import split_pages, validate_groups
from core.evidence_repair import repair_exposure_group_evidence
from core.exposure_scope import filter_in_vivo_groups, filter_catalog_species_groups

if TYPE_CHECKING:
    from core.gemini_client import GeminiJSONClient


def build_extraction_prompt(
    template_path: Path,
    article_text: str,
    article_title: str,
    doi: str,
    study_id: str,
    target_species: str = "NR",
    target_common_names: str = "NR",
) -> str:
    template = template_path.read_text(encoding="utf-8")
    return (
        template.replace("{{ARTICLE_TITLE}}", article_title or "NR")
        .replace("{{DOI}}", doi or "NR")
        .replace("{{STUDY_ID}}", study_id or "UNASSIGNED")
        .replace("{{TARGET_SPECIES}}", target_species or "NR")
        .replace("{{TARGET_COMMON_NAMES}}", target_common_names or "NR")
        .replace("{{ARTICLE_TEXT}}", article_text)
    )



def _extract_complete_groups_from_truncated_json(raw_text: str) -> list[dict[str, Any]]:
    """Recover only fully closed group objects from a truncated JSON response."""
    import json
    import re

    match = re.search(r'"exposure_groups"\s*:\s*\[', raw_text)
    if not match:
        return []
    decoder = json.JSONDecoder()
    cursor = match.end()
    recovered: list[dict[str, Any]] = []
    while cursor < len(raw_text):
        while cursor < len(raw_text) and raw_text[cursor] in " \r\n\t,":
            cursor += 1
        if cursor >= len(raw_text) or raw_text[cursor] == "]":
            break
        try:
            item, end = decoder.raw_decode(raw_text, cursor)
        except json.JSONDecodeError:
            break
        if isinstance(item, dict):
            recovered.append(item)
        cursor = end
    return recovered


def _group_signature(group: dict[str, Any]) -> tuple[str, ...]:
    """Stable treatment signature used only to prevent duplicate continuation rows."""
    fields = (
        "Focal_Organism", "Exposure_Route", "Polymer_Type",
        "Particle_Size_Value", "Particle_Size_Unit", "Particle_Shape",
        "Concentration_Value", "Concentration_Unit",
        "Exposure_Duration_Value", "Exposure_Duration_Unit",
        "Co_Exposure", "Co_Exposure_Details", "Notes",
    )
    return tuple(str(group.get(field, "")).strip().casefold() for field in fields)


def _generate_species_json_with_truncation_recovery(
    client: "GeminiJSONClient",
    prompt: str,
    *,
    max_continuations: int = 2,
) -> dict[str, Any]:
    """Recover complete groups after MAX_TOKENS without discarding partial progress.

    The original prompt is retained. Each continuation is asked only for groups
    not already present in a complete, parseable object from the truncated reply.
    """
    import json
    current_prompt = prompt
    recovered_groups: list[dict[str, Any]] = []
    recovered_notes: list[str] = []
    last_error: Exception | None = None

    for attempt in range(max_continuations + 1):
        try:
            response = client.generate_json(
                current_prompt,
                EXPOSURE_RESPONSE_SCHEMA,
                temperature=0.0,
                max_output_tokens=8192,
            )
            if not isinstance(response.get("exposure_groups", []), list):
                raise ValueError("Gemini response field 'exposure_groups' is not a list.")
            incoming = response.get("exposure_groups", [])
            known = {_group_signature(g) for g in recovered_groups}
            for group in incoming:
                if isinstance(group, dict) and _group_signature(group) not in known:
                    recovered_groups.append(group)
                    known.add(_group_signature(group))
            notes = response.get("review_notes", [])
            if isinstance(notes, list):
                recovered_notes.extend(str(note) for note in notes if note)
            response["exposure_groups"] = recovered_groups
            response["review_notes"] = list(dict.fromkeys(recovered_notes))
            if last_error is not None:
                response["truncation_recovery"] = {
                    "used": True,
                    "recovered_complete_group_count": len(recovered_groups),
                    "continuation_attempts": attempt,
                    "original_finish_reason": getattr(last_error, "finish_reason", None),
                }
            return response
        except Exception as exc:
            finish_reason = getattr(exc, "finish_reason", None)
            raw_response_text = getattr(exc, "raw_response_text", None)
            
            finish_reason_normalized = str(finish_reason or "").upper()

            is_output_truncation = (
                finish_reason_normalized.endswith("MAX_TOKENS")
                or finish_reason_normalized == "LENGTH"
            )

            if not is_output_truncation:
                raise
            last_error = exc
            partial = _extract_complete_groups_from_truncated_json(raw_response_text or "")
            known = {_group_signature(g) for g in recovered_groups}
            for group in partial:
                if _group_signature(group) not in known:
                    recovered_groups.append(group)
                    known.add(_group_signature(group))
            if attempt >= max_continuations or not recovered_groups:
                raise

            current_prompt = (
                prompt
                + "\n\nCONTINUATION / RECOVERY INSTRUCTION:\n"
                + "Your previous response was truncated by the output limit. "
                + "Return ONLY the remaining exposure groups that have not already "
                + "been extracted below. Do not repeat any listed group. "
                + "Use the same article text, evidence rules, and JSON response schema. "
                + "If all relevant groups are already represented, return an empty "
                + "exposure_groups array and any remaining review_notes.\n"
                + "ALREADY EXTRACTED COMPLETE GROUPS (do not repeat):\n"
                + json.dumps(recovered_groups, ensure_ascii=False, separators=(",", ":"))
            )

    if last_error is not None:
        raise last_error
    raise RuntimeError("Unexpected extraction recovery state.")


def _run_single_species_extraction(
    client: "GeminiJSONClient",
    prompt: str,
    article_text: str,
    study_id: str,
    target_species: str = "NR",
    target_common_names: str = "NR",
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = _generate_species_json_with_truncation_recovery(
        client, prompt, max_continuations=2
    )
    groups = result.get("exposure_groups", [])
    if not isinstance(groups, list):
        raise ValueError("Gemini response field 'exposure_groups' is not a list.")

    normalized_groups: list[dict[str, Any]] = []
    review_notes = result.get("review_notes", [])
    if not isinstance(review_notes, list):
        review_notes = [str(review_notes)] if review_notes else []

    for group_index, raw_group in enumerate(groups, start=1):
        if not isinstance(raw_group, dict):
            review_notes.append(f"Group {group_index}: non-object group was omitted from the draft.")
            continue
        group = {
            field: ("" if raw_group.get(field) is None else str(raw_group.get(field, "")).strip())
            for field in EXTRACTION_FIELDS
        }
        # Preserve evidence exactly as returned; it is required for page-level review.
        group["evidence"] = raw_group.get("evidence", [])
        if not isinstance(group["evidence"], list):
            group["evidence"] = []
            review_notes.append(f"Group {group_index}: malformed evidence payload was replaced with an empty list.")

        # Notes are optional. A model-generated summary without its own page-specific
        # quote is not eligible for transfer into the exposure row. Preserve it in
        # review_notes instead of silently losing it or blocking otherwise supported fields.
        note_value = group.get("Notes", "")
        note_has_evidence = any(
            isinstance(item, dict) and item.get("field") == "Notes"
            for item in group["evidence"]
        )
        if note_value and not note_has_evidence:
            review_notes.append(
                f"Group {group_index}: unreferenced model note was omitted from Notes: {note_value}"
            )
            group["Notes"] = ""

        # Treatment_ID is assigned only at the later human-approved workbook merge stage.
        group["Treatment_ID"] = ""
        group["Study_ID"] = study_id or ""
        # NR is the codebook convention for information not reported.
        for field in EXTRACTION_FIELDS:
            if field == "Notes":
                continue
            if not group[field]:
                group[field] = "Unclear" if field in {"Exposure_Model", "Focal_Organism", "Focal_Organism_Class"} else "NR"
        if group.get("Co_Exposure", "").upper() == "NO" and not group.get("Co_Exposure_Details"):
            group["Co_Exposure_Details"] = "NR"
        normalized_groups.append(group)

    result["review_notes"] = review_notes

    # Apply deterministic, source-verifiable repairs before classifying scope.
    # Scope evidence is independently checked for every group; excluded groups
    # remain in the audit JSON but never enter the Exposure_Groups export.
    repair_log = repair_exposure_group_evidence(normalized_groups, article_text)
    result["evidence_repair_log"] = repair_log
    result["all_extracted_groups"] = normalized_groups

    in_vivo_groups, in_vivo_report = filter_in_vivo_groups(normalized_groups, article_text)
    target_groups, target_report = filter_catalog_species_groups(
        in_vivo_groups, article_text, target_species, target_common_names
    )
    unresolved_count = int(in_vivo_report.get("unresolved_group_count", 0)) + int(target_report.get("unresolved_group_count", 0))
    if unresolved_count:
        overall_scope = "REVIEW_REQUIRED"
    elif target_groups:
        overall_scope = "PASS"
    elif in_vivo_report.get("overall_status") == "OUT_OF_SCOPE" or target_report.get("overall_status") == "OUT_OF_SCOPE":
        overall_scope = "OUT_OF_SCOPE"
    else:
        overall_scope = "REVIEW_REQUIRED"
    scope_report = {
        "policy": "IN_VIVO_FISH_STUDY_SPECIES_ONLY",
        "policy_version": "1.3",
        "overall_status": overall_scope,
        "input_group_count": len(normalized_groups),
        "in_vivo_group_count": len(in_vivo_groups),
        "excluded_out_of_scope_group_count": int(in_vivo_report.get("excluded_out_of_scope_group_count", 0)) + int(target_report.get("excluded_non_target_species_group_count", 0)),
        "unresolved_group_count": unresolved_count,
        "issues": [],
        "excluded_groups": in_vivo_report.get("excluded_groups", []) + target_report.get("excluded_groups", []),
        "unresolved_groups": in_vivo_report.get("unresolved_groups", []) + target_report.get("unresolved_groups", []),
        "in_vivo_filter": in_vivo_report,
        "focal_species_filter": target_report,
        "note": "Only page-evidenced In-vivo groups whose focal organism is taxonomically a fish are retained. Focal_Organism is never compared with Studies.Species/Common_Name; Species and Life_Stage are copied verbatim from Studies.",
    }
    result["exposure_groups"] = target_groups
    result["exposure_scope_filter"] = scope_report

    if target_groups:
        validation = validate_groups(target_groups, article_text)
    else:
        validation = {
            "page_count_detected": len(split_pages(article_text)),
            "group_count": 0,
            "groups_with_all_quotes_located": 0,
            "quote_location_pass_count": 0,
            "groups": [],
            "issues": [],
            "overall_status": "NO_IN_VIVO_GROUPS" if scope_report["overall_status"] == "OUT_OF_SCOPE" else "REVIEW_REQUIRED",
            "validation_scope": "No in-vivo groups for a Studies-listed focal species were retained.",
            "semantic_support_verified": False,
        }
    if scope_report["overall_status"] == "REVIEW_REQUIRED":
        validation["overall_status"] = "REVIEW_REQUIRED"
        for unresolved in scope_report.get("unresolved_groups", []):
            validation.setdefault("issues", []).append({
                "group_index": unresolved.get("group_index"),
                "issue": "Exposure-scope classification requires review: " + " | ".join(unresolved.get("issues", [])),
            })
    validation["scope_filter_status"] = scope_report["overall_status"]
    return result, validation



def _split_catalog_values(value: str) -> list[str]:
    """Split multi-species catalog cells; commas are intentionally not separators."""
    import re
    return [part.strip() for part in re.split(r"[;|\n]+", str(value or "")) if part.strip() and part.strip().upper() != "NR"]


def _prompt_for_species(prompt: str, species: str, common_name: str) -> str:
    """Replace the two catalog target lines in an already-rendered prompt."""
    import re
    prompt = re.sub(
        r"(?m)^(Target scientific species from the Studies worksheet \(source of truth\):\s*).*$",
        lambda m: m.group(1) + (species or "NR"), prompt,
    )
    prompt = re.sub(
        r"(?m)^(Target common-name aliases from the Studies worksheet \(source of truth\):\s*).*$",
        lambda m: m.group(1) + (common_name or "NR"), prompt,
    )
    return prompt


def _unique_species_scope_issue_count(report: dict[str, Any]) -> int:
    """Count unresolved and cross-species groups once per species pass.

    Scope-filter entries and merge-gate leakage entries can describe the same
    extracted group. Prefer Treatment_ID when available; otherwise use the
    species-pass group index plus normalized focal-organism label.
    """
    scope = report.get("scope_report", {})
    unresolved = scope.get("unresolved_groups", []) if isinstance(scope, dict) else []
    leakage = report.get("cross_species_groups", [])
    identities: set[tuple[str, ...]] = set()

    def add_identity(item: Any, fallback_index: int) -> None:
        if not isinstance(item, dict):
            identities.add(("index", str(fallback_index)))
            return
        treatment_id = str(item.get("treatment_id", item.get("Treatment_ID", "")) or "").strip().casefold()
        focal = str(item.get("focal_organism", item.get("observed_focal_organism", item.get("Focal_Organism", ""))) or "")
        focal = " ".join(focal.strip().casefold().split())
        group_index = item.get("group_index", fallback_index)
        if treatment_id:
            identities.add(("treatment", treatment_id))
        elif group_index is not None and focal:
            identities.add(("index_focal", str(group_index), focal))
        elif group_index is not None:
            identities.add(("index", str(group_index)))
        else:
            # Last-resort stable identity for malformed diagnostics.
            import json
            identities.add(("payload", json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)))

    for index, item in enumerate(unresolved, start=1):
        add_identity(item, index)
    for index, item in enumerate(leakage, start=1):
        if isinstance(item, dict):
            group = item.get("group")
            if isinstance(group, dict):
                merged = dict(item)
                merged["Focal_Organism"] = group.get("Focal_Organism", item.get("observed_focal_organism", ""))
                merged["Treatment_ID"] = group.get("Treatment_ID", item.get("treatment_id", ""))
                add_identity(merged, int(item.get("group_index", index) or index))
            else:
                add_identity(item, index)
        else:
            add_identity(item, index)
    return len(identities)


def run_extraction(
    client: "GeminiJSONClient",
    prompt: str,
    article_text: str,
    study_id: str,
    target_species: str = "NR",
    target_common_names: str = "NR",
    resume_result: dict[str, Any] | None = None,
    retry_callback: Callable[..., None] | None = None,
    retry_sleep: Callable[[float], None] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Use legacy extraction for one species; resume only failed species in staged runs."""
    species_list = _split_catalog_values(target_species)
    common_names = _split_catalog_values(target_common_names)
    if len(species_list) <= 1:
        return _run_single_species_extraction(
            client, prompt, article_text, study_id, target_species, target_common_names
        )

    all_groups: list[dict[str, Any]] = []
    all_extracted: list[dict[str, Any]] = []
    # Keep exact cross-pass duplicates out of article-level counts while retaining
    # every original payload inside its species report and in this audit collection.
    duplicate_extracted_groups: list[dict[str, Any]] = []
    seen_extracted_fingerprints: dict[str, int] = {}
    species_reports: list[dict[str, Any]] = []
    merged_notes: list[str] = []
    merged_repairs: list[Any] = []
    merged_validation_groups: list[dict[str, Any]] = []
    failures: list[str] = []
    on_retry_failure = retry_callback or (lambda *args: None)
    sleep_for_retry = retry_sleep or time.sleep
    previous_reports = {
        str(item.get("species", "")).strip().casefold(): item
        for item in (resume_result or {}).get("species_extraction_reports", [])
        if isinstance(item, dict)
    }
    previous_all_groups = (resume_result or {}).get("all_extracted_groups", [])

    for index, species in enumerate(species_list):
        common_name = common_names[index] if index < len(common_names) else "NR"
        species_prompt = _prompt_for_species(prompt, species, common_name)
        try:
            prior = previous_reports.get(species.casefold(), {})
            extracted = prior.get("all_extracted_groups") if isinstance(prior, dict) else None
            if not isinstance(extracted, list):
                # Backward compatibility: reuse the complete prior article-level
                # group collection. Do not filter by matching Gemini labels to the
                # Studies species list; exact duplicate payloads are removed below.
                extracted = [dict(group) for group in previous_all_groups if isinstance(group, dict)]
            prior_count = int(prior.get("extracted_group_count", 0) or 0) if isinstance(prior, dict) else 0
            reusable = bool(
                isinstance(prior, dict)
                and prior.get("scope_status") == "PASS"
                and prior_count > 0
                and len(extracted) == prior_count
            )
            if reusable:
                # Re-run deterministic scope and quote checks locally; do not call Gemini.
                from core.exposure_scope import filter_in_vivo_groups, filter_catalog_species_groups
                from core.extraction_validator import validate_groups
                in_vivo, in_vivo_report = filter_in_vivo_groups(extracted, article_text)
                retained, species_scope = filter_catalog_species_groups(in_vivo, article_text, species, common_name)
                unresolved = int(in_vivo_report.get("unresolved_group_count", 0)) + int(species_scope.get("unresolved_group_count", 0))
                scope_status = "REVIEW_REQUIRED" if unresolved else ("PASS" if retained else "OUT_OF_SCOPE")
                scope = {
                    "policy": "IN_VIVO_FISH_STUDY_SPECIES_ONLY", "policy_version": "1.3-multi-species",
                    "overall_status": scope_status,
                    "input_group_count": len(extracted), "in_vivo_group_count": len(in_vivo),
                    "excluded_out_of_scope_group_count": int(in_vivo_report.get("excluded_out_of_scope_group_count", 0)) + int(species_scope.get("excluded_non_target_species_group_count", 0)),
                    "unresolved_group_count": unresolved,
                    "excluded_groups": in_vivo_report.get("excluded_groups", []) + species_scope.get("excluded_groups", []),
                    "unresolved_groups": in_vivo_report.get("unresolved_groups", []) + species_scope.get("unresolved_groups", []),
                    "in_vivo_filter": in_vivo_report, "focal_species_filter": species_scope,
                }
                validation = validate_groups(retained, article_text) if retained else {
                    "page_count_detected": len(split_pages(article_text)), "group_count": 0,
                    "groups_with_all_quotes_located": 0, "quote_location_pass_count": 0,
                    "groups": [], "issues": [], "overall_status": "REVIEW_REQUIRED",
                    "validation_scope": "No retained groups in cached species checkpoint.",
                    "semantic_support_verified": False,
                }
                result = {
                    "all_extracted_groups": extracted, "exposure_groups": retained,
                    "review_notes": prior.get("review_notes", []),
                    "evidence_repair_log": prior.get("evidence_repair_log", []),
                    "exposure_scope_filter": scope,
                }
            else:
                # Retry transient API failures at species scope. This is essential:
                # the per-species exception handler below intentionally preserves
                # successful species, so a study-level retry cannot see this error.
                result, validation = call_with_retry(
                    lambda: _run_single_species_extraction(
                        client, species_prompt, article_text, study_id, species, common_name
                    ),
                    on_retry_failure,
                    sleep_for_retry,
                )
            extracted = result.get("all_extracted_groups", [])
            retained = result.get("exposure_groups", [])
            if not isinstance(extracted, list):
                extracted = []
            if not isinstance(retained, list):
                retained = []

            # Merge groups without comparing Gemini Focal_Organism labels to the
            # Studies species list or to the species pass currently being processed.
            # Only malformed/ambiguous focal labels remain a scope-review issue;
            # exact duplicate payloads across extraction passes are deduplicated.
            import hashlib
            import json
            accepted_extracted = []
            cross_species_groups = []  # retained for backward-compatible report schema; always empty
            ambiguous_focal_organism_groups = []
            cross_species_fingerprints = set()
            ambiguous_fingerprints = set()

            def _payload_fingerprint(group: Any) -> str:
                canonical = json.dumps(group, ensure_ascii=False, sort_keys=True, default=str)
                return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

            def _ambiguous_focal(group: Any) -> bool:
                if not isinstance(group, dict):
                    return True
                focal_label = " ".join(
                    str(group.get("Focal_Organism", "") or "").strip().casefold().split()
                )
                return not focal_label or focal_label in {"nr", "unclear", "not reported"}

            for group_index, group in enumerate(extracted, start=1):
                fingerprint = _payload_fingerprint(group)
                if _ambiguous_focal(group):
                    ambiguous_fingerprints.add(fingerprint)
                    ambiguous_focal_organism_groups.append({
                        "group_index": group_index,
                        "expected_species": species,
                        "expected_common_name": common_name,
                        "observed_focal_organism": str(group.get("Focal_Organism", "") or "") if isinstance(group, dict) else "",
                        "reason": "Focal_Organism is missing, NR, unclear, unsupported, or the group is not a JSON object.",
                        "group": group,
                    })
                    continue
                if fingerprint in seen_extracted_fingerprints:
                    duplicate_extracted_groups.append({
                        "group": group,
                        "duplicate_of_unique_group_index": seen_extracted_fingerprints[fingerprint],
                        "returned_during_species_extraction": species,
                        "reason": "Exact duplicate payload returned by more than one species-specific extraction pass.",
                    })
                else:
                    accepted_extracted.append(group)
                    all_extracted.append(group)
                    seen_extracted_fingerprints[fingerprint] = len(all_extracted)

            accepted_retained = []
            seen_retained_fingerprints = {
                _payload_fingerprint(item) for item in all_groups if isinstance(item, dict)
            }
            for retained_index, group in enumerate(retained, start=1):
                fingerprint = _payload_fingerprint(group)
                if _ambiguous_focal(group):
                    if fingerprint not in ambiguous_fingerprints:
                        ambiguous_fingerprints.add(fingerprint)
                        ambiguous_focal_organism_groups.append({
                            "group_index": retained_index,
                            "expected_species": species,
                            "expected_common_name": common_name,
                            "observed_focal_organism": str(group.get("Focal_Organism", "") or "") if isinstance(group, dict) else "",
                            "reason": "Retained group has no explicit, supported focal-organism label.",
                            "group": group,
                            "source_list": "exposure_groups",
                        })
                    continue
                if fingerprint in seen_retained_fingerprints:
                    continue
                accepted_retained.append(group)
                all_groups.append(group)
                seen_retained_fingerprints.add(fingerprint)

            merged_notes.extend(result.get("review_notes", []))
            merged_repairs.extend(result.get("evidence_repair_log", []))
            merged_validation_groups.extend(validation.get("groups", []))
            scope = result.get("exposure_scope_filter", {})
            report = {
                "species": species,
                "common_name": common_name,
                "group_count": len(retained),
                # Raw model output (including mismatches) is retained for audit.
                "extracted_group_count": len(extracted),
                "accepted_extracted_group_count": len(accepted_extracted),
                "accepted_retained_group_count": len(accepted_retained),
                "scope_status": scope.get("overall_status", "REVIEW_REQUIRED"),
                "validation_status": validation.get("overall_status", "REVIEW_REQUIRED"),
                "validation": validation,
                "scope_report": scope,
                # Species-level payloads make future retries independent: successful
                # species can be reused without another Gemini request.
                # Raw species-pass output remains available for audit/retries.
                # Only accepted_extracted_groups contributes to article totals.
                "all_extracted_groups": extracted,
                "accepted_extracted_groups": accepted_extracted,
                "cross_species_groups": cross_species_groups,
                "cross_species_leakage_count": len(cross_species_fingerprints),
                "ambiguous_focal_organism_groups": ambiguous_focal_organism_groups,
                "ambiguous_focal_organism_count": len(ambiguous_fingerprints),
                "retained_groups": retained,
                "accepted_retained_groups": accepted_retained,
                "review_notes": result.get("review_notes", []),
                "evidence_repair_log": result.get("evidence_repair_log", []),
                "truncation_recovery": result.get("truncation_recovery"),
                "resumed_from_checkpoint": reusable,
            }
            if not retained:
                report["failure"] = "No retained exposure groups were returned for this target species."
                failures.append(species + ": no retained groups")
            if ambiguous_focal_organism_groups:
                failures.append(
                    species + ": ambiguous Focal_Organism detected ("
                    + str(len(ambiguous_fingerprints)) + " group(s)); human review required"
                )
            if scope.get("overall_status") == "REVIEW_REQUIRED":
                failures.append(species + ": exposure scope requires review")
            # Quote-location REVIEW_REQUIRED is retained as human-review metadata;
            # it does not make an otherwise eligible species pass fail.
            species_reports.append(report)
        except Exception as exc:
            # Do not lose successful species when another model call fails.
            message = f"{species}: {type(exc).__name__}: {exc}"
            failures.append(message)
            species_reports.append({
                "species": species, "common_name": common_name,
                "group_count": 0, "extracted_group_count": 0,
                "scope_status": "REVIEW_REQUIRED", "validation_status": "REVIEW_REQUIRED",
                "failure": message,
            })
            merged_notes.append("Species-specific extraction failed; human review required: " + message)

    # Re-index validation group records consistently with the merged retained rows.
    status = "REVIEW_REQUIRED" if failures or len(species_reports) != len(species_list) else "PASS"
    result = {
        "exposure_groups": all_groups,
        "all_extracted_groups": all_extracted,
        "duplicate_extracted_groups": duplicate_extracted_groups,
        "review_notes": merged_notes,
        "evidence_repair_log": merged_repairs,
        "species_extraction_reports": species_reports,
        "multi_species_extraction": True,
        "multi_species_status": status,
        "multi_species_issues": failures,
        "exposure_scope_filter": {
            "policy": "IN_VIVO_FISH_STUDY_SPECIES_ONLY",
            "policy_version": "1.3-multi-species",
            "overall_status": status,
            "input_group_count": len(all_extracted),
            "duplicate_extracted_group_count": len(duplicate_extracted_groups),
            "in_vivo_group_count": len(all_groups),
            "excluded_out_of_scope_group_count": sum(
                int(r.get("scope_report", {}).get("excluded_out_of_scope_group_count", 0)) for r in species_reports
            ),
            # A cross-species group may also appear in scope_report.unresolved_groups.
            # Count the union per species pass so overlapping diagnostics are not doubled.
            "unresolved_group_count": sum(
                _unique_species_scope_issue_count(r) for r in species_reports
            ),
            "cross_species_leakage_count": 0,

            "ambiguous_focal_organism_count": sum(
                int(r.get("ambiguous_focal_organism_count", 0)) for r in species_reports
            ),
            "species_reports": species_reports,
            "issues": failures,
        },
    }
    quote_review_required = any(
        not isinstance(group_validation, dict)
        or group_validation.get("status") not in {"PASS", "QUOTE_LOCATION_PASS"}
        for group_validation in merged_validation_groups
    )
    validation = {
        "page_count_detected": len(split_pages(article_text)),
        "group_count": len(all_groups),
        "groups_with_all_quotes_located": sum(1 for g in merged_validation_groups if g.get("status") in {"PASS", "QUOTE_LOCATION_PASS"}),
        "quote_location_pass_count": sum(1 for g in merged_validation_groups if g.get("status") in {"PASS", "QUOTE_LOCATION_PASS"}),
        "groups": merged_validation_groups,
        "issues": [{"issue": issue} for issue in failures],
        "overall_status": "REVIEW_REQUIRED" if (quote_review_required or failures) else "QUOTE_LOCATION_PASS",
        "validation_scope": "Independent species-specific extraction and validation.",
        "semantic_support_verified": False,
        "species_validations": species_reports,
        "multi_species_status": status,
    }
    return result, validation
