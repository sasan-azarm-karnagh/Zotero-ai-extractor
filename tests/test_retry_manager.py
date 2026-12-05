import pytest

from core.retry_manager import DELAYS, call_with_retry, classify_error


class ApiError(RuntimeError):
    def __init__(self, code, retry_after=None):
        self.code = code
        self.headers = {"Retry-After": retry_after} if retry_after is not None else {}


def test_retry_has_exact_four_delays_then_succeeds():
    calls, sleeps, failures = [], [], []
    def operation():
        calls.append(1)
        if len(calls) < 5: raise ApiError(503)
        return "ok"
    assert call_with_retry(operation, lambda *args: failures.append(args), sleeps.append) == "ok"
    assert sleeps == list(DELAYS)
    assert len(failures) == 4


def test_retry_after_overrides_default_delay():
    sleeps = []
    calls = 0
    def operation():
        nonlocal calls
        calls += 1
        if calls == 1: raise ApiError(429, "17")
        return "ok"
    assert call_with_retry(operation, lambda *args: None, sleeps.append) == "ok"
    assert sleeps == [17.0]


@pytest.mark.parametrize("code,status", [(400, "FAILED_PERMANENT"), (401, "FAILED_PERMANENT"), (403, "FAILED_PERMANENT"), (429, "RATE_LIMITED"), (503, "SERVER_ERROR")])
def test_http_classification(code, status):
    assert classify_error(ApiError(code)).status == status
