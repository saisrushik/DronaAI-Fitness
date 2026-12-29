"""Voice in the chat: a recording turned into text (Sarvam Saaras) and an answer read aloud
(Sarvam Bulbul). Both services are scripted."""

import base64
import json
from types import SimpleNamespace

import httpx
import pytest
from httpx import AsyncClient
from langchain_core.messages import AIMessage

from app.ai import speech
from app.ai import translate as translation
from app.ai.chat import safety
from app.ai.config import ai_settings
from app.ai.params import params
from app.ai.speech import Heard, SpeechError
from app.main import app
from tests.chat.test_chat import (  # noqa: F401 - `assistant` is a fixture
    SESSIONS,
    _answer,
    _ask,
    _customer_with_accepted_plan,
    _new_session,
    _sent_to_model,
    assistant,
)
from tests.conftest import COACH, CUSTOMER, login, register
from tests.test_requests import OTHER_COACH, _as

TRANSCRIBE = "/api/v1/chat/transcribe"
WEBM = b"\x1a\x45\xdf\xa3 a recording"
MP4 = b"\x00\x00\x00\x18ftypmp42 a recording"
TELUGU = "నా వర్కౌట్ ప్లాన్ లో ఈ రోజు ఏముంది?"


class FakeListener:
    """Stands in for Sarvam Saaras."""

    def __init__(self) -> None:
        self.heard: Heard | Exception = Heard(TELUGU, "te-IN")
        self.recordings: list[tuple[int, str]] = []

    async def transcribe(self, audio: bytes, kind: str) -> Heard:
        self.recordings.append((len(audio), kind))
        if isinstance(self.heard, Exception):
            raise self.heard
        return self.heard


class FakeSpeaker:
    """Stands in for Sarvam Bulbul: the "audio" is the text and the language it was given."""

    def __init__(self) -> None:
        self.said: list[tuple[str, str]] = []
        self.error: Exception | None = None

    async def speak(self, text: str, language: str) -> bytes:
        if self.error:
            raise self.error
        self.said.append((text, language))
        return f"[{language}:{text}]".encode()


class FakeTranslator:
    """Translates what a test lists; anything else is marked with the target language."""

    def __init__(self, known: dict[str, str] | None = None) -> None:
        self.known = known or {}
        self.calls: list[tuple[str, str, str]] = []
        self.error: Exception | None = None

    async def translate(self, text: str, source: str, target: str) -> str:
        self.calls.append((text, source, target))
        if self.error:
            raise self.error
        return self.known.get(text, f"<{target}> {text}")


