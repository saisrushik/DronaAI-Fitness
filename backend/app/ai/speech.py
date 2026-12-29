"""Voice for the chat assistant, with Sarvam's speech models.

- Speech to text (Saaras): what the user said, and the language they said it in. Filler
  words are taken out of it (`without_fillers`).
- Text to speech (Bulbul): an answer read aloud, in the language it is shown in.

Audio is passed on and returned; the app does not store it.

Each use is a run in LangSmith: `sarvam_saaras` and `sarvam_bulbul`. A trace shows the
text and the size of the audio, never the audio.
"""

import base64
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import httpx

from app.ai.chat.languages import LANGUAGES
from app.ai.config import ai_settings
from app.ai.params import params
from app.ai.tracing import sarvam_call
from app.ai.translate import pieces

logger = logging.getLogger(__name__)

LISTEN_API = "https://api.sarvam.ai/speech-to-text"
SPEAK_API = "https://api.sarvam.ai/text-to-speech"
# The languages Bulbul can speak: fewer than the assistant can write in.
SPEAKABLE = ("bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN")
# Where an MP4 file says what it is.
_MP4_BRAND = slice(4, 8)
_LIST_MARK = re.compile(r"^[ \t]*[-*\u2022][ \t]+", re.MULTILINE)

# --- Filler words in what was said ---
# Saaras already leaves most of them out in "transcribe" mode. These are the ones that still
# come through. Each list is kept short on purpose: a word is here only if dropping it
# cannot change what was asked.
# Sounds of hesitation, dropped wherever they stand: um, uh, uhm, erm, ah, hm, hmm, mhm.
# "er" is not one of them: "ER" is also where a person goes in an emergency.
_HESITATION = re.compile(r"u+m+|u+h+m*|e+r+m+|a+h+|h+m+|m+h+m+", re.IGNORECASE)
_HESITATIONS = frozenset({"हम्म", "उम्म", "హ్మ్", "ఉమ్"})
# Words that only start a sentence off, dropped when a comma follows: "So, tell me ...".
# "Okay" and "yes" are not here: on their own they are an answer.
# The Hindi and Telugu ones mean "so" and "I mean".
_OPENERS = r"(?:(?:okay|ok|alright|and|but)\s+)?so|well|like|you know|i mean|basically|तो|मतलब|అంటే|మరి"
_OPENER = re.compile(rf"^(?:{_OPENERS})\s*[,…]+\s*(?=\S)", re.IGNORECASE)
# The same in the middle of a sentence, between two commas: "I want, you know, more protein".
_ASIDE = re.compile(r",\s*(?:you know|i mean|like)\s*,", re.IGNORECASE)
_SENTENCE_ENDS = ".?!।"
_SENTENCE_BREAK = re.compile(rf"(?<=[{re.escape(_SENTENCE_ENDS)}])\s+")
_AROUND_A_WORD = ".,;:!?…।-\"'()"


