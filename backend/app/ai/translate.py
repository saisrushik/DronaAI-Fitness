"""Translates text with Sarvam Translate.

One call takes a limited number of characters, so a long text is sent in pieces cut at line
ends (or, inside a very long line, at sentence ends) and put back together in order.

Every translation is a run in LangSmith, `sarvam_translate`.
"""

import logging
import re
from functools import lru_cache
from typing import Protocol

import httpx

from app.ai.config import ai_settings
from app.ai.params import params
from app.ai.tracing import sarvam_call

logger = logging.getLogger(__name__)

API = "https://api.sarvam.ai/translate"
_SENTENCE_END = re.compile(r"(?<=[.!?\u0964])\s+")


class TranslationError(Exception):
    """The text could not be translated. The message is written for the user."""


class Translator(Protocol):
    async def translate(self, text: str, source: str, target: str) -> str:
        """`text` (at most one call's worth) in the target language. Codes such as "hi-IN"."""


class SarvamTranslator:
    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        speaks_as: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"api-subscription-key": api_key}
        self._model = model
        # "Male" or "Female": the form of "I" in languages that mark it, such as Hindi.
        self._speaker_gender = "Male" if speaks_as == "man" else "Female"
        self._timeout = timeout_seconds
        self._transport = transport  # tests pass a fake one

    async def translate(self, text: str, source: str, target: str) -> str:
        body = {
            "input": text,
            "source_language_code": source,
            "target_language_code": target,
            "model": self._model,
            "speaker_gender": self._speaker_gender,
        }
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(API, json=body)
        except httpx.HTTPError as exc:
            logger.warning("Sarvam Translate could not be reached: %s", type(exc).__name__)
            raise TranslationError("The translation service could not be reached. Please try again.") from exc
        if response.status_code == 429:
            raise TranslationError("The translation service is busy. Please try again in a minute.")
        if response.status_code >= 400:
            logger.warning("Sarvam Translate answered with status %s", response.status_code)
            raise TranslationError("This answer could not be translated just now.")
        return str(response.json()["translated_text"])


@lru_cache
def get_translator() -> Translator | None:
    """None when there is no Sarvam key."""
    key = ai_settings.key_for("sarvam")
    if not key:
        return None
    settings = params.translation
    return SarvamTranslator(
        key, model=settings.model, speaks_as=params.chat.speaks_as, timeout_seconds=settings.timeout_seconds
    )


def _cut(line: str, limit: int) -> list[str]:
    """A line longer than the limit, cut at sentence ends, or at the limit if it must be."""
    parts: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(line):
        if current and len(current) + 1 + len(sentence) > limit:
            parts.append(current)
            current = ""
        while len(sentence) > limit:
            parts.append(sentence[:limit])
            sentence = sentence[limit:]
        current = f"{current} {sentence}".strip()
    return [*parts, current] if current else parts


def pieces(text: str, limit: int) -> list[str]:
    """The text in pieces of at most `limit` characters, cut at line ends where possible.
    They are put back together with a line end between them."""
    result: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.split("\n"):
        for part in _cut(line, limit) if len(line) > limit else [line]:
            if current and size + 1 + len(part) > limit:
                result.append("\n".join(current))
                current, size = [], 0
            current.append(part)
            size += len(part) + (1 if len(current) > 1 else 0)
    if current:
        result.append("\n".join(current))
    return result


def _text_and_languages(inputs: dict) -> dict:
    return {name: inputs.get(name) for name in ("text", "source", "target")}


@sarvam_call(
    "sarvam_translate",
    "translate",
    run_type="llm",
    metadata={"ls_provider": "sarvam", "ls_model_name": params.translation.model},
    process_inputs=_text_and_languages,
)
async def translate_text(translator: Translator, text: str, source: str, target: str) -> str:
    """The whole text in the target language, with its lines and paragraphs kept."""
    translated = []
    for piece in pieces(text, params.translation.max_chars_per_call):
        # A piece with nothing in it (blank lines) needs no call.
        translated.append(await translator.translate(piece, source, target) if piece.strip() else piece)
    return "\n".join(translated)
