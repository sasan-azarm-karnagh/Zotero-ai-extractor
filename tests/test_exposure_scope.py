from core.exposure_scope import filter_in_vivo_groups


def _group(model, quote, route="NR", page=1):
    return {
        "Exposure_Model": model,
        "Exposure_Route": route,
        "Polymer_Type": "PS",
        "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish",
        "evidence": [
            {"field": "Exposure_Model", "quote": quote, "page": page},
            {"field": "Focal_Organism", "quote": quote, "page": page},
        ],
    }


def test_mixed_scope_retains_only_in_vivo_groups_and_reports_excluded_groups():
    text = (
        "================== PAGE 1 ==================\n"
        "Whole fish were exposed to PS in water. Isolated fish hearts were exposed ex vivo. "
        "Zebrafish cells were cultured and exposed in vitro."
    )
    groups = [
        _group("In vivo", "Whole fish were exposed to PS in water.", "waterborne"),
        _group("Ex vivo", "Isolated fish hearts were exposed ex vivo.", "ex vivo"),
        _group("In vitro", "Zebrafish cells were cultured and exposed in vitro.", "in vitro"),
    ]
    kept, report = filter_in_vivo_groups(groups, text)
    assert kept == [groups[0]]
    assert report["overall_status"] == "PASS"
    assert report["in_vivo_group_count"] == 1
    assert report["excluded_out_of_scope_group_count"] == 2
    assert report["unresolved_group_count"] == 0
    assert report["included_group_indices"] == [1]


def test_all_clear_out_of_scope_groups_return_out_of_scope_not_review():
    text = "================== PAGE 1 ==================\nIsolated fish hearts were exposed ex vivo."
    kept, report = filter_in_vivo_groups([_group("Ex vivo", "Isolated fish hearts were exposed ex vivo.")], text)
    assert kept == []
    assert report["overall_status"] == "OUT_OF_SCOPE"


def test_unclear_scope_blocks_but_unlocated_in_vivo_evidence_is_reviewable():
    text = "================== PAGE 1 ==================\nFish were treated with PS."
    groups = [
        {"Exposure_Model": "Unclear", "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish", "evidence": []},
        {"Exposure_Model": "In vivo", "Focal_Organism": "Danio rerio", "Focal_Organism_Class": "Fish", "evidence": []},
    ]
    kept, report = filter_in_vivo_groups(groups, text)
    assert kept == [groups[1]]
    assert report["overall_status"] == "REVIEW_REQUIRED"
    assert report["unresolved_group_count"] == 1
    assert report["review_required_groups"]


def test_downstream_tissue_analysis_does_not_change_in_vivo_exposure_classification():
    text = (
        "================== PAGE 1 ==================\n"
        "Live fish were fed PS particles for 21 days. Their hearts were later isolated "
        "and analysed by biochemical assays."
    )
    group = _group("In vivo", "Live fish were fed PS particles for 21 days.", "dietary")
    kept, report = filter_in_vivo_groups([group], text)
    assert kept == [group]
    assert report["overall_status"] == "PASS"


def test_empty_extraction_is_review_required_not_automatically_out_of_scope():
    kept, report = filter_in_vivo_groups([], "================== PAGE 1 ==================\nNo groups parsed.")
    assert kept == []
    assert report["overall_status"] == "REVIEW_REQUIRED"
    assert report["issues"]


def test_s0028_like_design_retains_four_whole_fish_groups_and_excludes_two_isolated_heart_groups():
    text = (
        "================== PAGE 1 ==================\n"
        "Whole zebrafish were fed PS-MPs for 21 days.\n"
        "================== PAGE 3 ==================\n"
        "Isolated zebrafish hearts were directly exposed to PS-MPs ex vivo for 2 hours."
    )
    groups = [
        _group("In vivo", "Whole zebrafish were fed PS-MPs for 21 days.", "dietary")
        for _ in range(4)
    ] + [
        _group("Ex vivo", "Isolated zebrafish hearts were directly exposed to PS-MPs ex vivo for 2 hours.", "ex vivo", page=3)
        for _ in range(2)
    ]
    kept, report = filter_in_vivo_groups(groups, text)
    assert len(kept) == 4
    assert report["in_vivo_group_count"] == 4
    assert report["excluded_out_of_scope_group_count"] == 2
    assert report["overall_status"] == "PASS"
