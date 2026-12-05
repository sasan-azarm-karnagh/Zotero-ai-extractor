from core.study_mapper import match_study


def test_exact_doi_match_wins():
    catalog = [
        {"study_id": "S0001", "title": "Different title", "doi": "10.1000/ABC"},
        {"study_id": "S0002", "title": "Article title", "doi": "10.1000/DEF"},
    ]
    assert match_study("Article title", "https://doi.org/10.1000/abc", catalog) == ("S0001", "DOI")


def test_exact_title_fallback():
    catalog = [{"study_id": "S0808", "title": "Protein-coated microplastics corona complex: An underestimated risk of microplastics", "doi": ""}]
    match = match_study("Protein-coated microplastics corona complex: An underestimated risk of microplastics", "", catalog)
    assert match == ("S0808", "exact title")


def test_no_fuzzy_guessing():
    catalog = [{"study_id": "S0001", "title": "A paper about fish", "doi": ""}]
    assert match_study("A paper about fishes", "", catalog) == (None, "no exact DOI or title match")
