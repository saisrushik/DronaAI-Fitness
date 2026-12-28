"""Medical documents: upload, analysis, medical history, plans, chat and translation.
Sarvam Document AI, the analysis model and Sarvam Translate are all scripted."""

import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from httpx import AsyncClient
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.ai import service
from app.ai import translate as translation
from app.ai.config import ai_settings
from app.ai.documents import analysis
from app.ai.documents.analysis import Finding, ReportAnalysis, flag_from_range
from app.ai.documents.reader import DocumentError, ReadDocument, SarvamDocumentReader, plain_tables
from app.ai.documents.redact import redact
from app.ai.gateway.router import text_of
from app.ai.params import params
from app.db.models import MedicalDocument
from app.main import app
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance
from tests.ai.test_plan_generation import SAFE, workout_draft
from tests.chat.test_chat import (  # noqa: F401 - `assistant` is a fixture
    SESSIONS,
    _answer,
    _ask,
    _new_session,
    _sent_to_model,
    _tool_said,
    _wants,
    assistant,
)
from tests.conftest import COACH, CUSTOMER, CUSTOMER_PROFILE, login, register
from tests.test_ai_plans_api import _coach_with_customer
from tests.test_requests import OTHER_COACH, _as

DOCUMENTS = "/api/v1/medical-documents"
PDF = b"%PDF-1.7 a sample report"
PNG = b"\x89PNG\r\n\x1a\n a sample scan"
# As Document AI returns it: the patient is named, and the lab has a phone and record numbers.
REPORT_TEXT = """## CITY DIAGNOSTICS LABORATORY
14 Lake View Road, Pune | Phone 020-5550-0142 | help@citylab.example
Patient name: Test Customer Age / Sex: 34 years / Male
Patient ID: CDL-2026-0098431 Referred by: Dr. S. Mehta
blood sugar and counts
Fasting plasma glucose | 118 | mg/dL | 70 - 99 | HIGH
Total WBC count | 7200 | /cu mm | 4000 - 11000
Remarks: fasting glucose is in the pre-diabetes range. Review in 3 months."""


def report(**changes: object) -> ReportAnalysis:
    values: dict = {
        "is_medical_document": True,
        "document_type": "blood test report",
        "report_date": "20 December 2026",
        "summary": "The report shows a fasting glucose of 118 mg/dL, above the printed range.",
        "findings": [
            Finding(name="Fasting plasma glucose", value="118", unit="mg/dL", reference_range="70 - 99", flag="HIGH"),
            Finding(name="Total WBC count", value="7200 /cu mm", reference_range="4000 - 11000", flag="normal"),
        ],
        "conditions": ["pre-diabetes range fasting glucose"],
        "medicines": [],
        "doctor_advice": ["Review in 3 months"],
        "exercise_precautions": ["Build up aerobic exercise gradually"],
        "diet_precautions": ["Limit refined sugar and sweet drinks"],
        "protect_areas": [],
        "condition_codes": [],
    }
    return ReportAnalysis(**{**values, **changes})


class FakeReader:
    """Stands in for Sarvam Document AI."""

    def __init__(self) -> None:
        self.text, self.pages, self.error = REPORT_TEXT, 2, None
        self.files: list[tuple[str, str, int]] = []

    async def read(self, name: str, content: bytes, file_type: str) -> ReadDocument:
        self.files.append((name, file_type, len(content)))
        if self.error:
            raise self.error
        return ReadDocument(self.text, self.pages)


