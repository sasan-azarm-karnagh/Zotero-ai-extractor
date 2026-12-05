"""Provider-neutral JSON client for Gemini Direct, GapGPT, and Qwen."""
from __future__ import annotations

import json
from typing import Any


class GeminiConfigurationError(RuntimeError):
    """Raised when the selected AI provider is not configured."""


class GeminiGenerationError(RuntimeError):
    """Raised when the selected provider does not return usable JSON.

    HTTP status and headers are retained so the application RetryManager can
    make retry decisions without stacking SDK-level retries.
    """

    def __init__(
        self,
        message: str,
        *,
        raw_response_text: str | None = None,
        finish_reason: str | None = None,
        http_status: int | None = None,
        headers: Any = None,
    ) -> None:
        super().__init__(message)
        self.raw_response_text = raw_response_text
        self.finish_reason = finish_reason
        self.http_status = http_status
        self.headers = headers or {}


class GeminiJSONClient:
    """Generate schema-constrained JSON through the selected AI provider.

    The historical class name is retained for backwards compatibility with
    existing project scripts. ``provider`` is ``gemini``, ``gapgpt``, or ``qwen``.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        *,
        provider: str = "gemini",
        base_url: str | None = None,
    ) -> None:
        self.provider = (provider or "gemini").strip().lower()
        if self.provider not in {"gemini", "gapgpt", "qwen"}:
            raise GeminiConfigurationError(
                f"Unsupported AI provider {self.provider!r}; choose 'gemini', 'gapgpt', or 'qwen'."
            )
        if not api_key or not api_key.strip():
            env_name = {"gapgpt": "GAPGPT_API_KEY", "qwen": "QWEN_API_KEY"}.get(self.provider, "GEMINI_API_KEY")
            raise GeminiConfigurationError(
                f"{env_name} is missing. Add the selected provider key to the local .env file."
            )
        if not model or not model.strip():
            raise GeminiConfigurationError("AI model is empty.")

        self.model = model.strip()
        self._client = None

        # RetryManager owns retries. Disable SDK retries to preserve status and
        # Retry-After headers for the application's backoff policy.
        if self.provider in {"gapgpt", "qwen"}:
            if not base_url:
                env_name = "QWEN_BASE_URL" if self.provider == "qwen" else "GAPGPT_BASE_URL"
                raise GeminiConfigurationError(
                    f"{env_name} is missing from the local .env configuration."
                )
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise GeminiConfigurationError(
                    "OpenAI-compatible providers require the 'openai' package. Install it with: "
                    "python -m pip install openai"
                ) from exc
            self._client = OpenAI(
                api_key=api_key.strip(),
                base_url=base_url.rstrip("/") + "/",
                max_retries=0,
                timeout=120.0,
            )
        else:
            try:
                from google import genai
                from google.genai import types
            except ImportError as exc:
                raise GeminiConfigurationError(
                    "Gemini Direct requires the 'google-genai' package."
                ) from exc
            self._client = genai.Client(
                api_key=api_key.strip(),
                http_options=types.HttpOptions(
                    retry_options=types.HttpRetryOptions(
                        attempts=1,
                        initial_delay=0.0,
                        max_delay=0.0,
                        exp_base=2.0,
                        jitter=1.0,
                    )
                ),
            )

    @staticmethod
    def _response_headers(exc: Exception) -> Any:
        return (
            getattr(exc, "headers", None)
            or getattr(getattr(exc, "response", None), "headers", None)
            or {}
        )

    @staticmethod
    def _json_object(response_text: str | None, finish_reason: str | None) -> dict[str, Any]:
        if not response_text:
            raise GeminiGenerationError(
                "AI provider returned no text "
                f"(finish_reason={finish_reason or 'unknown'})."
            )
        try:
            result = json.loads(response_text)
        except json.JSONDecodeError as exc:
            raise GeminiGenerationError(
                "AI provider returned text that could not be parsed as JSON "
                f"(finish_reason={finish_reason or 'unknown'}, "
                f"response_chars={len(response_text)}). The unparsed response "
                "is retained locally for diagnostics.",
                raw_response_text=response_text,
                finish_reason=finish_reason,
            ) from exc
        if not isinstance(result, dict):
            raise GeminiGenerationError("Expected a JSON object from the AI provider.")
        return result

    def _generate_gemini(
        self, prompt: str, response_schema: dict[str, Any],
        temperature: float, max_output_tokens: int,
    ) -> dict[str, Any]:
        from google.genai import types

        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=response_schema,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                ),
            )
        except Exception as exc:
            status = getattr(exc, "code", None)
            raise GeminiGenerationError(
                f"Gemini API request failed ({type(exc).__name__}, "
                f"HTTP {status or 'unknown'}): {exc}",
                http_status=status,
                headers=self._response_headers(exc),
            ) from exc

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, dict):
            return parsed
        candidates = getattr(response, "candidates", None)
        finish_reason = None
        if candidates:
            reason = getattr(candidates[0], "finish_reason", None)
            finish_reason = str(reason) if reason is not None else None
        return self._json_object(getattr(response, "text", None), finish_reason)

    def _generate_gapgpt(
        self, prompt: str, response_schema: dict[str, Any],
        temperature: float, max_output_tokens: int,
    ) -> dict[str, Any]:
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "zotero_extraction",
                        "strict": True,
                        "schema": response_schema,
                    },
                },
                temperature=temperature,
                max_tokens=max_output_tokens,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
            raise GeminiGenerationError(
                f"GapGPT API request failed ({type(exc).__name__}, "
                f"HTTP {status or 'unknown'}): {exc}",
                http_status=status,
                headers=self._response_headers(exc),
            ) from exc

        choices = getattr(response, "choices", None) or []
        if not choices:
            raise GeminiGenerationError("GapGPT returned no completion choices.")
        choice = choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        finish_reason = getattr(choice, "finish_reason", None)
        return self._json_object(
            content if isinstance(content, str) else None,
            str(finish_reason) if finish_reason is not None else None,
        )

    def _generate_qwen(
        self, prompt: str, response_schema: dict[str, Any],
        temperature: float, max_output_tokens: int,
    ) -> dict[str, Any]:
        """Call Qwen's OpenAI-compatible endpoint without JSON-schema mode.

        The Colab serving wrapper does not implement response_format. The
        extraction prompt/schema and downstream evidence, scope, and review
        checks remain owned by the existing application.
        """
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_output_tokens,
            )
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
            raise GeminiGenerationError(
                f"Qwen API request failed ({type(exc).__name__}, HTTP {status or 'unknown'}): {exc}",
                http_status=status,
                headers=self._response_headers(exc),
            ) from exc

        choices = getattr(response, "choices", None) or []
        if not choices:
            raise GeminiGenerationError("Qwen returned no completion choices.")
        choice = choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        finish_reason = getattr(choice, "finish_reason", None)
        return self._json_object(
            content if isinstance(content, str) else None,
            str(finish_reason) if finish_reason is not None else None,
        )

    def generate_json(
        self,
        prompt: str,
        response_schema: dict[str, Any],
        *,
        temperature: float = 0.0,
        max_output_tokens: int = 4096,
    ) -> dict[str, Any]:
        """Return parsed JSON matching the supplied schema.

        Schema conformance does not establish factual correctness; downstream
        evidence and scientific validation remain mandatory.
        """
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")
        if not isinstance(response_schema, dict):
            raise ValueError("response_schema must be a dictionary.")

        if self.provider == "qwen":
            return self._generate_qwen(
                prompt, response_schema, temperature, max_output_tokens
            )
        if self.provider == "gapgpt":
            return self._generate_gapgpt(
                prompt, response_schema, temperature, max_output_tokens
            )
        return self._generate_gemini(
            prompt, response_schema, temperature, max_output_tokens
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def __enter__(self) -> "GeminiJSONClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
