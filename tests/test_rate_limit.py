import pytest

from xpia_pdf_bench.llm import RateLimitConfig, RequestRateLimiter, RunLimitExceeded, _extract_retry_delay_seconds


def test_local_run_limit_is_enforced_without_sleep() -> None:
    limiter = RequestRateLimiter(RateLimitConfig(max_requests_per_run=2))
    limiter.wait_before_request()
    limiter.wait_before_request()
    with pytest.raises(RunLimitExceeded):
        limiter.wait_before_request()


def test_extracts_gemini_retry_delay() -> None:
    exc = RuntimeError("RateLimitError: Please retry in 41.574264593s. {'retryDelay': '41s'}")
    assert _extract_retry_delay_seconds(exc) == pytest.approx(41.574264593)
