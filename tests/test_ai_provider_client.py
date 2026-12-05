from types import SimpleNamespace
import json
import sys

import pytest

from core.gemini_client import GeminiJSONClient, GeminiGenerationError


SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


class FakeOpenAI:
    last_init = None
    last_request = None

    def __init__(self, **kwargs):
        type(self).last_init = kwargs
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        type(self).last_request = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content='{"answer":"ok"}'),
                finish_reason="stop",
            )]
        )

    def close(self):
        pass


def test_gapgpt_uses_openai_compatible_strict_json_schema(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    with GeminiJSONClient(
        "test-key", "gemini-3.5-flash-lite",
        provider="gapgpt", base_url="https://api.gapgpt.app/v1",
    ) as client:
        result = client.generate_json("test prompt", SCHEMA, max_output_tokens=123)

    assert result == {"answer": "ok"}
    assert FakeOpenAI.last_init["max_retries"] == 0
    assert FakeOpenAI.last_init["base_url"] == "https://api.gapgpt.app/v1/"
    request = FakeOpenAI.last_request
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["strict"] is True
    assert request["response_format"]["json_schema"]["schema"] == SCHEMA
    assert request["max_tokens"] == 123


def test_gapgpt_rejects_non_json_response(monkeypatch):
    class BadOpenAI(FakeOpenAI):
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content="not json"),
                    finish_reason="stop",
                )]
            )

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=BadOpenAI))
    client = GeminiJSONClient(
        "test-key", "model", provider="gapgpt",
        base_url="https://api.gapgpt.app/v1",
    )
    with pytest.raises(GeminiGenerationError) as exc:
        client.generate_json("test", SCHEMA)
    assert exc.value.raw_response_text == "not json"
    client.close()


def test_gapgpt_missing_key_names_correct_environment_variable():
    with pytest.raises(Exception, match="GAPGPT_API_KEY"):
        GeminiJSONClient("", "model", provider="gapgpt", base_url="https://api.gapgpt.app/v1")



def test_qwen_uses_plain_chat_completion_without_response_format(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    with GeminiJSONClient(
        "test-key", "qwen3-14b",
        provider="qwen", base_url="https://example.ngrok-free.dev/v1",
    ) as client:
        result = client.generate_json("test prompt", SCHEMA, max_output_tokens=321)

    assert result == {"answer": "ok"}
    assert FakeOpenAI.last_init["max_retries"] == 0
    assert FakeOpenAI.last_init["base_url"] == "https://example.ngrok-free.dev/v1/"
    request = FakeOpenAI.last_request
    assert request["model"] == "qwen3-14b"
    assert request["messages"] == [{"role": "user", "content": "test prompt"}]
    assert "response_format" not in request
    assert request["max_tokens"] == 321


def test_qwen_rejects_non_json_response(monkeypatch):
    class BadOpenAI(FakeOpenAI):
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content="not json"),
                    finish_reason="stop",
                )]
            )

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=BadOpenAI))
    client = GeminiJSONClient(
        "test-key", "qwen3-14b", provider="qwen",
        base_url="https://example.ngrok-free.dev/v1",
    )
    with pytest.raises(GeminiGenerationError) as exc:
        client.generate_json("test", SCHEMA)
    assert exc.value.raw_response_text == "not json"
    client.close()


def test_qwen_missing_key_names_correct_environment_variable():
    with pytest.raises(Exception, match="QWEN_API_KEY"):
        GeminiJSONClient("", "qwen3-14b", provider="qwen", base_url="https://example/v1")


def test_qwen_missing_base_url_names_correct_environment_variable():
    with pytest.raises(Exception, match="QWEN_BASE_URL"):
        GeminiJSONClient("test-key", "qwen3-14b", provider="qwen", base_url=None)
