"""Google embeddings for handbook chunks and search queries."""

import logging
import re
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from app.ai.config import AISettings
from app.ai.gateway.errors import FailureKind, classify
from app.ai.params import EmbeddingParams, params

logger = logging.getLogger(__name__)

MAX_RETRIES = 6
DOCUMENT_TASK, QUERY_TASK = "RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"
# Google's limits are per minute, so a rate-limited call waits about this long.
RATE_LIMIT_WAIT_SECONDS = 35.0
MAX_WAIT_SECONDS = 120.0
_RETRY_HINT = re.compile(r"retry(?:Delay)?['\"]?\s*(?:in|:)\s*['\"]?(\d+(?:\.\d+)?)\s*s", re.I)
_RATE_LIMIT = re.compile(r"\b429\b|RESOURCE_EXHAUSTED|quota|rate.?limit", re.I)
_DAILY = re.compile(r"per.?day", re.I)


class Embedder(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class EmbeddingError(RuntimeError):
    """Embedding could not be completed. The message says why, without any key."""


def _full_text(exc: BaseException) -> str:
    """The error and what caused it; SDK wrappers often hide the useful part in the cause."""
    parts, seen = [], 0
    current: BaseException | None = exc
    while current is not None and seen < 4:
        parts.append(f"{type(current).__name__}: {current}")
        current, seen = current.__cause__ or current.__context__, seen + 1
    return " <- ".join(parts)


def _reason(exc: BaseException, secrets: Sequence[str]) -> str:
    text = _full_text(exc)
    for secret in secrets:
        text = text.replace(secret, "***")
    return re.sub(r"\s+", " ", text)[:260]


class GoogleEmbedder:
    """Embeds in small batches and waits out rate limits, which the free tier hits easily."""

    def __init__(
        self,
        client: Any,
        dimensions: int,
        batch_delay_seconds: float = 0.0,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = MAX_RETRIES,
        secrets: Sequence[str] = (),
        batch_size: int = params.embeddings.batch_size,
    ) -> None:
        self._client = client
        self._dimensions = dimensions
        self._batch_size = batch_size
        self._batch_delay = batch_delay_seconds
        self._sleep = sleep
        self._max_retries = max_retries
        self._secrets = list(secrets)

    def _wait_for(self, text: str, rate_limited: bool, attempt: int) -> float:
        hint = _RETRY_HINT.search(text)
        if hint:
            return min(float(hint.group(1)) + 2.0, MAX_WAIT_SECONDS)
        if rate_limited:
            return min(RATE_LIMIT_WAIT_SECONDS * (attempt + 1), MAX_WAIT_SECONDS)
        return min(2.0 * 2**attempt, MAX_WAIT_SECONDS)

    def _with_retry(self, call: Callable[[], Any]) -> Any:
        for attempt in range(self._max_retries + 1):
            try:
                return call()
            except Exception as exc:  # noqa: BLE001
                text = _full_text(exc)
                reason = _reason(exc, self._secrets)
                rate_limited = classify(exc) is FailureKind.RATE_LIMITED or bool(_RATE_LIMIT.search(text))
                if rate_limited and _DAILY.search(text):
                    raise EmbeddingError(
                        f"Google's daily free limit for embeddings is used up. Run this again "
                        f"tomorrow; everything stored so far is kept. ({reason})"
                    ) from exc
                if classify(exc) is FailureKind.UNUSABLE:
                    raise EmbeddingError(f"Google rejected the request: {reason}") from exc
                if attempt == self._max_retries:
                    raise EmbeddingError(f"Embedding kept failing: {reason}") from exc

                wait = self._wait_for(text, rate_limited, attempt)
                cause = "Google's rate limit was reached" if rate_limited else "The embedding call failed"
                logger.warning("%s; waiting %.0fs before trying again. (%s)", cause, wait, reason)
                self._sleep(wait)
        raise RuntimeError("unreachable")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            vectors += self._with_retry(
                lambda batch=batch: self._client.embed_documents(
                    batch, task_type=DOCUMENT_TASK, output_dimensionality=self._dimensions
                )
            )
            if self._batch_delay and start + self._batch_size < len(texts):
                self._sleep(self._batch_delay)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._with_retry(
            lambda: self._client.embed_query(
                text, task_type=QUERY_TASK, output_dimensionality=self._dimensions
            )
        )


def build_embedder(
    settings: AISettings,
    batch_delay_seconds: float = 0.0,
    max_retries: int = MAX_RETRIES,
    embeddings: EmbeddingParams = params.embeddings,
) -> GoogleEmbedder | None:
    """None when no Google key is configured. Ingestion waits out rate limits; a plan request
    passes `max_retries=0` so it never keeps a coach waiting."""
    key = settings.key_for("gemini")
    if not key:
        return None
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    client = GoogleGenerativeAIEmbeddings(model=embeddings.model, google_api_key=key)
    return GoogleEmbedder(
        client,
        embeddings.dimensions,
        batch_delay_seconds,
        max_retries=max_retries,
        secrets=settings.secret_values(),
        batch_size=embeddings.batch_size,
    )
