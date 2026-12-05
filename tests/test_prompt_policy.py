from pathlib import Path


def test_prompt_distinguishes_exposure_groups_from_outcome_timepoints():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")

    assert "not one row per measurement or outcome timepoint" in prompt
    assert "independently assigned exposure cohorts" in prompt
    assert "leave the separate measurement timepoints to Outcome_Data.Timepoint_Value" in prompt
    assert "Do NOT split one treatment arm" in prompt


def test_prompt_prefers_final_exposure_concentration_evidence():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")

    assert "final concentration administered in the exposure treatment" in prompt
    assert "solution-refresh frequency alone" in prompt


def test_prompt_includes_preliminary_dose_finding_arms_and_exact_duplicate_rule():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "preliminary, range-finding, dose-finding, EC50/LC50" in prompt
    assert "same particle condition" in prompt


def test_prompt_preserves_particle_age_variants_in_notes():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "pristine vs UV-aged/weathered particles" in prompt
    assert "identify the condition in Notes" in prompt


def test_prompt_uses_studies_catalog_for_species_and_life_stage():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "copied directly from the Studies worksheet" in prompt
    assert "Do NOT extract, populate, or provide evidence for these two fields" in prompt
    assert "- Species\n" not in prompt
    assert "- Life_Stage\n" not in prompt


def test_prompt_handles_multi_phase_dose_mapping_without_overwriting_range_finding_groups():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "parse each experimental phase independently" in prompt
    assert "first row must not be relabeled 10 mg/g" in prompt


def test_prompt_preserves_micro_symbols_and_disallows_q_substitution():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "do not replace the micro sign" in prompt
    assert "never substitute “Qm” for “µm”" in prompt


def test_prompt_distinguishes_amorphous_material_structure_from_geometric_shape():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "describe material structure/crystallinity" in prompt
    assert "use NR for Particle_Shape" in prompt


def test_prompt_requires_group_specific_co_exposure_quotes_without_ellipsis():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "group-specific, contiguous quote" in prompt
    assert "Do not join nominal exposure concentrations" in prompt


def test_prompt_uses_in_vivo_only_exposure_scope_and_internal_scope_evidence():
    prompt_path = Path(__file__).resolve().parents[1] / "prompts" / "exposure_extraction.txt"
    prompt = prompt_path.read_text(encoding="utf-8")
    assert "Exposure_Model (internal scope classification; NOT an Excel column)" in prompt
    assert "Downstream tissue processing, biochemical assays" in prompt
    assert "Only groups independently classified and evidenced as In vivo" in prompt
    assert "field=\"Exposure_Model\"" in prompt
