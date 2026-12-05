import json

from core.exposure_extractor import (
    _extract_complete_groups_from_truncated_json,
    _generate_species_json_with_truncation_recovery,
)


def test_recovers_only_complete_group_objects_from_truncated_json():
    first = {"Polymer_Type": "PE", "Concentration_Value": "1"}
    second = {"Polymer_Type": "PVC", "Concentration_Value": "2"}
    raw = (
        '{"article_title":"x","exposure_groups":['
        + json.dumps(first)
        + ","
        + json.dumps(second)[:20]
    )
    assert _extract_complete_groups_from_truncated_json(raw) == [first]


def test_max_tokens_continuation_preserves_partial_groups_and_adds_missing_groups():
    first = {"Focal_Organism": "Fish", "Polymer_Type": "PE", "Concentration_Value": "1"}
    second = {"Focal_Organism": "Fish", "Polymer_Type": "PVC", "Concentration_Value": "2"}

    class FakeClient:
        def __init__(self):
            self.calls = 0

        def generate_json(self, prompt, schema, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raw = '{"exposure_groups":[' + json.dumps(first) + ',{"broken":'
                error = RuntimeError("truncated")
                error.raw_response_text = raw
                error.finish_reason = "FinishReason.MAX_TOKENS"
                raise error
            assert "ALREADY EXTRACTED COMPLETE GROUPS" in prompt
            return {"article_title": "x", "exposure_groups": [second], "review_notes": []}

    client = FakeClient()
    result = _generate_species_json_with_truncation_recovery(client, "original prompt")

    assert client.calls == 2
    assert result["exposure_groups"] == [first, second]
    assert result["truncation_recovery"]["used"] is True
    assert result["truncation_recovery"]["recovered_complete_group_count"] == 2