class SpeechError(Exception):
    """Speech could not be turned into text, or text into speech. The message is written
    for the user; the status code is what the API answers with."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Heard:
    text: str
    # The code of the language that was spoken, when it was told with enough confidence
    # and is one the assistant can answer in. Otherwise None.
    language: str | None


class Listener(Protocol):
    async def transcribe(self, audio: bytes, kind: str) -> Heard:
        """What was said in a recording of this kind (see `audio_kind`)."""


class Speaker(Protocol):
    async def speak(self, text: str, language: str) -> bytes:
        """`text` (at most one call's worth) spoken in this language, as MP3."""


def audio_kind(audio: bytes) -> str | None:
    """webm, ogg, mp4, wav or mp3, told from the first bytes of the recording. None for
    anything else. The browser's own label for the recording is not trusted."""
    if audio.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if audio.startswith(b"OggS"):
        return "ogg"
    if audio[_MP4_BRAND] == b"ftyp":
        return "mp4"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "wav"
    if audio.startswith(b"ID3") or (len(audio) > 1 and audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0):
        return "mp3"
    return None


_MEDIA_TYPES = {"webm": "audio/webm", "ogg": "audio/ogg", "mp4": "audio/mp4", "wav": "audio/wav", "mp3": "audio/mpeg"}


def _problem(service: str, response: httpx.Response) -> SpeechError:
    if response.status_code == 429:
        return SpeechError(f"{service} is busy. Please try again in a minute.", 503)
    logger.warning("%s answered with status %s", service, response.status_code)
    return SpeechError(f"{service} is not available just now. Please try again.", 502)


class SarvamListener:
    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        min_confidence: float,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"api-subscription-key": api_key}
        self._model = model
        self._min_confidence = min_confidence
        self._timeout = timeout_seconds
        self._transport = transport  # tests pass a fake one

    async def transcribe(self, audio: bytes, kind: str) -> Heard:
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(
                    LISTEN_API,
                    files={"file": (f"speech.{kind}", audio, _MEDIA_TYPES[kind])},
                    # "unknown" asks Saaras to work out the language that is spoken.
                    data={"model": self._model, "mode": "transcribe", "language_code": "unknown"},
                )
        except httpx.HTTPError as exc:
            logger.warning("Sarvam speech to text could not be reached: %s", type(exc).__name__)
            raise SpeechError("Voice input could not be reached. Please try again.") from exc
        if response.status_code in (400, 415, 422):
            raise SpeechError("This recording could not be understood. Please record it again.", 422)
        if response.status_code >= 400:
            raise _problem("Voice input", response)
        heard = response.json()
        code = heard.get("language_code")
        confidence = heard.get("language_probability")
        sure = confidence is None or float(confidence) >= self._min_confidence
        return Heard(str(heard.get("transcript") or "").strip(), code if code in LANGUAGES and sure else None)


class SarvamSpeaker:
    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        voice: str,
        pace: float,
        temperature: float,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"api-subscription-key": api_key}
        self._settings = {
            "model": model,
            "speaker": voice,
            "pace": pace,
            "temperature": temperature,
            # Numbers, dates and units are read as words ("150 g" as "one hundred and fifty gram").
            "enable_preprocessing": True,
            "output_audio_codec": "mp3",
        }
        self._timeout = timeout_seconds
        self._transport = transport  # tests pass a fake one

    async def speak(self, text: str, language: str) -> bytes:
        body = {"text": text, "language_code": language, **self._settings}
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(SPEAK_API, json=body)
        except httpx.HTTPError as exc:
            logger.warning("Sarvam text to speech could not be reached: %s", type(exc).__name__)
            raise SpeechError("Read aloud could not be reached. Please try again.") from exc
        if response.status_code >= 400:
            raise _problem("Read aloud", response)
        # Each item is encoded on its own, so each is decoded on its own.
        return b"".join(base64.b64decode(part) for part in response.json()["audios"])


def _recording(inputs: dict) -> dict:
    return {"kind": inputs.get("kind"), "audio_bytes": len(inputs.get("audio") or b"")}


def _what_was_heard(heard: Heard) -> dict:
    return {"text": heard.text, "language": heard.language}


@sarvam_call(
    "sarvam_saaras",
    "speech_to_text",
    run_type="llm",
    metadata={"ls_provider": "sarvam", "ls_model_name": params.speech.stt_model},
    process_inputs=_recording,
    process_outputs=_what_was_heard,
)
async def listen(listener: Listener, audio: bytes, kind: str) -> Heard:
    """What was said in the recording, and in which language."""
    return await listener.transcribe(audio, kind)


def _text_to_say(inputs: dict) -> dict:
    return {"text": inputs.get("text"), "language": inputs.get("language")}


def _size_of_audio(audio: bytes) -> dict:
    return {"audio_bytes": len(audio)}


