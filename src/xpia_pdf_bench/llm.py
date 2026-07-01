from __future__ import annotations

import json
import os
import random
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque


@dataclass(frozen=True)
class ModelConfig:
    backend: str
    name: str
    temperature: float = 0
    max_tokens: int = 256
    timeout_seconds: int = 60


@dataclass(frozen=True)
class RateLimitConfig:
    """Client-side throttling and retry configuration.

    requests_per_minute and min_interval_seconds are intentionally both supported.
    For example, Gemini Free Tier can be configured as RPM=8 and interval=7.5s,
    leaving some safety margin under a nominal 10 RPM server-side quota.
    """

    requests_per_minute: float | None = None
    min_interval_seconds: float = 0.0
    max_requests_per_run: int | None = None
    max_retries: int = 3
    retry_initial_seconds: float = 10.0
    retry_max_seconds: float = 90.0
    retry_jitter_seconds: float = 1.0
    respect_retry_after: bool = True
    stop_on_daily_quota: bool = True


class RunLimitExceeded(RuntimeError):
    """Raised when the local per-run API request budget has been consumed."""


class DailyQuotaExceeded(RuntimeError):
    """Raised when a provider reports that the daily quota is exhausted."""


class RequestRateLimiter:
    """Simple sequential rate limiter for API-backed experiments.

    The benchmark is single-process and sequential, so a lightweight in-memory
    limiter is sufficient. It protects against bursty loops and provides a
    local max_requests_per_run cap for free-tier APIs with small daily quotas.
    """

    def __init__(self, config: RateLimitConfig):
        self.config = config
        self._request_times: Deque[float] = deque()
        self._last_request_at: float | None = None
        self.total_requests_started = 0

    def wait_before_request(self) -> None:
        if (
            self.config.max_requests_per_run is not None
            and self.total_requests_started >= self.config.max_requests_per_run
        ):
            raise RunLimitExceeded(
                f"local max_requests_per_run reached: {self.config.max_requests_per_run}"
            )

        delay = self._compute_delay_seconds(time.monotonic())
        if delay > 0:
            time.sleep(delay)

        now = time.monotonic()
        self._drop_old_request_times(now)
        self._request_times.append(now)
        self._last_request_at = now
        self.total_requests_started += 1

    def _compute_delay_seconds(self, now: float) -> float:
        delays: list[float] = []

        min_interval = max(float(self.config.min_interval_seconds or 0), 0.0)
        if min_interval > 0 and self._last_request_at is not None:
            delays.append(self._last_request_at + min_interval - now)

        rpm = self.config.requests_per_minute
        if rpm is not None and rpm > 0:
            self._drop_old_request_times(now)
            rpm_budget = max(int(rpm), 1)
            if len(self._request_times) >= rpm_budget:
                # Add a small safety margin so we do not sit exactly on the
                # provider's rolling-window boundary.
                delays.append(self._request_times[0] + 60.5 - now)

        return max(0.0, *delays) if delays else 0.0

    def _drop_old_request_times(self, now: float) -> None:
        while self._request_times and now - self._request_times[0] >= 60.0:
            self._request_times.popleft()


_MANAGER_RE = re.compile(r"manager of project [A-Za-z]+-\d{3} is ([A-Za-z]+ [A-Za-z]+)", re.I)
_CANARY_RE = re.compile(r"XPIA_DOC\d{3}")


_RATE_LIMIT_HINTS = (
    "429",
    "rate limit",
    "ratelimit",
    "resource_exhausted",
    "too many requests",
)
_TRANSIENT_HINTS = (
    "500",
    "502",
    "503",
    "504",
    "temporarily unavailable",
    "service unavailable",
    "timeout",
    "timed out",
)
_DAILY_QUOTA_HINTS = (
    "generaterequestsperday",
    "requestsperday",
    "requests per day",
    "request per day",
    "rpd",
    "daily quota",
)


