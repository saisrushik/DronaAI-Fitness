"""Every Sarvam product the app uses is a run in LangSmith, and a trace never holds what
must not leave the app: a recording, a medical report, a phone number."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from langsmith import Client, traceable, tracing_context

from app.ai import prism, speech
from app.ai import translate as translation
from app.ai.documents import analysis
from app.ai.params import params
from tests.chat.test_chat import FakeReviewer
from tests.chat.test_voice import TELUGU, WEBM, FakeListener, FakeSpeaker, FakeTranslator
from tests.test_medical_documents import PDF, REPORT_TEXT, FakeReader, report

pytestmark = pytest.mark.asyncio


def _langsmith() -> MagicMock:
    """Stands in for LangSmith: remembers every run it is sent."""
    return MagicMock(spec=Client)


def _runs(langsmith: MagicMock) -> dict[str, SimpleNamespace]:
    """The runs that were sent, by name, each with what it shows went in and came out."""
    runs: dict[str, SimpleNamespace] = {}
    for method, _, sent in langsmith.method_calls:
        if method == "create_run":
            runs[sent["name"]] = SimpleNamespace(
                inputs=sent["inputs"], outputs=None, tags=sent["tags"], kind=sent["run_type"],
                metadata=sent["extra"]["metadata"],
            )
        elif method == "update_run":
            runs[sent["name"]].outputs = sent["outputs"]
    return runs


async def test_translation_voice_input_read_aloud_and_prism_are_each_a_run() -> None:
    langsmith = _langsmith()
    with tracing_context(enabled=True, client=langsmith):
        await translation.translate_text(FakeTranslator(), "Rest today.", "en-IN", "hi-IN")
        await speech.listen(FakeListener(), WEBM, "webm")
        await speech.say(FakeSpeaker(), "Rest today.", "en-IN")
        prism.ask(FakeReviewer(), "Rest today.", {"medicine": "Does it name a medicine?"})
    runs = _runs(langsmith)

    assert list(runs) == ["sarvam_translate", "sarvam_saaras", "sarvam_bulbul", "sarvam_prism"]
    # All of them are found in LangSmith with the one tag, and each by its product.
    assert [run.tags for run in runs.values()] == [
        ["sarvam", "translate"], ["sarvam", "speech_to_text"], ["sarvam", "text_to_speech"], ["sarvam", "prism"],
    ]
    assert runs["sarvam_translate"].inputs == {"text": "Rest today.", "source": "en-IN", "target": "hi-IN"}
    assert runs["sarvam_translate"].outputs == {"output": "<hi-IN> Rest today."}
    assert runs["sarvam_translate"].metadata["ls_model_name"] == params.translation.model
    # Of a recording and of the speech that was made, a trace has the size only.
    assert runs["sarvam_saaras"].inputs == {"kind": "webm", "audio_bytes": len(WEBM)}
    assert runs["sarvam_saaras"].outputs == {"text": TELUGU, "language": "te-IN"}
    assert runs["sarvam_bulbul"].inputs == {"text": "Rest today.", "language": "en-IN"}
    assert runs["sarvam_bulbul"].outputs == {"audio_bytes": len("[en-IN:Rest today.]".encode())}
    assert runs["sarvam_bulbul"].metadata["voice"] == params.speech.tts_voice


@traceable(name="model_call")
def _model_call(prompt: str) -> str:
    """Traced as a real model call is: with everything it was sent."""
    return prompt


class _Model:
    """Stands in for the gateway that analyses a document."""

    provider_names = ("sarvam",)

    async def generate(self, messages: list, schema: type, budget_seconds: float | None = None) -> tuple:
        _model_call(str(messages[-1].content))
        return report(), None


async def test_a_medical_document_is_traced_by_size_and_count_and_never_by_what_it_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(analysis, "get_reader", FakeReader)
    monkeypatch.setattr(analysis, "get_gateway", _Model)

    langsmith = _langsmith()
    with tracing_context(enabled=True, client=langsmith):
        stored, pages = await analysis.read_and_analyse("Test Customer blood report.pdf", PDF, "pdf", ("Test", "Customer"))
    assert stored["findings"] and pages == 2
    runs = _runs(langsmith)

    # The reading and the analysis, inside one run for the document. The model's own calls
    # are not there: they would carry the report.
    assert list(runs) == ["medical_document", "sarvam_document_ai", "sarvam_document_analysis"]
    assert runs["medical_document"].inputs == {"file_type": "pdf", "file_bytes": len(PDF)}
    assert runs["medical_document"].outputs["pages"] == 2 and runs["medical_document"].outputs["findings"] == 2
    assert runs["sarvam_document_ai"].outputs == {"pages": 2, "characters": len(REPORT_TEXT)}
    assert runs["sarvam_document_analysis"].outputs["is_medical_document"] is True
    assert runs["sarvam_document_analysis"].outputs["conditions"] == 1
    everything = repr(langsmith.method_calls)
    for private in ("blood report", "Test Customer", "glucose", "118", "CITY DIAGNOSTICS", "Review in 3 months"):
        assert private not in everything, private

    # The same model call made in the open is traced, with the report in it.
    in_the_open = _langsmith()
    with tracing_context(enabled=True, client=in_the_open):
        _model_call(REPORT_TEXT)
    assert "model_call" in _runs(in_the_open) and "glucose" in repr(in_the_open.method_calls)