@pytest.fixture
def voice(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    listener, speaker = FakeListener(), FakeSpeaker()
    monkeypatch.setattr(speech, "get_listener", lambda: listener)
    monkeypatch.setattr(speech, "get_speaker", lambda: speaker)
    return SimpleNamespace(listener=listener, speaker=speaker)


async def _record(client: AsyncClient, audio: bytes = WEBM, kind: str = "audio/webm;codecs=opus") -> httpx.Response:
    app.state.limiter.reset()  # these tests record more often than a person may
    return await client.post(TRANSCRIBE, content=audio, headers={"Content-Type": kind})


# --- Voice input ---


async def test_what_is_spoken_becomes_the_message_and_sets_the_answer_language(
    client: AsyncClient, voice: SimpleNamespace, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)

    # Spoken in Telugu: the text comes back in Telugu, with the language to answer in.
    heard = (await _record(client)).json()
    assert heard == {"text": TELUGU, "language": "te-IN"}
    assert voice.listener.recordings == [(len(WEBM), "webm")]
    done = (await _ask(client, session_id, heard["text"], language=heard["language"]))[-1][1]
    assert "Always answer in Telugu, written in its own script" in _sent_to_model(assistant.chat)[0]
    assert "Write the names of exercises and foods in Telugu script too" in _sent_to_model(assistant.chat)[0]
    assert "speak of yourself as a man" in _sent_to_model(assistant.chat)[0]  # the voice is a man's
    assert (done["message"]["language"], done["session"]["language"]) == ("te-IN", "te-IN")

    # The next message is spoken in English: the answer goes back to English.
    voice.listener.heard = Heard("What is in my workout plan today?", "en-IN")
    heard = (await _record(client, MP4, "audio/mp4")).json()
    assert heard["language"] == "en-IN" and voice.listener.recordings[-1][1] == "mp4"
    done = (await _ask(client, session_id, heard["text"], language=heard["language"]))[-1][1]
    assert "Always answer in English" in _sent_to_model(assistant.chat)[0]
    assert (done["message"]["language"], done["session"]["language"]) == ("en-IN", None)

    # When the language could not be told, none is given: the page leaves it as it was.
    # Filler words are taken out of what was said.
    voice.listener.heard = Heard("So, um, what is my workout tomorrow?", None)
    assert (await _record(client)).json() == {"text": "What is my workout tomorrow?", "language": None}
    monkeypatch.setattr(params.speech, "remove_fillers", False)
    assert (await _record(client)).json()["text"] == "So, um, what is my workout tomorrow?"

    # A coach can speak to the assistant as well.
    await register(client, COACH)
    await _as(client, COACH["email"])
    assert (await _record(client)).status_code == 200


async def test_a_recording_that_cannot_be_used_is_refused(
    client: AsyncClient, voice: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await _record(client)).status_code == 401  # signed out
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])

    async def refused(expected: int, part: str, **recording: object) -> None:
        response = await _record(client, **recording)  # type: ignore[arg-type]
        assert response.status_code == expected, response.text
        assert part in response.json()["detail"]

    # What the browser calls it does not decide what it is.
    await refused(415, "format that cannot be used", audio=b"%PDF-1.7 not a recording", kind="audio/webm")
    await refused(400, "No file was sent", audio=b"")
    monkeypatch.setattr(params.speech, "max_audio_mb", 1)
    too_long = WEBM + b"0" * (1024 * 1024)
    await refused(413, "too large", audio=too_long)

    async def in_pieces():  # no Content-Length is sent with a body given this way
        for start in range(0, len(too_long), 64 * 1024):
            yield too_long[start : start + 64 * 1024]

    streamed = await client.post(TRANSCRIBE, content=in_pieces(), headers={"Content-Type": "audio/webm"})
    assert streamed.status_code == 413 and streamed.json()["detail"] == "The recording is larger than 1 MB."
    assert voice.listener.recordings == []

    voice.listener.heard = Heard("", None)
    await refused(422, "No speech was heard")
    voice.listener.heard = Heard("Um, uh.", "en-IN")  # nothing but hesitation
    await refused(422, "No speech was heard")
    voice.listener.heard = SpeechError("Voice input is busy. Please try again in a minute.", 503)
    await refused(503, "Voice input is busy")
    monkeypatch.setattr(speech, "get_listener", lambda: None)
    await refused(503, "Voice input is switched off")
    monkeypatch.setattr(ai_settings, "AI_ENABLED", False)
    await refused(403, "The chat assistant is switched off")


# --- Read aloud ---