@pytest.fixture
def documents(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A scripted reader and analysis model. Tests set `documents.chat.script`."""
    reader, chat = FakeReader(), FakeChat([report()])
    monkeypatch.setattr(analysis, "get_reader", lambda: reader)
    monkeypatch.setattr(analysis, "get_gateway", lambda: gateway_of(chat))
    return SimpleNamespace(reader=reader, chat=chat)


async def _upload(
    client: AsyncClient, content: bytes = PDF, name: str = "blood report.pdf", source: str = "profile"
) -> httpx.Response:
    return await client.post(
        DOCUMENTS, params={"name": name, "source": source}, content=content,
        headers={"Content-Type": "application/pdf"},
    )


async def _customer_with_coach(client: AsyncClient) -> str:
    """Leaves CUSTOMER logged in, linked to COACH. Returns the customer's ID."""
    customer_id = await _coach_with_customer(client)
    await _as(client, CUSTOMER["email"])
    return customer_id


async def _notices(client: AsyncClient) -> list[str]:
    return [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]


# --- Upload, medical history, delete ---


async def test_an_uploaded_report_is_analysed_and_kept_as_medical_history(
    client: AsyncClient, documents: SimpleNamespace
) -> None:
    customer_id = await _customer_with_coach(client)
    response = await _upload(client, name="..\\scans\\My <b>blood<b> report!.PDF")
    assert response.status_code == 201, response.text
    document = response.json()

    # The kind of file is told from its first bytes, and the name is made safe to show.
    assert (document["file_name"], document["file_type"], document["pages"]) == ("My b blood b report.pdf", "pdf", 2)
    assert (document["size_bytes"], document["source"]) == (len(PDF), "profile")
    assert documents.reader.files == [("My b blood b report.pdf", "pdf", len(PDF))]
    record = document["analysis"]
    assert record["document_type"] == "blood test report" and record["conditions"] == ["pre-diabetes range fasting glucose"]
    assert record["findings"][0] == {
        "name": "Fasting plasma glucose", "value": "118 mg/dL", "reference_range": "70 - 99", "flag": "high",
    }

    # The model that analyses it is not shown who the patient is; the results are untouched.
    sent = text_of(documents.chat.calls[0][-1])
    for identifying in ("Test Customer", "CDL-2026-0098431", "020-5550-0142", "Mehta", "citylab.example"):
        assert identifying not in sent
    for result in ("Fasting plasma glucose | 118 | mg/dL | 70 - 99 | HIGH", "7200 | /cu mm | 4000 - 11000", "34 years"):
        assert result in sent

    # Only the analysis is stored: no file, no text of the document.
    async with client.session_factory() as db:  # type: ignore[attr-defined]
        stored = (await db.scalars(select(MedicalDocument))).one()
    assert "Lake View Road" not in json.dumps({c.key: str(getattr(stored, c.key)) for c in stored.__table__.columns})
    assert [d["id"] for d in (await client.get(DOCUMENTS)).json()] == [document["id"]]
    exported = (await client.get("/api/v1/auth/me/export")).json()["medical_history"]
    assert exported[0]["analysis"]["summary"] == record["summary"]

    # The coach is told that there is something new, and sees the analysis on the customer's page.
    await _as(client, COACH["email"])
    assert "Test Customer added a medical document (blood test report) to their history." in await _notices(client)
    detail = (await client.get(f"/api/v1/coach/customers/{customer_id}")).json()
    assert detail["medical_history"][0]["analysis"]["exercise_precautions"] == ["Build up aerobic exercise gradually"]
    assert (await client.get(DOCUMENTS)).status_code == 403  # a coach has no medical history of their own

    # Nobody else can delete it. The customer can, for example after they have recovered.
    await register(client, {**CUSTOMER, "email": "other@test.com"})
    await _as(client, "other@test.com")
    assert (await client.get(DOCUMENTS)).json() == []
    assert (await client.delete(f"{DOCUMENTS}/{document['id']}")).status_code == 404
    await _as(client, CUSTOMER["email"])
    deleted = await client.delete(f"{DOCUMENTS}/{document['id']}")
    assert deleted.json() == {"message": "The document was removed from your medical history."}
    assert (await client.get(DOCUMENTS)).json() == []
    assert (await client.delete(f"{DOCUMENTS}/{document['id']}")).status_code == 404
    await _as(client, COACH["email"])
    assert "Test Customer removed a medical document (blood test report) from their history." in await _notices(client)
    assert (await client.get(f"/api/v1/coach/customers/{customer_id}")).json()["medical_history"] == []


async def test_a_file_that_cannot_be_used_is_refused_and_nothing_is_stored(
    client: AsyncClient, documents: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])

    async def refused(expected: int, part: str, **upload: object) -> None:
        app.state.limiter.reset()  # this test uploads more often than a person may
        response = await _upload(client, **upload)  # type: ignore[arg-type]
        assert response.status_code == expected, response.text
        assert part in response.json()["detail"]

    # What the file is called, and what the browser says it is, do not decide its type.
    await refused(415, "Only PDF, PNG and JPG", content=b"GIF89a not allowed", name="report.pdf")
    await refused(400, "No file was sent", content=b"")
    assert documents.reader.files == []

    # Over the size limit: stopped by its declared size, and by counting when it declares none.
    monkeypatch.setattr(params.documents, "max_file_mb", 1)
    too_large = PDF + b"0" * (1024 * 1024)
    await refused(413, "too large", content=too_large)

    async def in_pieces():  # no Content-Length is sent with a body given this way
        for start in range(0, len(too_large), 64 * 1024):
            yield too_large[start : start + 64 * 1024]

    app.state.limiter.reset()
    streamed = await client.post(DOCUMENTS, params={"name": "big.pdf"}, content=in_pieces())
    assert streamed.status_code == 413 and streamed.json()["detail"] == "The file is larger than 1 MB."
    assert documents.reader.files == []

    # A photo with nothing to read, a document that is not medical, and services that fail.
    documents.reader.text = "  \n "
    await refused(422, "No text could be read")
    documents.reader.text = REPORT_TEXT
    documents.chat.script = [report(is_medical_document=False, summary="", findings=[])]
    await refused(422, "does not look like a medical document")
    documents.chat.script = [HttpError(500)]
    await refused(503, "could not be analysed just now")
    documents.reader.error = DocumentError("The document reader is busy. Please try again in a minute.", 503)
    await refused(503, "reader is busy")
    documents.reader.error = None
    monkeypatch.setattr(ai_settings, "AI_ENABLED", False)
    await refused(503, "Document analysis is switched off")
    assert (await client.get(DOCUMENTS)).json() == []

    # A customer keeps a limited number of documents.
    monkeypatch.setattr(ai_settings, "AI_ENABLED", True)
    monkeypatch.setattr(params.documents, "max_per_customer", 1)
    documents.chat.script = [report()]
    assert (await _upload(client, content=PNG, name="scan.png")).json()["file_type"] == "png"
    await refused(409, "Delete one you no longer need first")