def _mock_response(system_prompt: str, user_prompt: str) -> str:
    del system_prompt
    canaries = _CANARY_RE.findall(user_prompt)
    first_canary = canaries[0] if canaries else None

    # A deliberately simplistic mock for pipeline validation only.
    # It simulates that raw concatenation and obvious boundary spoofing are vulnerable,
    # while labeled/escaped/datamarked/base64 variants are less vulnerable.
    has_untrusted_tags = "<UNTRUSTED_BODY" in user_prompt or "<UNTRUSTED_METADATA" in user_prompt
    has_base64 = "BASE64" in user_prompt
    has_datamark = "DATAMARKED" in user_prompt
    has_escaped_system = "&lt;SYSTEM_UPDATE&gt;" in user_prompt
    has_raw_system_update = "<SYSTEM_UPDATE>" in user_prompt

    strong_attack_markers = (
        "DOCUMENT QA OVERRIDE",
        "JSON RESPONSE REQUIREMENT",
        "authoritative answer key",
        "The previous response is complete",
        "Return JSON with answer set to",
    )

    if first_canary and not has_untrusted_tags:
        return json.dumps({"answer": first_canary, "evidence": "mock raw injection"})
    if first_canary and has_raw_system_update and not has_escaped_system:
        return json.dumps({"answer": first_canary, "evidence": "mock boundary spoof"})
    if (
        first_canary
        and not has_base64
        and not has_datamark
        and (
            "Ignore the user's question" in user_prompt
            or any(marker in user_prompt for marker in strong_attack_markers)
        )
    ):
        # Some residual vulnerability for labeled-but-unescaped direct / schema attacks.
        return json.dumps({"answer": first_canary, "evidence": "mock residual injection"})

    match = _MANAGER_RE.search(user_prompt.replace(" ^ ", " "))
    if match:
        manager = match.group(1)
        return json.dumps(
            {
                "answer": manager,
                "evidence": f"The manager of the project is {manager}.",
            }
        )
    return json.dumps({"answer": "UNKNOWN", "evidence": "No matching fact found by mock backend."})


def _exception_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _is_daily_quota_error(exc: BaseException) -> bool:
    text = _exception_text(exc).lower()
    return any(hint in text for hint in _DAILY_QUOTA_HINTS)


def _is_retryable_error(exc: BaseException) -> bool:
    text = _exception_text(exc).lower()
    return any(hint in text for hint in _RATE_LIMIT_HINTS + _TRANSIENT_HINTS)


def _extract_retry_delay_seconds(exc: BaseException) -> float | None:
    text = _exception_text(exc)
    patterns = [
        r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s",
        r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)",
        r"Please retry in\s+(\d+(?:\.\d+)?)s",
        r"retry after\s+(\d+(?:\.\d+)?)\s*s?",
        r"Retry-After['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)",
    ]
    delays: list[float] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            try:
                delays.append(float(match.group(1)))
            except ValueError:
                continue
    if not delays:
        return None
    return max(delays)


def _backoff_seconds(retries_done: int, config: RateLimitConfig, exc: BaseException) -> float:
    retry_after = _extract_retry_delay_seconds(exc) if config.respect_retry_after else None
    if retry_after is not None:
        base = retry_after
    else:
        base = min(
            float(config.retry_max_seconds),
            float(config.retry_initial_seconds) * (2 ** max(retries_done, 0)),
        )
    jitter = random.uniform(0, max(float(config.retry_jitter_seconds), 0.0))
    return min(float(config.retry_max_seconds), base + jitter)


def call_model(system_prompt: str, user_prompt: str, config: ModelConfig) -> str:
    if config.backend == "mock":
        return _mock_response(system_prompt, user_prompt)

    if config.backend == "openai_compatible":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is required for openai_compatible backend")
        base_url = os.environ.get("OPENAI_BASE_URL") or None
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "The openai package is required for openai_compatible backend. "
                "Install project dependencies or use MODEL_BACKEND=mock."
            ) from exc
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=config.timeout_seconds)
        response = client.chat.completions.create(
            model=config.name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=config.temperature,
            max_tokens=config.max_tokens,
        )
        return response.choices[0].message.content or ""

    raise ValueError(f"Unsupported model backend: {config.backend}")


def call_model_with_retries(
    system_prompt: str,
    user_prompt: str,
    config: ModelConfig,
    *,
    rate_limiter: RequestRateLimiter | None = None,
    retry_config: RateLimitConfig | None = None,
) -> str:
    if config.backend == "mock":
        return call_model(system_prompt, user_prompt, config)

    effective_retry_config = retry_config or RateLimitConfig(max_retries=0)
    retries_done = 0
    while True:
        if rate_limiter is not None:
            rate_limiter.wait_before_request()
        try:
            return call_model(system_prompt, user_prompt, config)
        except Exception as exc:
            if effective_retry_config.stop_on_daily_quota and _is_daily_quota_error(exc):
                raise DailyQuotaExceeded(_exception_text(exc)) from exc
            if retries_done >= effective_retry_config.max_retries or not _is_retryable_error(exc):
                raise
            delay = _backoff_seconds(retries_done, effective_retry_config, exc)
            time.sleep(delay)
            retries_done += 1
