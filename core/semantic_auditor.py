"""Second-pass semantic audit used as a fail-closed auto-import gate."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from core.exposure_schema import INTERNAL_MODEL_FIELDS, MODEL_FIELDS
from core.exposure_scope import normalize_exposure_model, OUT_OF_SCOPE_MODELS

if TYPE_CHECKING:
    from core.gemini_client import GeminiJSONClient


FIELD_VERDICTS = ["SUPPORTED", "UNSUPPORTED", "AMBIGUOUS"]
# Notes remains an extraction/export field, but is contextual documentation rather than
# a field that requires an independent semantic verdict.
AUDITABLE_MODEL_FIELDS = [field for field in MODEL_FIELDS if field != "Notes"]
SEMANTIC_FIELDS = AUDITABLE_MODEL_FIELDS + INTERNAL_MODEL_FIELDS
SEMANTIC_AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "overall_status": {"type": "string", "enum": ["PASS", "REVIEW_REQUIRED"]},
        "design_status": {"type": "string", "enum": ["PASS", "REVIEW_REQUIRED"]},
        "design_issues": {"type": "array", "items": {"type": "string"}},
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "group_index": {"type": "integer"},
                    "status": {"type": "string", "enum": ["PASS", "REVIEW_REQUIRED"]},
                    "field_checks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string", "enum": SEMANTIC_FIELDS},
                                "verdict": {"type": "string", "enum": FIELD_VERDICTS},
                                "reason": {"type": "string"},
                                "evidence_quote": {"type": "string"},
                                "evidence_page": {"type": "integer"},
                            },
                            "required": ["field", "verdict", "reason"],
                        },
                    },
                    "issues": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["group_index", "status", "field_checks", "issues"],
            },
        },
    },
    "required": ["overall_status", "design_status", "design_issues", "groups"],
}


def _expected_fields_for_group(
    group: dict[str, Any], target_species: str = "NR", target_common_names: str = "NR"
) -> list[str]:
    """Audit taxonomic class for every group; treatment fields for all in-vivo fish groups."""
    fields = ["Exposure_Model", "Focal_Organism", "Focal_Organism_Class"]
    fish_class = str(group.get("Focal_Organism_Class", "Unclear")).strip().casefold()
    if normalize_exposure_model(group.get("Exposure_Model")) == "In vivo" and fish_class == "fish":
        fields.extend(
            field for field in AUDITABLE_MODEL_FIELDS
            if str(group.get(field, "")).strip()
            and str(group.get(field, "")).strip().upper() != "NR"
        )
    return fields


def validate_exposure_route_support(
    group: dict[str, Any],
    check: dict[str, Any],
    article_text: str | None,
) -> tuple[bool, str]:
    """Validate traceability of a SUPPORTED Exposure_Route claim.

    This verifies quote/page/evidence traceability only. It does not
    independently determine whether the quote semantically proves the route.
    """
    route_value = str(group.get("Exposure_Route") or "").strip()

    # NR and blank values are deliberately outside this guard.
    if not route_value or route_value.casefold() == "nr":
        return True, "Exposure_Route is NR; evidence guard is not applicable."

    if not isinstance(check, dict):
        return False, "Exposure_Route field check is missing or invalid."

    quote = str(check.get("evidence_quote") or "").strip()
    if not quote:
        return False, "Semantic auditor supplied no evidence_quote."

    page = check.get("evidence_page")
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return False, "Semantic auditor supplied no valid evidence_page."

    if not isinstance(article_text, str) or not article_text.strip():
        return False, "Article text is unavailable; route support cannot be verified."

    # Lazy import avoids a module-level dependency/circular import.
    from core.extraction_validator import _normalize_for_match, split_pages

    pages = split_pages(article_text)
    page_text = pages.get(page)
    if page_text is None:
        return False, f"Article text does not contain page {page}."

    normalized_quote = _normalize_for_match(quote)
    if not normalized_quote:
        return False, "Evidence quote is empty after normalization."

    if normalized_quote not in _normalize_for_match(page_text):
        return False, f"Evidence quote was not found on article page {page}."

    evidence_items = group.get("evidence")
    if not isinstance(evidence_items, list):
        return False, "Group has no field-specific evidence list."

    matching_evidence = [
        item for item in evidence_items
        if isinstance(item, dict)
        and item.get("field") == "Exposure_Route"
        and item.get("page") == page
        and str(item.get("quote") or "").strip()
        and _normalize_for_match(str(item.get("quote") or "")) == normalized_quote
    ]

    if not matching_evidence:
        return False, (
            "Auditor quote does not match page-specific Exposure_Route "
            "evidence stored for this group."
        )

    return True, "Exposure_Route evidence traceability verified."


def build_semantic_audit_prompt(
    article_text: str,
    article_title: str,
    doi: str,
    study_id: str,
    groups: list[dict[str, Any]],
    target_species: str = "NR",
    target_common_names: str = "NR",
) -> str:
    import json

    return f"""ROLE