async def test_an_answer_is_read_aloud_in_the_language_it_is_shown_in(
    client: AsyncClient, voice: SimpleNamespace, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    translator = FakeTranslator()
    monkeypatch.setattr(translation, "get_translator", lambda: translator)
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)
    answer = "Walk for 30 minutes a day.\n\n- Drink water.\n- Sleep well."
    assistant.chat.script = [AIMessage(content=answer)]
    message = (await _ask(client, session_id, "How do I start?"))[-1][1]["message"]
    speak = f"/api/v1/chat/messages/{message['id']}/speech"

    async def audio(language: str, part: int = 0) -> tuple[bytes, int]:
        response = await client.post(speak, json={"language": language, "part": part})
        assert response.status_code == 200, response.text
        heard = response.json()
        assert heard["part"] == part
        return base64.b64decode(heard["audio"]), heard["parts"]

    # As written, in English. The dash of a list item is not read out.
    spoken = "Walk for 30 minutes a day.\n\nDrink water.\nSleep well."
    assert await audio("en-IN") == (f"[en-IN:{spoken}]".encode(), 1)
    assert voice.speaker.said == [(spoken, "en-IN")]

    # After it is translated into Telugu, the Telugu text is what is read, in Telugu.
    shown = (await client.post(f"/api/v1/chat/messages/{message['id']}/translate", json={"language": "te-IN"})).json()
    telugu, _ = await audio("te-IN")
    assert voice.speaker.said[-1] == (speech.for_speaking(shown["text"]), "te-IN")
    assert telugu.startswith(b"[te-IN:<te-IN> Walk for 30 minutes")
    assert len(translator.calls) == 1  # the translation kept with the answer is used
    # Asked for in a language it has not been translated into yet, it is translated first.
    await client.post(speak, json={"language": "hi-IN"})
    assert voice.speaker.said[-1][1] == "hi-IN" and [call[2] for call in translator.calls] == ["te-IN", "hi-IN"]

    # Bulbul speaks fewer languages than the assistant writes in.
    assamese = await client.post(speak, json={"language": "as-IN"})
    assert (assamese.status_code, assamese.json()["detail"]) == (400, "Read aloud is not available in Assamese yet.")
    assert (await client.post(speak, json={"language": "fr-FR"})).status_code == 422

    # A longer answer is read in parts, asked for one at a time, so the sound starts quickly.
    # The first part is the shortest, so that it is heard soon.
    monkeypatch.setattr(params.speech, "tts_first_part_chars", 30)
    monkeypatch.setattr(params.speech, "tts_chars_per_part", 12)
    assert await audio("en-IN", 0) == (b"[en-IN:Walk for 30 minutes a day.\n]", 3)
    assert await audio("en-IN", 1) == (b"[en-IN:Drink water.]", 3)
    assert await audio("en-IN", 2) == (b"[en-IN:Sleep well.]", 3)
    beyond = await client.post(speak, json={"language": "en-IN", "part": 3})
    assert (beyond.status_code, beyond.json()["detail"]) == (400, "There is nothing more to read aloud.")

    # Only an answer, only one's own, and failures are worded for the user.
    messages = (await client.get(f"{SESSIONS}/{session_id}/messages")).json()
    question_id = next(m["id"] for m in messages if m["role"] == "user")
    assert (await client.post(f"/api/v1/chat/messages/{question_id}/speech", json={"language": "en-IN"})).status_code == 404
    voice.speaker.error = SpeechError("Read aloud is busy. Please try again in a minute.", 503)
    busy = await client.post(speak, json={"language": "en-IN"})
    assert (busy.status_code, busy.json()["detail"]) == (503, "Read aloud is busy. Please try again in a minute.")
    monkeypatch.setattr(speech, "get_speaker", lambda: None)
    assert (await client.post(speak, json={"language": "en-IN"})).status_code == 503
    await register(client, OTHER_COACH)
    await _as(client, OTHER_COACH["email"])
    assert (await client.post(speak, json={"language": "en-IN"})).status_code == 404


# --- The checks that read English ---


async def test_a_message_in_another_language_is_put_into_english_for_the_safety_checks(
    client: AsyncClient, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    chest_pain, sore_knee = "నేను పరిగెత్తినప్పుడు ఛాతీ నొప్పి వస్తుంది", "నా మోకాలు నొప్పిగా ఉంది"
    translator = FakeTranslator({
        chest_pain: "I get chest pain when I run",
        sore_knee: "My knee hurts",
    })
    monkeypatch.setattr(translation, "get_translator", lambda: translator)
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)

    # Said in Telugu, it is still seen as a possible emergency, and answered in Telugu.
    events = await _ask(client, session_id, chest_pain, language="te-IN")
    assert _answer(events).startswith("<te-IN> This may be an emergency")
    assert events[-1][1]["message"]["language"] == "te-IN" and assistant.chat.calls == []
    assert translator.calls[0] == (chest_pain, "te-IN", "en-IN")

    # Prism reads the English for an injury; the model gets the message as it was written.
    assistant.reviewer.by_question = {"reports_injury": 0.9}
    events = await _ask(client, session_id, sore_knee, language="te-IN")
    assert any(state.endswith("The person wrote:\nMy knee hurts") for state in assistant.reviewer.states)
    assert _sent_to_model(assistant.chat)[-1] == sore_knee
    assert events[-1][1]["message"]["status"] == "complete"

    # If it cannot be translated, the turn goes on: the model's own rules are what is left.
    translator.error = RuntimeError("down")
    events = await _ask(client, session_id, chest_pain, language="te-IN")
    assert events[-1][0] == "done" and _sent_to_model(assistant.chat)[-1] == chest_pain
    # An English message needs no translation, and the fixed reply stays as it is.
    calls = len(translator.calls)
    events = await _ask(client, session_id, "I get chest pain when I run")
    assert _answer(events).startswith(safety.EMERGENCY_REPLY) and len(translator.calls) == calls


# --- The parts on their own ---


