"""One retry policy for Gemini calls; the SDK is deliberately configured for one try."""
from __future__ import annotations

import email.utils
from datetime import datetime, timezone
from typing import Callable, TypeVar

T = TypeVar("T")
DELAYS = (5, 15, 30, 60)


class RetryClassification:
    def __init__(self, status: str, http_status: int | None = None, retry_after: float | None = None) -> None:
        self.status, self.http_status, self.retry_after = status, http_status, retry_after

    @property
    def transient(self) -> bool:
        return self.status in {"API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR"}


def classify_error(exc: BaseException) -> RetryClassification:
    status = getattr(exc, "http_status", None) or getattr(exc, "code", None)
    headers = getattr(exc, "headers", {}) or {}
    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
    try:
        retry_after = float(retry_after) if retry_after is not None else None
    except (TypeError, ValueError):
        try:
            retry_after = max(0.0, email.utils.parsedate_to_datetime(str(retry_after)).timestamp() - datetime.now(timezone.utc).timestamp())
        except (TypeError, ValueError, IndexError):
            retry_after = None
    if status == 429: return RetryClassification("RATE_LIMITED", status, retry_after)
    if status in {500, 502, 503, 504}: return RetryClassification("SERVER_ERROR", status, retry_after)
    if status in {400, 401, 403}: return RetryClassification("FAILED_PERMANENT", status)
    if isinstance(exc, TimeoutError): return RetryClassification("API_TIMEOUT")
    if isinstance(exc, (ConnectionError, OSError)): return RetryClassification("API_ERROR")
    return RetryClassification("FAILED_PERMANENT", status)


def call_with_retry(operation: Callable[[], T], on_failure: Callable[[int, RetryClassification, float | None, BaseException], None], sleep: Callable[[float], None]) -> T:
    for attempt in range(5):
        try:
            return operation()
        except Exception as exc:
            classification = classify_error(exc)
            delay = max(float(DELAYS[attempt]), classification.retry_after or 0.0) if classification.transient and attempt < len(DELAYS) else None
            on_failure(attempt + 1, classification, delay, exc)
            if delay is None:
                raise
            sleep(delay)
    raise AssertionError("unreachable")