You are an independent second-pass scientific auditor for an aquatic ecotoxicology systematic review.
You are NOT the extractor. Audit the extracted groups against the complete article text and page-specific evidence. Do not use outside knowledge and do not rewrite the records.

ARTICLE
Title: {article_title}
DOI: {doi or 'NR'}
Study_ID: {study_id}
Studies.Species and Studies.Common_Name are authoritative workbook metadata. Do not compare them with Focal_Organism or use them to reject any extracted group.

SCOPE POLICY — IN VIVO FISH ONLY
The review includes only experiments in which an intact living FISH (or fish embryo/larva) itself was exposed to the plastic particles. Other animal species (invertebrates, amphibians, reptiles, birds, mammals, etc.) are non-fish and must be excluded when they are the focal exposed organism.
- Exposure_Model = In vivo: plastic is administered to an intact living organism, including dietary, waterborne/immersion, injection, gavage, or other whole-organism exposure.
- Exposure_Model = Ex vivo: an isolated organ or tissue is directly exposed to particles outside the intact organism (for example, an isolated heart).
- Exposure_Model = In vitro: isolated cells/cell lines/cell cultures are directly exposed to particles.
- Exposure_Model = In silico: purely computational/modelled exposure with no physical organism exposure.
- Exposure_Model = Unclear: evidence does not establish which of the above applies.
CRITICAL DISTINCTION: if an intact fish/animal was exposed in vivo and its tissues, organs, cells, enzymes, or biomarkers were later sampled and analysed in a laboratory, Exposure_Model remains In vivo. The downstream analytical assay does NOT turn the original exposure into ex vivo or in vitro.
Ex vivo, in vitro, and in silico groups are retained only for internal scope reporting and MUST NOT be exported to Exposure_Groups. Unclear classifications block automatic import.

