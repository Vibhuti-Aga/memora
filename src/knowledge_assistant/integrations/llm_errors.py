"""Shared classification and retry timing for model provider errors."""

import re
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


class LLMRateLimitError(RuntimeError):
    """The model provider rejected a request because its quota was exhausted."""


def is_rate_limit_error(error: Exception) -> bool:
    message = str(error).upper()
    # Google RESOURCE_EXHAUSTED commonly means a hard free-tier quota cap;
    # Groq's 429 rate_limit_exceeded can recover after its advised short wait.
    return (
        "RESOURCE_EXHAUSTED" in message
        or "RATE_LIMIT_EXCEEDED" in message
        or "RATE LIMIT REACHED" in message
        or ("429" in message and ("QUOTA" in message or "RATE" in message))
    )


def provider_retry_delay(error: Exception, fallback: float) -> float:
    """Honor provider-advised wait intervals, with a bounded fallback delay."""
    match = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*s", str(error), re.IGNORECASE)
    if match:
        return min(max(float(match.group(1)), 0.5), 120.0)
    return fallback


def invoke_with_retry(
    operation: str,
    call: Callable[[], T],
    attempts: int,
    *,
    fail_fast_on_quota: bool = False,
) -> T:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except Exception as exc:
            last_error = exc
            if fail_fast_on_quota and is_rate_limit_error(exc):
                raise LLMRateLimitError(
                    "LLM request limit reached. Wait for the quota window to reset or use a project with available quota."
                ) from exc
            if attempt < attempts:
                time.sleep(provider_retry_delay(exc, min(2 ** (attempt - 1), 8)))
    raise RuntimeError(f"{operation} failed after {attempts} attempts: {last_error}") from last_error