@sarvam_call(
    "sarvam_bulbul",
    "text_to_speech",
    run_type="llm",
    metadata={"ls_provider": "sarvam", "ls_model_name": params.speech.tts_model, "voice": params.speech.tts_voice},
    process_inputs=_text_to_say,
    process_outputs=_size_of_audio,
)
async def say(speaker: Speaker, text: str, language: str) -> bytes:
    """The text spoken in this language, as MP3."""
    return await speaker.speak(text, language)


@lru_cache
def get_listener() -> Listener | None:
    """None when there is no Sarvam key."""
    key = ai_settings.key_for("sarvam")
    if not key:
        return None
    settings = params.speech
    return SarvamListener(
        key,
        model=settings.stt_model,
        min_confidence=settings.min_language_confidence,
        timeout_seconds=settings.timeout_seconds,
    )


@lru_cache
def get_speaker() -> Speaker | None:
    """None when there is no Sarvam key."""
    key = ai_settings.key_for("sarvam")
    if not key:
        return None
    settings = params.speech
    return SarvamSpeaker(
        key,
        model=settings.tts_model,
        voice=settings.tts_voice,
        pace=settings.tts_pace,
        temperature=settings.tts_temperature,
        timeout_seconds=settings.timeout_seconds,
    )


def _is_hesitation(word: str) -> bool:
    bare = word.strip(_AROUND_A_WORD)
    return bool(bare) and (bool(_HESITATION.fullmatch(bare)) or bare in _HESITATIONS)


def _capitalised(text: str) -> str:
    return text[:1].upper() + text[1:]


def _without_hesitations(text: str) -> str:
    kept: list[str] = []
    starts_sentence = False  # the next word now starts a sentence, in place of a dropped one
    for word in text.split():
        if not _is_hesitation(word):
            kept.append(_capitalised(word) if starts_sentence else word)
            starts_sentence = False
        elif not kept or kept[-1][-1] in _SENTENCE_ENDS:
            starts_sentence = True
        elif word[-1] in _SENTENCE_ENDS:
            # "I want rice, um." keeps its full stop: "I want rice."
            kept[-1] = kept[-1].rstrip(",;:") + word[-1]
        elif word[-1] == "," and kept[-1][-1] == ",":
            # "I want, uh, more" loses both commas: "I want more".
            kept[-1] = kept[-1][:-1]
    return " ".join(kept)


def _without_opener(sentence: str) -> str:
    shorter = _OPENER.sub("", sentence, count=1)
    return sentence if shorter == sentence else _without_opener(_capitalised(shorter))


def _without_openers(text: str) -> str:
    return " ".join(_without_opener(sentence) for sentence in _SENTENCE_BREAK.split(text))


def without_fillers(text: str) -> str:
    """What was said, without the words that carry nothing: sounds of hesitation ("um",
    "uh") and a word that only starts a sentence off ("So, tell me ..."). Everything else
    stays as it was said. Empty when nothing else was said."""
    # Openers are looked for before and after: "So, um, what ..." and "Um, so, what ...".
    spoken = _without_openers(_ASIDE.sub(",", _without_hesitations(_without_openers(text))))
    return spoken.lstrip(" ,;:").strip()


def for_speaking(text: str) -> str:
    """The text as it should be said: the dash in front of a list item is not read out."""
    return _LIST_MARK.sub("", text).strip()


def spoken_parts(text: str) -> list[str]:
    """The text as it is read aloud: in parts cut at line and sentence ends. Bulbul takes
    longer the more it is given, so the first part is short, to be heard within a few
    seconds; the later ones are made while an earlier one plays."""
    settings = params.speech
    spoken = for_speaking(text)[: settings.tts_max_chars]
    first, *rest = pieces(spoken, settings.tts_first_part_chars) or [""]
    later = pieces("\n".join(rest), settings.tts_chars_per_part) if rest else []
    return [part for part in (first, *later) if part.strip()]