AUDIT RULES
1. Independently audit Exposure_Model, Focal_Organism, and Focal_Organism_Class for EVERY input group. Focal_Organism must identify the organism actually exposed and whose response is being investigated. Focal_Organism_Class must be exactly Fish, Non-fish, or Unclear based on taxonomy (not merely aquatic habitat). Fish includes bony fish, cartilaginous fish, jawless fish, and their embryos/larvae. Daphnia, Corbicula/clams, molluscs, crustaceans, amphibians, reptiles, birds, and mammals are Non-fish. Uncertain taxonomy is Unclear and blocks import.
2. For every group, audit Focal_Organism against the article and classify its taxonomy. Never compare Gemini's Focal_Organism with Studies.Species or Studies.Common_Name; those workbook fields are authoritative metadata and must not be used to reject groups. A non-fish species is excluded even if it appears in a mixed-species paper/catalog. If a non-fish organism (e.g., Daphnia) is present as prey/biotic interaction while a fish is the organism whose exposure/response is being studied, Focal_Organism remains the fish and the fish + MP treatment remains eligible.
3. For every In vivo group whose Focal_Organism_Class=Fish, audit every populated, non-NR treatment field: Exposure_Route, Polymer_Type, particle size/value/unit/shape, administered particle concentration/value/unit, exposure duration/value/unit, Co_Exposure, and Co_Exposure_Details. Notes is contextual documentation and must not receive an independent field_check. Species and Life_Stage are catalog-derived and must not be checked against the article.
4. For a Non-fish focal organism or an Ex vivo, In vitro, or In silico group, audit only Exposure_Model, Focal_Organism, and Focal_Organism_Class; do not audit its treatment fields for workbook import. Do not issue findings about the remaining treatment columns for these groups because they are excluded from the workbook export under the user's scope policy.
5. For scope/taxonomy fields (Exposure_Model, Focal_Organism, Focal_Organism_Class), remain strict: mark SUPPORTED only with direct article support; unclear scope/taxonomy is a hard review issue. For treatment fields, mark AMBIGUOUS when multiple interpretations are plausible and UNSUPPORTED when the evidence does not directly support the provisional candidate. Give the most plausible article-grounded candidate/reason in the explanation; the application will retain the extracted candidate and append HUMAN REVIEW REQUIRED to Notes rather than discarding the whole group.
6. Distinguish administered particle concentration from stock-suspension/characterization concentrations and from co-agent concentration. Concentration_Value/Unit must represent the MP/NP dose; co-agent dose belongs only in Co_Exposure_Details.
7. Distinguish experimental exposure duration from interim sampling timepoints. Check that separately listed arms are independently assigned treatment groups. Genuine preliminary/range-finding/dose-finding particle exposures in intact organisms are in scope.
8. Check that particle-free controls and co-agent-only controls are excluded from input groups. Preserve distinct pristine/aged/weathered/coated particle variants; use Notes as contextual information to verify that variants remain distinguishable while Polymer_Type retains the base polymer acronym. Do not emit a separate Notes field_check.
9. Co_Exposure is YES only if another active agent is co-administered with or bound/coated onto the particle condition; NO only when particle-only treatment is clear; otherwise NR. Co_Exposure_Details must be NR when Co_Exposure is NO or NR. Do not treat solvent-only control preparation as a co-exposure.
10. Never infer particle shape, units, or missing values. Use nominal starting particle size when both nominal and DLS/hydrodynamic measurements are reported, unless a distinct coated/corona complex is the administered particle form and its post-coating size is explicitly reported.
11. EXPOSURE ROUTE — STRICT STUDY-SPECIFIC EVIDENCE:
Waterborne and Dietary are both recognized standard exposure routes in aquatic ecotoxicology. However, their general scientific validity or common use does not establish that either route was used in a specific study.
- Mark Exposure_Route as SUPPORTED only when direct, study-specific evidence in the article establishes the actual exposure route.
- Do not infer Waterborne from immersion practices, aquatic housing conditions, waterborne particle preparation, organism type, or typical fish/embryo experimental protocols.
- Do not infer Dietary from routine feeding practices, feed preparation, or the fact that fish were maintained and fed during the experiment.
- General scientific knowledge, customary laboratory procedures, and standard experimental protocols are not evidence of the route used in a specific study.
- Whenever Exposure_Route is marked SUPPORTED, provide evidence_quote containing the exact supporting article excerpt and evidence_page containing its page number.
- If the supplied article text does not establish the actual route, retain NR as the candidate and mark the field AMBIGUOUS or UNSUPPORTED, explaining that study-specific evidence is insufficient. This requires human review.
12. Check duplicate/conflicting groups and completeness of the design. Missing or possibly omitted exposure arms, duplicate/conflicting treatment groups, and other design-completeness concerns are review warnings, not reasons to discard otherwise eligible In-vivo fish exposure rows; report them in design_issues so the application can add HUMAN REVIEW REQUIRED to Notes. Only uncertainty about the eligibility-defining scope/taxonomy fields (Exposure_Model, Focal_Organism, Focal_Organism_Class) remains a hard gate. Suspicious/ambiguous treatment fields (route, polymer, size, shape, concentration, duration, or co-exposure) are soft review flags: keep the extracted candidate or NR, and explain precisely what a human should verify. Do not claim certainty beyond direct textual support.
13. Species and Life_Stage are copied from the Studies worksheet. Do not raise conflicts for them and do not request article-based evidence for them.

OUTPUT
Return only the JSON object matching the schema. Include exactly one audit object per input group, preserving order and group_index starting at 1. Every group must include Exposure_Model, Focal_Organism, and Focal_Organism_Class field_checks. For every In-vivo group classified as Fish, include a field_check for every populated, non-NR auditable treatment field. Notes is contextual only and must not receive a field_check. For Non-fish and excluded-scope groups, include ONLY the three scope/taxonomy field_checks. For Unclear, mark Exposure_Model AMBIGUOUS or UNSUPPORTED and explain why.
For every Exposure_Route field_check marked SUPPORTED, include evidence_quote and evidence_page. The quote must be an exact excerpt from the supplied article text and must directly establish the study-specific exposure route. Never use general scientific knowledge as a substitute for this evidence.

OUTPUT COMPACTNESS RULES — IMPORTANT

Keep the JSON output concise without omitting any required checks or information.

