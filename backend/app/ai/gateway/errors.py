"""Sorts provider failures so the gateway knows whether to retry, repair or move on."""

import asyncio
import re
from enum import Enum


class FailureKind(str, Enum):
    TRANSIENT = "transient"  # timeout, connection error, 5xx: retry once, then next provider
    RATE_LIMITED = "rate_limited"  # 429: next provider now, pause this one
    UNUSABLE = "unusable"  # bad key, no credits, model removed: next provider, long pause
    REJECTED = "rejected"  # the provider refused this request (400): next provider, no retry
    BAD_OUTPUT = "bad_output"  # invalid or cut-off answer: one repair attempt


class GatewayError(Exception):
    """Base class for gateway failures."""


class BadOutput(GatewayError):
    """The provider answered, but not with a valid object for the schema."""

    def __init__(self, message: str, raw_text: str = "") -> None:
        super().__init__(message)
        self.raw_text = raw_text


class AllProvidersFailed(GatewayError):
    """Every provider was skipped or failed. `attempts` records what happened to each."""

    def __init__(self, attempts: list) -> None:
        super().__init__("No LLM provider could answer")
        self.attempts = attempts


_UNUSABLE_STATUS = {401, 402, 403, 404}
_REJECTED_STATUS = {400, 413, 422}
_STATUS_IN_TEXT = re.compile(r"\b(?:status(?:[ _]code)?|error code|http)\D{0,5}(\d{3})\b", re.I)


def status_code_of(exc: BaseException) -> int | None:
    """The HTTP status behind an SDK error, wherever that SDK keeps it."""
    for holder in (exc, getattr(exc, "response", None)):
        for name in ("status_code", "status", "http_status", "code"):
            value = getattr(holder, name, None)
            if isinstance(value, int) and 100 <= value <= 599:
                return value
    match = _STATUS_IN_TEXT.search(str(exc))
    return int(match.group(1)) if match else None


def retry_after_seconds(exc: BaseException) -> float | None:
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        value = headers.get("retry-after")
    except AttributeError:
        return None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def classify(exc: BaseException) -> FailureKind:
    if isinstance(exc, BadOutput):
        return FailureKind.BAD_OUTPUT
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError)):
        return FailureKind.TRANSIENT

    status = status_code_of(exc)
    if status == 429:
        return FailureKind.RATE_LIMITED
    if status in _UNUSABLE_STATUS:
        return FailureKind.UNUSABLE
    if status in _REJECTED_STATUS:
        return FailureKind.REJECTED
    if status is not None and status >= 500:
        return FailureKind.TRANSIENT

    name = type(exc).__name__.lower()
    if "ratelimit" in name or "resourceexhausted" in name:
        return FailureKind.RATE_LIMITED
    if "authentication" in name or "permission" in name or "notfound" in name:
        return FailureKind.UNUSABLE
    if "validation" in name or "outputparser" in name or "jsondecode" in name:
        return FailureKind.BAD_OUTPUT
    # Unknown errors are treated as temporary: one retry, then the next provider.
    return FailureKind.TRANSIENT


def describe(exc: BaseException, secrets: list[str]) -> str:
    """A short, key-free description of an error, safe to store and show to a coach."""
    status = status_code_of(exc)
    text = f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "") + f": {exc}"
    for secret in secrets:
        text = text.replace(secret, "***")
    return re.sub(r"\s+", " ", text)[:300]