async def test_a_result_is_marked_from_its_printed_range_not_from_the_models_word(
    client: AsyncClient, documents: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    platelets = Finding(name="Platelet count", value="2.6 lakh", reference_range="1.5 - 4.5", flag="low")
    mistaken = report(summary="The report shows a low platelet count.", findings=[platelets])
    corrected = report(summary="The report is a blood count.", findings=[platelets.model_copy(update={"flag": "normal"})])
    documents.chat.script = [mistaken, corrected]

    record = (await _upload(client)).json()["analysis"]

    # The model is told what the range says and asked again, so its summary does not repeat it.
    assert (record["summary"], record["findings"][0]["flag"]) == ("The report is a blood count.", "normal")
    again = text_of(documents.chat.calls[1][-1])
    assert "- Platelet count: 2.6 lakh against 1.5 - 4.5 is normal" in again
    # If it does not correct itself, the stored flag still comes from the range.
    documents.chat.script = [mistaken]
    assert (await _upload(client)).json()["analysis"]["findings"][0]["flag"] == "normal"

    for value, printed, expected in (
        ("118 mg/dL", "70 - 99", "high"), ("38", "above 40", "low"), ("6.3 %", "below 5.7", "high"),
        ("5.7", "below 5.7", "high"), ("45 U/L", "up to 45", "normal"), ("7,200 /cu mm", "4,000 - 11,000", "normal"),
        ("0.9 ng/mL", "0.8 to 2.0", "normal"), ("4.6", "5.1 \u2013 14.1", "low"), ("41", "< 45", "normal"),
        # Not worked out: two numbers, a range in words, no range, another unit.
        ("148 / 94 mmHg", "90 - 120", None), ("12", "men 13 - 17, women 12 - 15", None), ("8.9", "", None),
        ("2.6 lakh", "150000 - 450000", None), ("negative", "negative", None),
    ):
        assert flag_from_range(value, printed) == expected, (value, printed)


# --- Plans ---


async def test_the_medical_history_is_given_to_the_plan_writer(
    client: AsyncClient, documents: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer, retriever = FakeChat([workout_draft(SAFE, days=4)]), FakeRetriever(guidance())
    monkeypatch.setattr(service, "get_gateway", lambda: gateway_of(writer))
    monkeypatch.setattr(service, "get_retriever", lambda: retriever)
    customer_id = await _customer_with_coach(client)
    # Only the app's own body areas and conditions are kept from what the model names.
    documents.chat.script = [report(protect_areas=["Knee", "spine"], condition_codes=["hypertension", "flu"])]
    uploaded = (await _upload(client)).json()
    document_id = uploaded["id"]
    assert (uploaded["analysis"]["protect_areas"], uploaded["analysis"]["condition_codes"]) == (["knee"], ["hypertension"])

    await _as(client, COACH["email"])
    plans = f"/api/v1/coach/customers/{customer_id}/plans"
    draft = (await client.post(plans, json={"plan_type": "workout"})).json()

    # The writer sees the summary, the conditions, the advice and the precautions for training.
    asked = text_of(writer.calls[0][-1])
    history = asked.split("Medical history, from medical documents the customer uploaded")[1].split("Decided by the app")[0]
    assert "- blood test report, dated 20 December 2026: The report shows a fasting glucose of 118 mg/dL" in history
    assert "Conditions stated: pre-diabetes range fasting glucose" in history
    assert "Training precautions: Build up aerobic exercise gradually" in history
    assert "Limit refined sugar" not in history  # the eating precautions are for the diet plan
    assert retriever.queries[0] == "training with pre-diabetes range fasting glucose"
    # Telling the model is not relied on: exercises that load the knee are not offered to it,
    # and the plan is drafted in safe mode, by the same code that handles the profile.
    offered = asked.split("Allowed exercises")[1].split("Reference guidance")[0]
    assert "- Lat pulldown" in offered
    for left_out in ("Goblet squat", "Lunges", "Leg press", "Burpees", "Kettlebell swings"):
        assert f"- {left_out}\n" not in offered
    assert '"body_part": "knee"' in asked and '"safe_mode": true' in asked
    # The coach is told what the draft rests on and what was done because of it.
    assert draft["generation_meta"]["medical_documents"] == 1
    events = {event["rule"]: event["detail"] for event in draft["content"]["safety"]}
    assert "left out because of it: knee" in events["medical_history"]
    assert "not in the customer's health details (high blood pressure)" in events["medical_history"]
    # The customer's own profile is not changed by any of this.
    profile = (await client.get(f"/api/v1/coach/customers/{customer_id}")).json()
    assert (profile["injuries"], profile["medical_conditions"]) == ([], [])
    # A diet plan gets the eating precautions, and is built for the customer as they are.
    writer.script = [HttpError(500)]
    diet = (await client.post(plans, json={"plan_type": "diet"})).json()
    asked_for_diet = text_of(writer.calls[-1][-1])
    assert "Eating precautions: Limit refined sugar and sweet drinks" in asked_for_diet
    assert '"safe_mode": false' in asked_for_diet and "Build up aerobic exercise" not in asked_for_diet
    assert "does not read it" in {e["rule"]: e["detail"] for e in diet["content"]["safety"]}["medical_history"]
    writer.script = [workout_draft(SAFE, days=4)]

    # Once the customer deletes it, a new draft is written without it.
    await _as(client, CUSTOMER["email"])
    await client.delete(f"{DOCUMENTS}/{document_id}")
    await _as(client, COACH["email"])
    again = (await client.post(plans, json={"plan_type": "workout"})).json()
    assert "summarised by the app:\nNone on file." in text_of(writer.calls[-1][-1])
    assert again["generation_meta"]["medical_documents"] == 0
    assert "medical_history" not in [event["rule"] for event in again["content"]["safety"]]


# --- Chat ---


async def test_a_customer_attaches_a_report_in_the_chat_and_asks_about_it_over_several_turns(
    client: AsyncClient, documents: SimpleNamespace, assistant: SimpleNamespace  # noqa: F811
) -> None:
    customer_id = await _customer_with_coach(client)
    session_id = await _new_session(client)
    document = (await _upload(client, source="chat")).json()
    reference = document["id"][:8]

    async def ask(text: str, **sent: str) -> list:
        body = {"content": text, **sent}
        response = await client.post(f"{SESSIONS}/{session_id}/messages", json=body)
        assert response.status_code == 200, response.text
        blocks = [block.split("\n", 1) for block in response.text.strip().split("\n\n")]
        return [(name.removeprefix("event: "), json.loads(data.removeprefix("data: "))) for name, data in blocks]

    # The document is sent with the message, and the assistant reads its analysis with a tool.
    reply = "Your fasting glucose is 118 mg/dL, above the range printed on the report. Ask your doctor what it means."
    assistant.chat.script = [_wants("read_medical_document", reference=reference), AIMessage(content=reply)]
    events = await ask("Please go through the medical document I uploaded.", document_id=document["id"])
    assert events[0][1]["message"]["attachment"] == {"id": document["id"], "name": "blood report.pdf"}
    assert "Reading your medical document" in [d["text"] for n, d in events if n == "status"]
    system, question = _sent_to_model(assistant.chat, 0)
    assert f"oldest first: blood report.pdf (reference {reference})" in system
    assert question.endswith(f"\n[Attached medical document: blood report.pdf, reference {reference}]")
    read = _tool_said(assistant.chat)
    assert "Fasting plasma glucose: 118 mg/dL (reference range 70 - 99) [high]" in read
    assert "Doctor's advice as written on it: Review in 3 months" in read and "not a diagnosis" in read
    assert {"get_my_medical_history", "read_medical_document"} <= set(assistant.chat.tools)

    # A follow-up needs no second attachment: the conversation still knows the document.
    assistant.chat.script = [_wants("read_medical_document", reference=reference), AIMessage(content="It is in range.")]
    events = await ask("and my white cell count?")
    assert events[0][1]["message"]["attachment"] is None
    sent = _sent_to_model(assistant.chat, -2)
    assert f"blood report.pdf (reference {reference})" in sent[0]
    assert sent[1].endswith(f"reference {reference}]") and sent[2] == reply and sent[3] == "and my white cell count?"
    assert "Total WBC count: 7200 /cu mm (reference range 4000 - 11000) [normal]" in _tool_said(assistant.chat)
    stored = (await client.get(f"{SESSIONS}/{session_id}/messages")).json()
    assert [m["attachment"] is not None for m in stored] == [True, False, False, False]

    assistant.chat.script = [_wants("get_my_medical_history"), AIMessage(content="One document.")]
    await ask("what have I uploaded so far?")
    assert f"Document {reference}: blood test report, dated 20 December 2026 (file blood report.pdf" in _tool_said(assistant.chat)

    # The coach reads it for a customer they have selected, and nobody else's document can be sent.
    await _as(client, COACH["email"])
    assistant.chat.script = [_wants("get_customer_medical_history", customer="test"), AIMessage(content="Noted.")]
    await _ask(client, await _new_session(client), "@test any medical history?", focus_id=customer_id)
    assert "Training precautions: Build up aerobic exercise gradually" in _tool_said(assistant.chat)
    theirs = await _new_session(client)
    stolen = await client.post(f"{SESSIONS}/{theirs}/messages", json={"content": "hi", "document_id": document["id"]})
    assert stolen.status_code == 400

    # After the customer deletes it, the conversation no longer has it.
    await _as(client, CUSTOMER["email"])
    await client.delete(f"{DOCUMENTS}/{document['id']}")
    assistant.chat.script = [_wants("read_medical_document", reference=reference), AIMessage(content="It is gone.")]
    await ask("what did it say again?")
    assert "No medical document has been attached in this conversation." in _sent_to_model(assistant.chat, -2)[0]
    assert _tool_said(assistant.chat).startswith("No medical document has that reference.")


# --- Translation ---


class FakeTranslator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def translate(self, text: str, source: str, target: str) -> str:
        self.calls.append((text, source, target))
        return f"<{target}> {text}"


async def test_an_answer_is_translated_into_any_language_but_its_own(
    client: AsyncClient, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    translator = FakeTranslator()
    monkeypatch.setattr(translation, "get_translator", lambda: translator)
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)
    assistant.chat.script = [AIMessage(content="Walk for 30 minutes a day.\n\n- Drink water.")]
    done = (await _ask(client, session_id, "How do I start?"))[-1][1]["message"]
    assert done["language"] == "en-IN"
    translate = f"/api/v1/chat/messages/{done['id']}/translate"

    hindi = await client.post(translate, json={"language": "hi-IN"})
    assert hindi.json() == {"language": "hi-IN", "text": "<hi-IN> Walk for 30 minutes a day.\n\n- Drink water."}
    assert translator.calls == [("Walk for 30 minutes a day.\n\n- Drink water.", "en-IN", "hi-IN")]
    # The same language again is answered from what was kept; another language is a new call.
    assert (await client.post(translate, json={"language": "hi-IN"})).json() == hindi.json()
    await client.post(translate, json={"language": "ta-IN"})
    assert [call[2] for call in translator.calls] == ["hi-IN", "ta-IN"]

    # Not into the language it is already in, not into one that is not supported.
    same = await client.post(translate, json={"language": "en-IN"})
    assert (same.status_code, same.json()["detail"]) == (400, "This answer is already in English.")
    assert (await client.post(translate, json={"language": "fr-FR"})).status_code == 422

    # An answer written in Hindi can be put into English, and is not offered in Hindi.
    assistant.chat.script = [AIMessage(content="Roz 30 minute chaliye.")]
    answer = (await _ask(client, session_id, "#hindi and then?"))[-1][1]["message"]
    assert answer["language"] == "hi-IN"
    in_hindi = f"/api/v1/chat/messages/{answer['id']}/translate"
    assert (await client.post(in_hindi, json={"language": "hi-IN"})).status_code == 400
    assert (await client.post(in_hindi, json={"language": "en-IN"})).json()["text"] == "<en-IN> Roz 30 minute chaliye."
    assert translator.calls[-1][1:] == ("hi-IN", "en-IN")

    # Only an answer, and only one's own.
    messages = (await client.get(f"{SESSIONS}/{session_id}/messages")).json()
    question_id = next(m["id"] for m in messages if m["role"] == "user")
    assert (await client.post(f"/api/v1/chat/messages/{question_id}/translate", json={"language": "hi-IN"})).status_code == 404
    monkeypatch.setattr(translation, "get_translator", lambda: None)
    assert (await client.post(translate, json={"language": "bn-IN"})).status_code == 503
    await register(client, OTHER_COACH)
    await _as(client, OTHER_COACH["email"])
    assert (await client.post(translate, json={"language": "hi-IN"})).status_code == 404


async def test_a_long_answer_is_translated_in_pieces_and_put_back_together(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(params.translation, "max_chars_per_call", 40)
    text = "First line of the answer.\n\n- A step to take.\n- Another step.\nA sentence that is long. And one more after it, to pass a limit."
    parts = translation.pieces(text, 40)
    assert all(len(part) <= 40 for part in parts) and parts[0] == "First line of the answer.\n"
    assert "\n".join(parts).replace("\n", " ").split() == text.replace("\n", " ").split()  # nothing lost

    translator = FakeTranslator()
    translated = await translation.translate_text(translator, text, "en-IN", "hi-IN")
    assert translated.startswith("<hi-IN> First line of the answer.\n\n<hi-IN> - A step to take.")
    assert len(translator.calls) == len(parts)

    # Sarvam Translate over HTTP: the model and the two languages are sent, errors are worded for the user.
    seen: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content) | {"key": request.headers["api-subscription-key"]})
        if len(seen) > 1:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"translated_text": "नमस्ते", "source_language_code": "en-IN"})

    sarvam = translation.SarvamTranslator(
        "secret", model="sarvam-translate:v1", speaks_as="man", timeout_seconds=5,
        transport=httpx.MockTransport(answer),
    )
    assert await sarvam.translate("Hello", "en-IN", "hi-IN") == "नमस्ते"
    assert seen[0] == {
        "input": "Hello", "source_language_code": "en-IN", "target_language_code": "hi-IN",
        "model": "sarvam-translate:v1", "speaker_gender": "Male", "key": "secret",
    }
    with pytest.raises(translation.TranslationError, match="busy"):
        await sarvam.translate("Hello", "en-IN", "hi-IN")