1. For every SUPPORTED field, provide a brief reason in one short sentence. Avoid repeating the extracted value or restating the article.
2. For AMBIGUOUS or UNSUPPORTED fields, provide one concise, article-grounded explanation identifying the uncertainty or missing support. Do not omit the reason.
3. Keep design_issues and group issues concise. Report each distinct concern only once.
4. Do not include lengthy explanations, general scientific background, recommendations, or redundant summaries.
5. Do not omit any required group, field_check, verdict, status, or issue.
6. For SUPPORTED Exposure_Route, preserve the exact supporting evidence_quote and evidence_page. Never shorten or paraphrase the required quotation.
7. Preserve all existing scope, taxonomy, treatment-field, and experimental-design audit requirements.


EXTRACTED RECORDS (JSON)
{json.dumps(groups, ensure_ascii=False, indent=2)}

FULL ARTICLE TEXT
<<<BEGIN ARTICLE TEXT>>>
{article_text}
<<<END ARTICLE TEXT>>>
"""


def evaluate_semantic_audit(
    audit: dict[str, Any],
    groups: list[dict[str, Any]],
    target_species: str = "NR",
    target_common_names: str = "NR",
    *,
    article_text: str | None = None,
) -> tuple[bool, list[str]]:
    """Fail closed unless scope and all in-vivo group fields are semantically supported."""
    issues: list[str] = []
    if audit.get("overall_status") != "PASS":
        issues.append("Semantic auditor did not return overall_status=PASS.")
    if audit.get("design_status") != "PASS":
        issues.append("Experimental-design audit did not pass.")
    for item in audit.get("design_issues", []) or []:
        issues.append(f"Design: {item}")

    audit_groups = audit.get("groups")
    if not isinstance(audit_groups, list) or len(audit_groups) != len(groups):
        issues.append(
            f"Semantic audit group count mismatch: expected {len(groups)}, "
            f"received {len(audit_groups) if isinstance(audit_groups, list) else 'invalid'}."
        )
        return False, issues

    for index, (group, audit_group) in enumerate(zip(groups, audit_groups), start=1):
        if not isinstance(audit_group, dict) or audit_group.get("group_index") != index:
            issues.append(f"Group {index}: semantic audit index is missing or out of order.")
            continue
        if audit_group.get("status") != "PASS":
            issues.append(f"Group {index}: semantic auditor marked this group REVIEW_REQUIRED.")
        for message in audit_group.get("issues", []) or []:
            issues.append(f"Group {index}: {message}")

        checks = audit_group.get("field_checks")
        if not isinstance(checks, list):
            issues.append(f"Group {index}: field_checks is not a list.")
            continue
        check_map = {
            str(check.get("field")): check
            for check in checks if isinstance(check, dict) and check.get("field")
        }
        expected_fields = _expected_fields_for_group(group, target_species, target_common_names)
        scope_model = normalize_exposure_model(group.get("Exposure_Model"))
        fish_class = str(group.get("Focal_Organism_Class", "Unclear")).strip().casefold()
        if fish_class not in {"fish", "non-fish"}:
            issues.append(f"Group {index}: Focal_Organism_Class is unclear and cannot pass the fish-only gate.")
        if scope_model == "Unclear":
            issues.append(f"Group {index}: Exposure_Model is unclear and cannot pass the scope gate.")
        missing = [field for field in expected_fields if field not in check_map]
        if missing:
            issues.append(f"Group {index}: semantic audit omitted field(s): {', '.join(missing)}.")
        for field in expected_fields:
            check = check_map.get(field)
            if not check:
                continue

            if check.get("verdict") == "SUPPORTED" and field == "Exposure_Route":
                route_valid, route_reason = validate_exposure_route_support(
                    group, check, article_text
                )
                if not route_valid:
                    issues.append(
                        f"Group {index}, Exposure_Route: "
                        f"SUPPORT EVIDENCE INVALID — {route_reason}"
                    )
                    continue

            if check.get("verdict") != "SUPPORTED":
                reason = str(check.get("reason") or "No reason supplied.")
                issues.append(f"Group {index}, {field}: {check.get('verdict')} — {reason}")

        # For excluded groups, do not allow the model to introduce unrelated field checks.
        if scope_model in OUT_OF_SCOPE_MODELS or fish_class == "non-fish":
            unexpected = sorted(set(check_map).difference({"Exposure_Model", "Focal_Organism", "Focal_Organism_Class"}))
            if unexpected:
                issues.append(
                    f"Group {index}: excluded {scope_model} group has unexpected treatment-field audits: "
                    + ", ".join(unexpected)
                )

    return not issues, issues


# Bump this whenever the semantic-audit response structure or orchestration changes.
SEMANTIC_AUDIT_VERSION = 2
DEFAULT_SEMANTIC_AUDIT_CHUNK_SIZE = 3


def _group_chunk_schema() -> dict[str, Any]:
    """Schema for a bounded per-group audit; design-level fields are audited separately."""
    return {
        "type": "object",
        "properties": {
            "groups": SEMANTIC_AUDIT_SCHEMA["properties"]["groups"],
        },
        "required": ["groups"],
    }


def _design_audit_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "design_status": {"type": "string", "enum": ["PASS", "REVIEW_REQUIRED"]},
            "design_issues": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["design_status", "design_issues"],
    }


def _validate_group_chunk(
    payload: Any,
    chunk_groups: list[dict[str, Any]],
    global_indices: list[int],
    target_species: str,
    target_common_names: str,
    article_text: str,
) -> list[dict[str, Any]]:
    """Validate chunk structure and exact group coverage before aggregation."""
    if not isinstance(payload, dict) or not isinstance(payload.get("groups"), list):
        raise ValueError("Semantic group-chunk response is missing its groups array.")
    returned = payload["groups"]
    if len(returned) != len(chunk_groups):
        raise ValueError(
            f"Semantic group-chunk count mismatch: expected {len(chunk_groups)}, received {len(returned)}."
        )

    normalized: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    for local_index, (item, group, expected_index) in enumerate(
        zip(returned, chunk_groups, global_indices), start=1
    ):
        if not isinstance(item, dict):
            raise ValueError(f"Semantic chunk item {local_index} is not an object.")
        actual_index = item.get("group_index")
        if isinstance(actual_index, bool) or actual_index != expected_index:
            raise ValueError(
                f"Semantic chunk group index mismatch: expected global index {expected_index}, received {actual_index!r}."
            )
        if actual_index in seen_indices:
            raise ValueError(f"Semantic chunk returned duplicate group_index={actual_index}.")
        seen_indices.add(actual_index)
        if item.get("status") not in {"PASS", "REVIEW_REQUIRED"}:
            raise ValueError(f"Group {expected_index}: invalid semantic status {item.get('status')!r}.")
        checks = item.get("field_checks")
        if not isinstance(checks, list):
            raise ValueError(f"Group {expected_index}: field_checks is missing or malformed.")
        check_map: dict[str, dict[str, Any]] = {}
        for check in checks:
            if not isinstance(check, dict) or not isinstance(check.get("field"), str):
                raise ValueError(f"Group {expected_index}: malformed field check.")
            field = check["field"]
            if field in check_map:
                raise ValueError(f"Group {expected_index}: duplicate field check for {field}.")
            if field not in SEMANTIC_FIELDS:
                raise ValueError(f"Group {expected_index}: unexpected field check {field!r}.")
            if check.get("verdict") not in FIELD_VERDICTS or not isinstance(check.get("reason"), str):
                raise ValueError(f"Group {expected_index}, {field}: malformed verdict/reason.")
            check_map[field] = check

        expected_fields = _expected_fields_for_group(group, target_species, target_common_names)
        required_scope = {"Exposure_Model", "Focal_Organism", "Focal_Organism_Class"}
        missing_scope = sorted(required_scope.difference(check_map))
        if missing_scope:
            raise ValueError(
                f"Group {expected_index}: missing mandatory scope/taxonomy checks: {', '.join(missing_scope)}."
            )
        scope_model = normalize_exposure_model(group.get("Exposure_Model"))
        fish_class = str(group.get("Focal_Organism_Class", "Unclear")).strip().casefold()
        if scope_model in OUT_OF_SCOPE_MODELS or fish_class == "non-fish":
            unexpected = sorted(set(check_map).difference(required_scope))
            if unexpected:
                raise ValueError(
                    f"Group {expected_index}: excluded group has unexpected treatment checks: {', '.join(unexpected)}."
                )
        # Missing treatment checks are intentionally retained as review flags by the
        # existing review policy; missing scope checks above remain a hard failure.
        if not isinstance(item.get("issues", []), list):
            raise ValueError(f"Group {expected_index}: issues must be a list.")
        clean = dict(item)
        clean["group_index"] = expected_index
        if clean["status"] == "REVIEW_REQUIRED" and not clean["issues"]:
            clean["issues"] = ["Semantic auditor marked this group REVIEW_REQUIRED; human review is required."]
        normalized.append(clean)

    if seen_indices != set(global_indices):
        raise ValueError("Semantic group chunk did not provide exact, unique index coverage.")
    return normalized


def _build_design_audit_prompt(
    article_text: str,
    article_title: str,
    doi: str,
    study_id: str,
    groups: list[dict[str, Any]],
) -> str:
    import json
    return f"""You are an independent scientific auditor of the COMPLETE experimental design in an aquatic ecotoxicology article.
