from core.evidence_repair import repair_exposure_group_evidence
from core.extraction_validator import validate_groups


def _article(*sentences: str) -> str:
    return "================== PAGE 3 ==================\n" + "\n".join(sentences) + "\n"


def test_repairs_digit_to_cardinal_word_quote_on_same_page_and_logs_original():
    article = _article(
        "Twenty-five mg/L of MPs was used for the fish experiments."
    )
    groups = [{
        "Concentration_Value": "25",
        "Concentration_Unit": "mg/L",
        "evidence": [{
            "field": "Concentration_Value",
            "quote": "25 mg/L of MPs was used for the fish experiments",
            "page": 3,
        }],
    }]

    audit = repair_exposure_group_evidence(groups, article)

    assert groups[0]["Concentration_Value"] == "25"
    item = groups[0]["evidence"][0]
    assert item["quote"] == "Twenty-five mg/L of MPs was used for the fish experiments"
    assert item["page"] == 3
    assert audit[0]["action"] == "replaced_digit_with_unique_same_page_cardinal_word_source_quote"
    assert audit[0]["old_quote"].startswith("25 mg/L")
    assert audit[0]["new_quote"].startswith("Twenty-five mg/L")
    assert audit[0]["extracted_value_preserved"] == "25"


def test_does_not_repair_when_cardinal_word_match_is_ambiguous():
    article = _article(
        "Twenty-five mg/L of MPs was used for the fish experiments.",
        "Twenty-five mg/L of MPs was used for the fish experiments.",
    )
    groups = [{
        "Concentration_Value": "25",
        "Concentration_Unit": "mg/L",
        "evidence": [{
            "field": "Concentration_Value",
            "quote": "25 mg/L of MPs was used",
            "page": 3,
        }],
    }]

    audit = repair_exposure_group_evidence(groups, article)

    assert groups[0]["evidence"][0]["quote"] == "25 mg/L of MPs was used"
    assert audit == []


def test_does_not_move_or_repair_quote_across_pages():
    article = (
        "================== PAGE 2 ==================\n"
        "Twenty-five mg/L of MPs was used for the fish experiments.\n"
        "================== PAGE 3 ==================\n"
        "Methods continued.\n"
    )
    groups = [{
        "Concentration_Value": "25",
        "Concentration_Unit": "mg/L",
        "evidence": [{
            "field": "Concentration_Value",
            "quote": "25 mg/L of MPs was used for the fish experiments",
            "page": 3,
        }],
    }]

    audit = repair_exposure_group_evidence(groups, article)

    assert groups[0]["evidence"][0]["quote"].startswith("25 mg/L")
    assert groups[0]["evidence"][0]["page"] == 3
    assert audit == []


def test_repaired_quote_passes_page_location_validation():
    article = _article(
        "Twenty-five mg/L of MPs was used for the fish experiments."
    )
    groups = [{
        "Concentration_Value": "25",
        "Concentration_Unit": "mg/L",
        "evidence": [{
            "field": "Concentration_Value",
            "quote": "25 mg/L of MPs was used for the fish experiments",
            "page": 3,
        }],
    }]

    repair_exposure_group_evidence(groups, article)
    result = validate_groups(groups, article)

    assert result["overall_status"] == "QUOTE_LOCATION_PASS"



def test_does_not_move_particle_shape_citation_from_a_different_page():
    article = (
        "================== PAGE 2 ==================\n"
        "These particles are often spherical and have uniform sizes.\n"
        "================== PAGE 3 ==================\n"
        "Fish were transferred to the Photarium.\n"
    )
    groups = [{
        "Particle_Shape": "spherical",
        "evidence": [{
            "field": "Particle_Shape",
            "quote": "spherical",
            "page": 3,
        }],
    }]

    audit = repair_exposure_group_evidence(groups, article)
    result = validate_groups(groups, article)

    assert groups[0]["Particle_Shape"] == "spherical"
    assert groups[0]["evidence"][0]["page"] == 3
    assert audit == []
    assert result["overall_status"] == "REVIEW_REQUIRED"
