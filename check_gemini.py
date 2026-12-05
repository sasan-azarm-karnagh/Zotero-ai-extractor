"""Test Gemini API credentials and JSON structured-output support."""
from __future__ import annotations

import json
import sys

from config import AI_PROVIDER, AI_BASE_URL, AI_API_KEY, AI_MODEL
from core.gemini_client import (
    GeminiConfigurationError,
    GeminiGenerationError,
    GeminiJSONClient,
)


TEST_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok"]},
        "message": {"type": "string"},
        "model": {"type": "string"},
    },
    "required": ["status", "message", "model"],
}


def main() -> int:
    print("Zotero AI Extractor — AI provider API test")
    print(f"Provider: {AI_PROVIDER} | model: {AI_MODEL}")
    print("Mode: API connectivity + structured JSON test\n")

    try:
        with GeminiJSONClient(AI_API_KEY, AI_MODEL, provider=AI_PROVIDER, base_url=AI_BASE_URL or None) as client:
            result = client.generate_json(
                prompt=(
                    "This is a connection test for a scientific article data-extraction "
                    "application. Return status='ok', a short message confirming that "
                    "structured JSON output works, and the model identifier provided "
                    "in this prompt: " + AI_MODEL
                ),
                response_schema=TEST_SCHEMA,
                temperature=0.0,
                max_output_tokens=256,
            )

        if result.get("status") != "ok":
            raise GeminiGenerationError("The model responded, but the status field was not 'ok'.")

        print("GEMINI API CONNECTION SUCCESSFUL")
        print("Structured JSON output: SUCCESSFUL")
        print("Response:")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print("\nNo Zotero records or source files were modified.")
        return 0

    except GeminiConfigurationError as exc:
        print("GEMINI CONFIGURATION ERROR")
        print(exc)
        print("\nOpen .env and set the API key for the selected AI_PROVIDER. Do not share the key in chat or GitHub.")
        return 2
    except GeminiGenerationError as exc:
        print("GEMINI API TEST FAILED")
        print(exc)
        print("\nCheck the model name, project quota, API key, and internet connection.")
        return 1
    except KeyboardInterrupt:
        print("\nCancelled by user.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