Audit only study-wide design completeness: potentially omitted exposure arms, particle-free controls incorrectly represented as exposed groups, duplicate/conflicting arms, and whether distinct treatment arms remain distinguishable. Do not re-audit field-level values, scope, taxonomy, route, or individual evidence. Do not invent missing arms. Report uncertainty as REVIEW_REQUIRED with concise, article-grounded design_issues; otherwise PASS with an empty list.

ARTICLE
Title: {article_title}
DOI: {doi or 'NR'}
Study_ID: {study_id}

ALL EXTRACTED GROUPS (complete set; preserve original order):
{json.dumps(groups, ensure_ascii=False, indent=2)}

FULL ARTICLE TEXT
<<<BEGIN ARTICLE TEXT>>>
{article_text}
<<<END ARTICLE TEXT>>>

Return only the required JSON object. Do not omit the design status or design issues array."""


def run_semantic_audit(
    client: "GeminiJSONClient",
    article_text: str,
    article_title: str,
    doi: str,
    study_id: str,
    groups: list[dict[str, Any]],
    target_species: str = "NR",
    target_common_names: str = "NR",
    *,
    chunk_size: int = DEFAULT_SEMANTIC_AUDIT_CHUNK_SIZE,
) -> tuple[dict[str, Any], bool, list[str]]:
    """Audit groups in bounded chunks, then run one separate whole-study design audit.

    The returned object retains the legacy aggregate schema so downstream validators
    and saved-draft tooling remain compatible. No partial result is returned if any
    chunk or the global design audit is malformed.
    """
    if not isinstance(groups, list):
        raise TypeError("groups must be a list.")
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 1:
        raise ValueError("chunk_size must be a positive integer.")
    if not groups:
        audit = {"overall_status": "PASS", "design_status": "PASS", "design_issues": [], "groups": []}
        passed, issues = evaluate_semantic_audit(
            audit, groups, target_species, target_common_names, article_text=article_text
        )
        return audit, passed, issues

    aggregated_groups: list[dict[str, Any]] = []
    for offset in range(0, len(groups), chunk_size):
        chunk = groups[offset:offset + chunk_size]
        indices = list(range(offset + 1, offset + len(chunk) + 1))
        prompt_groups = []
        for global_index, group in zip(indices, chunk):
            prompt_group = dict(group)
            prompt_group["__semantic_group_index"] = global_index
            prompt_groups.append(prompt_group)
        prompt = build_semantic_audit_prompt(
            article_text, article_title, doi, study_id, prompt_groups,
            target_species, target_common_names,
        )
        prompt += (
            "\n\nCHUNK OVERRIDE — HIGHEST PRIORITY: This is a bounded subset of a larger study. "
            "Audit ONLY the supplied groups. Do NOT assess study-wide design completeness, omitted arms, "
            "duplicates across chunks, or global design issues. For each output group, copy the exact "
            "__semantic_group_index from its input as group_index; these are GLOBAL indices, not 1-based "
            "chunk-local indices. Return exactly one group per supplied record, in order."
        )
        payload = client.generate_json(
            prompt, _group_chunk_schema(), temperature=0.0, max_output_tokens=8192,
        )
        aggregated_groups.extend(_validate_group_chunk(
            payload, chunk, indices, target_species, target_common_names, article_text,
        ))

    if [item["group_index"] for item in aggregated_groups] != list(range(1, len(groups) + 1)):
        raise ValueError("Aggregated semantic audit has missing, duplicated, or out-of-order group indices.")

    design_payload = client.generate_json(
        _build_design_audit_prompt(article_text, article_title, doi, study_id, groups),
        _design_audit_schema(), temperature=0.0, max_output_tokens=2048,
    )
    if not isinstance(design_payload, dict):
        raise ValueError("Global semantic design audit response is not an object.")
    design_status = design_payload.get("design_status")
    design_issues = design_payload.get("design_issues")
    if design_status not in {"PASS", "REVIEW_REQUIRED"} or not isinstance(design_issues, list):
        raise ValueError("Global semantic design audit response is malformed or incomplete.")
    if any(not isinstance(issue, str) for issue in design_issues):
        raise ValueError("Global semantic design audit contains a non-text design issue.")
    if design_status == "PASS" and design_issues:
        raise ValueError("Global semantic design audit returned PASS with non-empty design_issues.")
    if design_status == "REVIEW_REQUIRED" and not design_issues:
        design_issues = ["Experimental-design completeness requires human review; no specific reason was supplied."]

    overall_status = "PASS"
    if design_status == "REVIEW_REQUIRED" or any(item.get("status") != "PASS" for item in aggregated_groups):
        overall_status = "REVIEW_REQUIRED"
    audit = {
        "overall_status": overall_status,
        "design_status": design_status,
        "design_issues": design_issues,
        "groups": aggregated_groups,
        "audit_version": SEMANTIC_AUDIT_VERSION,
        "group_chunk_size": chunk_size,
        "group_chunk_count": (len(groups) + chunk_size - 1) // chunk_size,
    }
    passed, issues = evaluate_semantic_audit(
        audit, groups, target_species, target_common_names, article_text=article_text
    )
    return audit, passed, issues


def evaluate_semantic_audit_with_review_policy(
    audit: dict[str, Any],
    groups: list[dict[str, Any]],
    target_species: str = "NR",
    target_common_names: str = "NR",
    *,
    article_text: str | None = None,
    skip_route_traceability: bool = False,
) -> tuple[bool, list[dict[str, Any]], list[str]]:
    """Retain treatment/design uncertainty as Notes flags; keep scope/taxonomy hard.

    Candidate treatment values are not silently upgraded to certainty. An AMBIGUOUS,
    UNSUPPORTED, or omitted treatment-field check is kept as the provisional value
    already extracted and must be marked HUMAN REVIEW REQUIRED in Notes. Design
    completeness and duplicate-arm concerns are also review flags. Fish identity,
    in-vivo classification, malformed audit structure, and scope evidence remain hard gates.
    """
    from core.review_policy import SCOPE_FIELDS, _field_from_issue_message, _flag

    hard_issues: list[str] = []
    review_flags: list[dict[str, Any]] = []
    if not isinstance(audit, dict):
        return False, [], ["Semantic audit is missing or invalid."]

    # Design completeness/duplication concerns are retained as review notes on
    # otherwise eligible fish rows. They do not cancel valid extracted records.
    # Eligibility-defining scope/taxonomy concerns remain hard blockers.
    design_status = str(audit.get("design_status", "")).strip().upper()
    design_issues = [str(item) for item in (audit.get("design_issues", []) or [])]
    scope_markers = (
        "focal organism", "non-fish", "nonfish", "fish identity", "taxonomy",
        "exposure model", "unclear in-vivo", "unclear in vivo", "ex vivo",
        "in vitro", "in silico",
        "scope classification",
    )
    if design_status not in {"PASS", "REVIEW_REQUIRED"}:
        hard_issues.append(f"Semantic auditor returned invalid design_status={design_status!r}.")
    if design_status == "REVIEW_REQUIRED" and not design_issues:
        design_issues.append("Experimental-design completeness requires human review; no specific reason was supplied.")
    for message in design_issues:
        issue_field = _field_from_issue_message(message)
        if issue_field in SCOPE_FIELDS or any(marker in message.casefold() for marker in scope_markers):
            hard_issues.append(f"Design scope/taxonomy issue: {message}")
            continue
        match = re.search(r"Group\s+(\d+)\s*:", message, flags=re.IGNORECASE)
        if match:
            target_indices = [int(match.group(1))]
        else:
            target_indices = list(range(1, len(groups) + 1))
        for target_index in target_indices:
            if 1 <= target_index <= len(groups):
                field = issue_field or "Treatment_Condition"
                candidate = str(groups[target_index - 1].get(field, "") or "") if issue_field else ""
                review_flags.append(_flag(
                    target_index, field, candidate,
                    f"Experimental-design review: {message}", "design_audit",
                ))

    audit_groups = audit.get("groups")
    if not isinstance(audit_groups, list) or len(audit_groups) != len(groups):
        hard_issues.append(
            f"Semantic audit group count mismatch: expected {len(groups)}, "
            f"received {len(audit_groups) if isinstance(audit_groups, list) else 'invalid'}."
        )
        return False, review_flags, hard_issues

    for index, (group, audit_group) in enumerate(zip(groups, audit_groups), start=1):
        if not isinstance(audit_group, dict) or audit_group.get("group_index") != index:
            hard_issues.append(f"Group {index}: semantic audit index is missing or out of order.")
            continue
        checks = audit_group.get("field_checks")
        if not isinstance(checks, list):
            hard_issues.append(f"Group {index}: semantic field_checks is missing or malformed.")
            continue
        check_map = {
            str(check.get("field")): check
            for check in checks if isinstance(check, dict) and check.get("field")
        }
        expected = _expected_fields_for_group(group, target_species, target_common_names)
        missing = [field for field in expected if field not in check_map]
        for field in missing:
            reason = "Semantic auditor omitted this field check; extracted candidate retained provisionally."
            if field in SCOPE_FIELDS:
                hard_issues.append(f"Group {index}, {field}: scope/taxonomy check is missing.")
            else:
                review_flags.append(_flag(index, field, str(group.get(field, "NR")), reason, "semantic_audit"))

        for field in expected:
            check = check_map.get(field)
            if not check:
                continue
            verdict = str(check.get("verdict", "")).strip().upper()
            reason = str(check.get("reason") or "No explanation supplied by semantic auditor.")
            if verdict == "SUPPORTED":
                if field == "Exposure_Route" and not skip_route_traceability:
                    # Normal batch validation remains fail-closed when article text
                    # is absent. Saved-draft revalidation can explicitly skip this
                    # check because it preserves the original quote-validation result.
                    route_valid, route_reason = validate_exposure_route_support(
                        group, check, article_text
                    )
                    if not route_valid:
                        review_flags.append(_flag(
                            index,
                            field,
                            str(group.get(field, "NR")),
                            f"Exposure_Route was marked SUPPORTED, but its evidence validation failed: {route_reason}",
                            "semantic_audit",
                        ))
                continue
            if field in SCOPE_FIELDS:
                hard_issues.append(f"Group {index}, {field}: {verdict or 'MISSING'} — {reason}")
            elif verdict in {"AMBIGUOUS", "UNSUPPORTED", ""}:
                review_flags.append(_flag(
                    index, field, str(group.get(field, "NR")),
                    f"Semantic verdict {verdict or 'MISSING'}: {reason}", "semantic_audit"
                ))
            else:
                hard_issues.append(f"Group {index}, {field}: invalid semantic verdict {verdict!r}.")

        # Keep general, non-scope group findings visible in Notes. Scope/taxonomy
        # concerns are hard blockers even if the model failed to put them in field_checks.
        for message in audit_group.get("issues", []) or []:
            text = str(message)
            lower = text.casefold()
            issue_field = _field_from_issue_message(text)
            if issue_field in SCOPE_FIELDS or any(term in lower for term in (
                "focal organism", "non-fish", "nonfish", "species not in studies",
                "ex vivo", "in vitro", "in silico", "unclear exposure model",
                "exposure_model", "taxonomy",
            )):
                hard_issues.append(f"Group {index}: {text}")
            elif issue_field:
                review_flags.append(_flag(
                    index, issue_field, str(group.get(issue_field, "")), text, "semantic_audit"
                ))
            else:
                review_flags.append(_flag(index, "Treatment_Condition", "", text, "semantic_audit"))

    if audit.get("overall_status") not in {"PASS", "REVIEW_REQUIRED"}:
        hard_issues.append("Semantic auditor returned an invalid overall_status.")
    # An unexplained aggregate REVIEW_REQUIRED is an article-level notice,
    # not a treatment-field finding. The caller stores it separately so no
    # synthetic Exposure_Groups field is invented.

    # De-duplicate identical findings while preserving order.
    seen: set[tuple[Any, ...]] = set()
    unique_flags: list[dict[str, Any]] = []
    for flag in review_flags:
        key = (flag.get("group_index"), flag.get("field"), flag.get("reason"), flag.get("source"))
        if key not in seen:
            seen.add(key)
            unique_flags.append(flag)
    return not hard_issues, unique_flags, hard_issues