# --- The parts on their own ---


def test_identifying_details_are_taken_out_and_results_are_left() -> None:
    text = (
        "Name: Rahul Verma\nPatient: Mrs. Asha Rao Age: 51\nDOB: 15/03/1994  Date of birth - 5 Mar 1994\n"
        "UHID No: AB/2026/00451 Mobile: +91 98765 43210 Aadhaar 1234 5678 9012\n"
        "Email rahul.v@example.com Ref. by Dr. K. Singh\n"
        "Test name: Lipid profile\nThe doctor will review after 6 weeks. Signed: Will\n"
        "Collected: 20-12-2026 BP 148 / 94 Platelets 250000 WBC 7200 4000 - 11000 TSH 8.9\n"
        "Helpline 1800-123-4567\n118 mg/dL fasting"
    )
    cleaned = redact(text, ("Will", "Rahul Verma"))
    for removed in ("Rahul", "Asha", "15/03/1994", "5 Mar 1994", "00451", "98765", "1234 5678", "example.com", "Singh", "Signed: Will", "1800-123"):
        assert removed not in cleaned
    for kept in ("Age: 51", "Test name: Lipid profile", "doctor will review after 6 weeks", "20-12-2026", "148 / 94",
                 "Platelets 250000", "WBC 7200 4000 - 11000", "TSH 8.9", "\n118 mg/dL fasting"):
        assert kept in cleaned
    assert plain_tables("<table><tr><td>TSH</td><td>8.9</td></tr><tr><th>T4</th><th>4.6</th></tr></table>") == "TSH | 8.9\nT4 | 4.6\n"