def test_a_recording_is_told_by_its_first_bytes() -> None:
    for audio, kind in (
        (WEBM, "webm"), (b"OggS\x00\x02", "ogg"), (MP4, "mp4"), (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav"),
        (b"ID3\x04\x00", "mp3"), (b"\xff\xf3\xc0\xc4", "mp3"), (b"RIFF\x24\x00\x00\x00AVI LIST", None),
        (b"%PDF-1.7", None), (b"<html>", None), (b"", None),
    ):
        assert speech.audio_kind(audio) == kind, audio
    assert speech.for_speaking("Steps:\n- Warm up\n  * Stretch\n3 - 4 sets, low-impact") == "Steps:\nWarm up\nStretch\n3 - 4 sets, low-impact"


def test_filler_words_are_taken_out_of_what_was_said() -> None:
    for said, kept in (
        ("So, tell me about the workout and diet plans for tomorrow.", "Tell me about the workout and diet plans for tomorrow."),
        ("Um, I want, uh, more protein. Hmm, is that fine?", "I want more protein. Is that fine?"),
        ("Okay so, what should I eat? Well, I mean, is rice fine?", "What should I eat? Is rice fine?"),
        ("I like rice, you know, with dal, um.", "I like rice, with dal."),
        ("तो, मुझे कल का वर्कआउट बताओ।", "मुझे कल का वर्कआउट बताओ।"),
        ("అంటే, రేపు నా వర్కౌట్ ఏమిటి?", "రేపు నా వర్కౌట్ ఏమిటి?"),
        ("Uh, um.", ""),
        # What carries meaning stays: an answer, a word that only looks like a filler.
        ("Okay.", "Okay."),
        ("Well done so far, like I said.", "Well done so far, like I said."),
        ("So far I lost 2 kg.", "So far I lost 2 kg."),
        ("I went to the ER after the run.", "I went to the ER after the run."),
        ("నా వర్కౌట్ ప్లాన్ లో ఈ రోజు ఏముంది?", "నా వర్కౌట్ ప్లాన్ లో ఈ రోజు ఏముంది?"),
    ):
        assert speech.without_fillers(said) == kept, said


async def test_sarvam_is_asked_for_the_language_and_for_mp3() -> None:
    seen: list[dict] = []

    def saaras(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("latin-1")
        seen.append({"key": request.headers["api-subscription-key"], "body": body})
        return httpx.Response(200, json=saaras.reply) if isinstance(saaras.reply, dict) else httpx.Response(saaras.reply)

    def listener() -> speech.SarvamListener:
        return speech.SarvamListener(
            "secret", model="saaras:v4", min_confidence=0.6, timeout_seconds=5, transport=httpx.MockTransport(saaras)
        )

    saaras.reply = {"transcript": f" {TELUGU} ", "language_code": "te-IN", "language_probability": 0.97}
    assert await listener().transcribe(WEBM, "webm") == Heard(TELUGU, "te-IN")
    sent = seen[0]["body"]
    assert seen[0]["key"] == "secret" and 'filename="speech.webm"' in sent and "audio/webm" in sent
    for field, value in (("model", "saaras:v4"), ("mode", "transcribe"), ("language_code", "unknown")):
        assert f'name="{field}"\r\n\r\n{value}' in sent
    # A language it is not sure of, or one the assistant does not answer in, is not passed on.
    saaras.reply = {"transcript": "ok", "language_code": "hi-IN", "language_probability": 0.4}
    assert await listener().transcribe(WEBM, "webm") == Heard("ok", None)
    saaras.reply = {"transcript": "bonjour", "language_code": "fr-FR", "language_probability": 0.99}
    assert await listener().transcribe(WEBM, "webm") == Heard("bonjour", None)
    saaras.reply = {"transcript": ""}  # silence
    assert await listener().transcribe(WEBM, "webm") == Heard("", None)
    saaras.reply = 400
    with pytest.raises(SpeechError, match="could not be understood") as refused:
        await listener().transcribe(WEBM, "webm")
    assert refused.value.status_code == 422

    asked: list[dict] = []

    def bulbul(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content))
        if len(asked) > 1:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"audios": [base64.b64encode(b"\xff\xf3 one").decode(), base64.b64encode(b" two").decode()]})

    speaker = speech.SarvamSpeaker(
        "secret", model="bulbul:v4-flash", voice="girish_hi_devotional", pace=0.9, temperature=0.4, timeout_seconds=5,
        transport=httpx.MockTransport(bulbul),
    )
    assert await speaker.speak("నమస్తే", "te-IN") == b"\xff\xf3 one two"
    assert asked[0] == {
        "text": "నమస్తే", "language_code": "te-IN", "model": "bulbul:v4-flash", "speaker": "girish_hi_devotional",
        "pace": 0.9, "temperature": 0.4, "enable_preprocessing": True, "output_audio_codec": "mp3",
    }
    with pytest.raises(SpeechError, match="busy"):
        await speaker.speak("నమస్తే", "te-IN")
