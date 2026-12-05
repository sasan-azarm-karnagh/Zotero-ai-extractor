from core.evidence_repair import repair_exposure_group_evidence
from core.exposure_scope import filter_in_vivo_groups
from core.extraction_validator import validate_groups


def _group(quote):
    return {
        "Exposure_Model": "In vivo",
        "Focal_Organism": "Fish",
        "Exposure_Route": "NR",
        "Polymer_Type": "NR",
        "Particle_Size_Value": "NR",
        "Particle_Size_Unit": "NR",
        "Particle_Shape": "NR",
        "Concentration_Value": "NR",
        "Concentration_Unit": "NR",
        "Exposure_Duration_Value": "NR",
        "Exposure_Duration_Unit": "NR",
        "Co_Exposure": "NR",
        "Co_Exposure_Details": "NR",
        "Notes": "",
        "evidence": [
            {"field": "Exposure_Model", "quote": quote, "page": 6},
            {"field": "Focal_Organism", "quote": "Oryzias latipes", "page": 5},
        ],
    }


ARTICLE = """================== PAGE 5 ==================
Oryzias latipes were used in this study.
================== PAGE 6 ==================
127
Adult medaka (1 year after hatching; body weight [bw], 0.42 ± 0.10 g) were exposed to 2-µm
128
PS-MPs (0.1 mg/L, 2.5 × 107 particles/L) for 28 d.
129
"""


def test_scope_quote_is_split_only_around_standalone_pdf_line_number():
    quote = (
        "Adult medaka (1 year after hatching; body weight [bw], 0.42 ± 0.10 g) "
        "were exposed to 2-µm PS-MPs"
    )
    group = _group(quote)
    log = repair_exposure_group_evidence([group], ARTICLE)

    scope_items = [x for x in group["evidence"] if x["field"] == "Exposure_Model"]
    assert [x["quote"] for x in scope_items] == [
        "Adult medaka (1 year after hatching; body weight [bw], 0.42 ± 0.10 g) were exposed to 2-µm",
        "PS-MPs",
    ]
    assert all(x["page"] == 6 for x in scope_items)
    assert any(x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log)

    retained, report = filter_in_vivo_groups([group], ARTICLE)
    assert len(retained) == 1
    assert report["overall_status"] == "PASS"
    assert validate_groups([group], ARTICLE)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_scope_quote_is_not_split_when_number_is_not_standalone_between_fragments():
    quote = "Adult medaka were exposed to 2-µm PS-MPs"
    text = "================== PAGE 6 ==================\nAdult medaka were exposed to 2-µm 128PS-MPs\n"
    group = _group(quote)
    log = repair_exposure_group_evidence([group], text)
    assert not any(x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log)
    assert group["evidence"][0]["quote"] == quote


def test_scope_quote_is_not_split_when_one_fragment_is_not_verbatim():
    quote = "Adult medaka were exposed to 2-µm PS-MPs"
    text = "================== PAGE 6 ==================\nAdult medaka were exposed to 2-µm\n128\nPS-MP\n"
    group = _group(quote)
    log = repair_exposure_group_evidence([group], text)
    assert not any(x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log)
    assert group["evidence"][0]["quote"] == quote


def test_multiple_pdf_line_number_rows_split_general_field_evidence():
    text = """================== PAGE 5 ==================
Oryzias latipes were used in this study.
================== PAGE 6 ==================
Adult medaka were exposed to 2-µm
128
PS-MPs (0.1 mg/L, 2.5 × 107 particles/L) for 28 d.
129
The control and PS-MP exposure groups, each consisting of 40 fish
130
were introduced into separate tanks containing 18 L of test solution.
"""
    quote = (
        "Adult medaka were exposed to 2-µm PS-MPs (0.1 mg/L, "
        "2.5 × 107 particles/L) for 28 d. The control and PS-MP exposure groups, "
        "each consisting of 40 fish were introduced into separate tanks "
        "containing 18 L of test solution"
    )
    group = _group("Adult medaka were exposed to 2-µm PS-MPs")
    group["evidence"].append({"field": "Exposure_Route", "quote": quote, "page": 6})
    log = repair_exposure_group_evidence([group], text)
    repaired = [x["quote"] for x in group["evidence"] if x["field"] == "Exposure_Route"]
    assert repaired == [
        "Adult medaka were exposed to 2-µm",
        "PS-MPs (0.1 mg/L, 2.5 × 107 particles/L) for 28 d.",
        "The control and PS-MP exposure groups, each consisting of 40 fish",
        "were introduced into separate tanks containing 18 L of test solution",
    ]
    assert any(x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log)
    assert all(x["page"] == 6 for x in group["evidence"] if x["field"] == "Exposure_Route")
    assert validate_groups(group if isinstance(group, list) else [group], text)["overall_status"] == "QUOTE_LOCATION_PASS"


def test_standalone_number_without_consecutive_pdf_line_sequence_is_not_split():
    quote = "Adult medaka were exposed to 2-µm PS-MPs"
    text = (
        "================== PAGE 6 ==================\n"
        "Adult medaka were exposed to 2-µm\n"
        "2020\n"
        "PS-MPs were then measured.\n"
    )
    group = _group(quote)
    original = [dict(item) for item in group["evidence"]]
    log = repair_exposure_group_evidence([group], text)
    assert not any(
        x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log
    )
    assert group["evidence"] == original


def test_confirmed_line_numbers_do_not_cause_partial_mutation_if_segment_is_unverifiable():
    quote = "Adult medaka were exposed to 2-µm PS-MPs"
    text = (
        "================== PAGE 6 ==================\n"
        "Adult medaka were exposed to 2-µm\n"
        "127\n"
        "PS-MP\n"
        "128\n"
        "The following sentence is unrelated.\n"
        "129\n"
    )
    group = _group(quote)
    original = [dict(item) for item in group["evidence"]]
    log = repair_exposure_group_evidence([group], text)
    assert not any(
        x["action"] == "split_quote_around_standalone_pdf_line_numbers" for x in log
    )
    assert group["evidence"] == original
