from core.exposure_scope import filter_catalog_species_groups


def test_excludes_non_target_daphnia_but_keeps_catalog_fish():
    text = """ARTICLE\n================ PAGE 2 ================\nDaphnia magna less than 24-h-old were used. Two-month-old P. promelas juveniles were maintained.\n================ PAGE 3 ================\nAn individual D. magna was transferred to the chamber. Fish were gently collected using a mesh net.\n"""
    groups = [
        {"Treatment_ID":"S0037_T1", "Focal_Organism":"Daphnia magna", "Focal_Organism_Class":"Non-fish", "evidence":[{"field":"Focal_Organism","quote":"An individual D. magna was transferred to the chamber.","page":3}]},
        {"Treatment_ID":"S0037_T2", "Focal_Organism":"Pimephales promelas", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Two-month-old P. promelas juveniles were maintained.","page":2}]},
    ]
    included, report = filter_catalog_species_groups(groups, text, "Pimephales promelas ; Gambusia affinis")
    assert [g["Treatment_ID"] for g in included] == ["S0037_T2"]
    assert report["excluded_non_target_species_group_count"] == 1
    assert report["overall_status"] == "PASS"


def test_missing_focal_species_evidence_is_reviewable_not_a_blocker():
    groups = [{"Treatment_ID":"S1_T1", "Focal_Organism":"Danio rerio", "Focal_Organism_Class":"Fish", "evidence":[]}]
    included, report = filter_catalog_species_groups(groups, "================ PAGE 1 ================\nDanio rerio fish.", "Danio rerio")
    assert included == groups
    assert report["overall_status"] == "PASS"
    assert report["unresolved_group_count"] == 0


def test_all_non_target_groups_are_out_of_scope():
    text = "================ PAGE 1 ================\nAn individual D. magna was transferred to the vessel."
    groups = [{"Treatment_ID":"S1_T1", "Focal_Organism":"Daphnia magna", "Focal_Organism_Class":"Non-fish", "evidence":[{"field":"Focal_Organism","quote":"An individual D. magna was transferred to the vessel.","page":1}]}]
    included, report = filter_catalog_species_groups(groups, text, "Danio rerio")
    assert included == []
    assert report["overall_status"] == "OUT_OF_SCOPE"


def test_multispecies_catalog_keeps_both_fish_species_and_fish_with_daphnia_present():
    text = """ARTICLE
================ PAGE 2 ================
Pimephales promelas juveniles were assigned to microplastic treatments with Daphnia magna present.
================ PAGE 4 ================
Gambusia affinis juveniles were assigned to microplastic treatments.
================ PAGE 5 ================
Daphnia magna alone were exposed to microplastics in a separate assay.
"""
    groups = [
        {"Treatment_ID":"S0037_T1", "Focal_Organism":"Pimephales promelas", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Pimephales promelas juveniles were assigned to microplastic treatments with Daphnia magna present.","page":2}]},
        {"Treatment_ID":"S0037_T2", "Focal_Organism":"Gambusia affinis", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Gambusia affinis juveniles were assigned to microplastic treatments.","page":4}]},
        {"Treatment_ID":"S0037_T3", "Focal_Organism":"Daphnia magna", "Focal_Organism_Class":"Non-fish", "evidence":[{"field":"Focal_Organism","quote":"Daphnia magna alone were exposed to microplastics in a separate assay.","page":5}]},
    ]
    included, report = filter_catalog_species_groups(
        groups, text, "Pimephales promelas ; Gambusia affinis"
    )
    assert [g["Treatment_ID"] for g in included] == ["S0037_T1", "S0037_T2"]
    assert report["excluded_non_target_species_group_count"] == 1
    assert report["overall_status"] == "PASS"


def test_excludes_nonfish_even_if_catalog_contains_mixed_fish_and_nonfish_species():
    text = "================ PAGE 1 ================\nCorbicula fluminea clams were exposed to MPs. Acipenser transmontanus sturgeon were exposed to MPs."
    groups = [
        {"Treatment_ID":"S1_T1", "Focal_Organism":"Corbicula fluminea", "Focal_Organism_Class":"Non-fish", "evidence":[{"field":"Focal_Organism","quote":"Corbicula fluminea clams were exposed to MPs.","page":1}]},
        {"Treatment_ID":"S1_T2", "Focal_Organism":"Acipenser transmontanus", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Acipenser transmontanus sturgeon were exposed to MPs.","page":1}]},
    ]
    included, report = filter_catalog_species_groups(groups, text, "Corbicula fluminea ; Acipenser transmontanus")
    assert [g["Treatment_ID"] for g in included] == ["S1_T2"]
    assert report["excluded_non_fish_group_count"] == 1
    assert report["overall_status"] == "PASS"


def test_accepts_multiple_fish_species_and_common_name_aliases():
    text = "================ PAGE 1 ================\nZebrafish embryos were exposed to PS particles. Japanese medaka were exposed to PS particles."
    groups = [
        {"Treatment_ID":"S1_T1", "Focal_Organism":"zebrafish", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Zebrafish embryos were exposed to PS particles.","page":1}]},
        {"Treatment_ID":"S1_T2", "Focal_Organism":"Japanese medaka", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Japanese medaka were exposed to PS particles.","page":1}]},
    ]
    included, report = filter_catalog_species_groups(
        groups, text, "Danio rerio ; Oryzias latipes", "zebrafish ; Japanese medaka"
    )
    assert [g["Treatment_ID"] for g in included] == ["S1_T1", "S1_T2"]
    assert report["retained_fish_group_count"] == 2


def test_unclear_taxonomic_classification_fails_closed():
    text = "================ PAGE 1 ================\nAn aquatic organism was exposed to microplastics."
    groups = [{"Treatment_ID":"S1_T1", "Focal_Organism":"Unknown aquatic organism", "Focal_Organism_Class":"Unclear", "evidence":[{"field":"Focal_Organism","quote":"An aquatic organism was exposed to microplastics.","page":1}]}]
    included, report = filter_catalog_species_groups(groups, text, "Danio rerio")
    assert included == []
    assert report["overall_status"] == "REVIEW_REQUIRED"
    assert report["unresolved_group_count"] == 1


def test_nonfish_prey_does_not_exclude_fish_focal_group():
    text = "================ PAGE 1 ================\nPimephales promelas were exposed to MPs with Daphnia magna as prey."
    groups = [{"Treatment_ID":"S1_T1", "Focal_Organism":"Pimephales promelas", "Focal_Organism_Class":"Fish", "evidence":[{"field":"Focal_Organism","quote":"Pimephales promelas were exposed to MPs with Daphnia magna as prey.","page":1}]}]
    included, report = filter_catalog_species_groups(groups, text, "Pimephales promelas", "fathead minnow")
    assert len(included) == 1
    assert report["overall_status"] == "PASS"


def test_fish_focal_organism_is_not_compared_with_studies_species():
    text = "================ PAGE 1 ================\nSalmon were exposed to microplastics."
    group = {
        "Treatment_ID": "S1_T1",
        "Focal_Organism": "Salmo salar",
        "Focal_Organism_Class": "Fish",
        "evidence": [{"field": "Focal_Organism", "quote": "Salmon were exposed to microplastics.", "page": 1}],
    }
    included, report = filter_catalog_species_groups(group and [group], text, "Danio rerio", "zebrafish")
    assert included == [group]
    assert report["overall_status"] == "PASS"
    assert report["unresolved_group_count"] == 0
    assert report["catalog_species_used_for_focal_matching"] is False


def test_fish_group_is_not_rejected_when_studies_species_is_blank():
    text = "================ PAGE 1 ================\nSalmon were exposed to microplastics."
    group = {
        "Treatment_ID": "S1_T1",
        "Focal_Organism": "Salmo salar",
        "Focal_Organism_Class": "Fish",
        "evidence": [{"field": "Focal_Organism", "quote": "Salmon were exposed to microplastics.", "page": 1}],
    }
    included, report = filter_catalog_species_groups([group], text, "NR", "NR")
    assert included == [group]
    assert report["overall_status"] == "PASS"
    assert report["unresolved_group_count"] == 0