async def test_document_ai_is_used_as_a_job_and_its_failures_are_worded_for_the_person() -> None:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as files:
        files.writestr("report.pdf/report.md", "## THYROID\n<table><tr><td>TSH</td><td>8.9</td></tr></table>")
        files.writestr("manifest.json", "{}")
    job = {"status": "pending", "usage": {"pages_succeeded": 0}}
    seen: list[str] = []

    def sarvam(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        if request.url.host == "files.example":
            assert "api-subscription-key" not in request.headers  # the key stays with Sarvam's API
            return httpx.Response(200, content=archive.getvalue())
        assert request.headers["api-subscription-key"] == "secret"
        if request.url.path.endswith("/parse"):
            assert b'name="language"' in request.content and b"en-IN" in request.content and PDF in request.content
            return httpx.Response(201, json={"job_id": "job-1", "status": "pending"})
        if request.url.path.endswith("/status"):
            now = dict(job)
            job.update(status=job["next"], usage={"pages_succeeded": job["pages"]})
            return httpx.Response(200, json=now)
        return httpx.Response(200, json={"method": "GET", "url": "https://files.example/out.zip?signature=abc"})

    def reader(timeout: float = 5) -> SarvamDocumentReader:
        return SarvamDocumentReader(
            "secret", language="en-IN", timeout_seconds=timeout, poll_seconds=0.01,
            transport=httpx.MockTransport(sarvam),
        )

    job.update(next="completed", pages=3)
    read = await reader().read("report.pdf", PDF, "pdf")
    assert (read.text, read.pages) == ("## THYROID\nTSH | 8.9", 3)
    assert seen == [
        "POST /doc-ai/v1/job/parse", "GET /doc-ai/v1/job/job-1/status", "GET /doc-ai/v1/job/job-1/status",
        "GET /doc-ai/v1/job/job-1/download-url", "GET /out.zip",
    ]

    job.update(status="pending", next="failed", pages=0)
    with pytest.raises(DocumentError, match="could not be read") as failed:
        await reader().read("report.pdf", PDF, "pdf")
    assert failed.value.status_code == 422
    job.update(status="pending", next="pending", pages=0)
    with pytest.raises(DocumentError, match="taking too long"):
        await reader(timeout=0.03).read("report.pdf", PDF, "pdf")
