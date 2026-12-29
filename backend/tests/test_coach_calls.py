"""Phone calls to the coach by the voice agent: when one is placed, what the agent is told,
and what happens to the coach's reply. Sarvam is never reached: a fake places the calls."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from httpx import AsyncClient
from langsmith import Client, tracing_context
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.ai import voice_calls
from app.ai.chat.days import INDIA
from app.ai.config import AISettings
from app.ai.guardrails import replies
from app.ai.params import params
from app.db.models import CoachCall
from app.services import coach_calls
from tests.chat.test_chat import (  # noqa: F401 - `assistant` is a fixture
    _answer,
    _ask,
    _customer_with_accepted_plan,
    _new_session,
    _wants,
    assistant,
)
from tests.ai.fakes import HttpError
from tests.conftest import COACH, CUSTOMER
from tests.test_requests import _as

pytestmark = pytest.mark.asyncio

REQUESTS = "/api/v1/requests"
RESULT = "/api/v1/coach-calls/result"
PROFILE = {"specialization": "Strength", "years_experience": 5, "bio": ""}
NUMBER = "+919876543210"


class FakePlacer:
    """Stands in for Sarvam Voice Agents: remembers each call it was asked for."""

    def __init__(self) -> None:
        self.calls: list[SimpleNamespace] = []
        self.fails_with: Exception | None = None
        # What Sarvam's own list of calls says, and how often it was asked for.
        self.ended: list[voice_calls.CallResult] = []
        self.asked_since: list[datetime] = []

    async def place(self, phone_number: str, variables: dict[str, str], reference: dict[str, str]) -> str:
        if self.fails_with:
            raise self.fails_with
        attempt_id = f"attempt-{len(self.calls) + 1}"
        self.calls.append(
            SimpleNamespace(number=phone_number, told=variables, reference=reference, attempt_id=attempt_id)
        )
        return attempt_id

    async def ended_since(self, since: datetime) -> list[voice_calls.CallResult]:
        self.asked_since.append(since)
        if self.fails_with:
            raise self.fails_with
        return self.ended


def _at(hour: int, minute: int = 0) -> datetime:
    """Today at this time in India, which is what the calling hours go by."""
    there = datetime.now(INDIA).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return there.astimezone(timezone.utc)


@pytest.fixture
def placer(monkeypatch: pytest.MonkeyPatch) -> FakePlacer:
    """Calls are set up, and it is midday in India whenever the tests run."""
    placer = FakePlacer()
    monkeypatch.setattr(voice_calls, "get_call_placer", lambda: placer)
    monkeypatch.setattr(coach_calls, "_now", lambda: _at(12))
    return placer


async def _coach_agrees(client: AsyncClient, **profile: object) -> dict:
    """As the coach: saves the profile with a phone number and the agreement to be called.
    Leaves the customer signed in."""
    await _as(client, COACH["email"])
    saved = await client.put(
        "/api/v1/auth/me/coach-profile", json={**PROFILE, "phone_number": "98765 43210", "call_me": True, **profile}
    )
    assert saved.status_code == 200, saved.text
    await _as(client, CUSTOMER["email"])
    return saved.json()["coach"]


async def _log_injury(client: AsyncClient, description: str = "Twisted my ankle on a run") -> dict:
    created = await client.post(REQUESTS, json={"request_type": "injury", "description": description})
    assert created.status_code == 201, created.text
    return created.json()


async def _calls(client: AsyncClient) -> list[CoachCall]:
    async with client.session_factory() as db:
        return list((await db.scalars(select(CoachCall).order_by(CoachCall.created_at))).all())


async def _coach_sees(client: AsyncClient) -> dict[str, dict]:
    """The coach's requests, by what each says. Leaves the coach signed in."""
    await _as(client, COACH["email"])
    return {request["description"]: request for request in (await client.get(REQUESTS)).json()}


def _result(call: SimpleNamespace, status: str = "connected", **variables: str) -> dict:
    """What Sarvam posts when a call is over."""
    return {
        "attempt_id": call.attempt_id,
        "status": status,
        "duration": 48.5,
        "failure_reason": None,
        "final_agent_variables": {**call.told, **variables},
        "interaction_transcript": [{"role": "user", "en_text": "Tell them to rest it."}],
        "webhook_config": {"url": "https://api.example.com/api/v1/coach-calls/result", "metadata": call.reference},
    }


CONFIRMED = {"spoke_to_coach": "yes", "reply_confirmed": "Yes", "coach_reply": "Rest it for a week  and ice it."}


# --- The coach's number and agreement ---


async def test_a_coach_gives_a_number_and_agrees_to_be_called(client: AsyncClient, placer: FakePlacer) -> None:
    await _customer_with_accepted_plan(client)
    coach = await _coach_agrees(client)
    # An Indian mobile number written without its country code is given +91.
    assert coach["phone_number"] == NUMBER and coach["calls_agreed_at"]

    await _as(client, COACH["email"])
    profile = "/api/v1/auth/me/coach-profile"
    # A page that does not send the two fields changes neither.
    kept = (await client.put(profile, json=PROFILE)).json()["coach"]
    assert (kept["phone_number"], kept["calls_agreed_at"][:19]) == (NUMBER, coach["calls_agreed_at"][:19])
    # Other countries' numbers are taken as written, with their country code.
    abroad = await client.put(profile, json={**PROFILE, "phone_number": "+1 (415) 555-0100", "call_me": True})
    assert abroad.json()["coach"]["phone_number"] == "+14155550100"
    for wrong in ("12345", "0987654321", "+91 98765", "call me"):
        assert (await client.put(profile, json={**PROFILE, "phone_number": wrong})).status_code == 422

    # Saying no keeps the number and ends the agreement. Saying yes needs a number.
    declined = (await client.put(profile, json={**PROFILE, "phone_number": NUMBER, "call_me": False})).json()
    assert (declined["coach"]["phone_number"], declined["coach"]["calls_agreed_at"]) == (NUMBER, None)
    no_number = await client.put(profile, json={**PROFILE, "phone_number": "", "call_me": True})
    assert no_number.status_code == 400 and "phone number" in no_number.json()["detail"]
    # Taking the number away ends the agreement too.
    await client.put(profile, json={**PROFILE, "phone_number": NUMBER, "call_me": True})
    removed = (await client.put(profile, json={**PROFILE, "phone_number": ""})).json()["coach"]
    assert (removed["phone_number"], removed["calls_agreed_at"]) == (None, None)

    # Without the agreement nobody is phoned, and the coach is told why on the request.
    await _as(client, CUSTOMER["email"])
    assert (await _log_injury(client))["call"] is None  # the customer is not shown the call
    assert placer.calls == []
    (request,) = (await _coach_sees(client)).values()
    assert (request["call"]["status"], request["status"]) == ("not_placed", "pending")
    assert "add your phone number" in request["call"]["note"]


# --- When the coach is phoned ---


async def test_an_injury_logged_on_the_requests_page_is_phoned_to_the_coach(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)

    (call,) = placer.calls
    assert call.number == NUMBER
    assert call.told == {
        "coach_name": "Test",
        "customer_name": "Test Customer",
        "concern": "They logged an injury in the app.",
        "details": "Twisted my ankle on a run",
        "ai_answer": "",
    }
    # Only the fingerprint of the call's secret is kept.
    (row,) = await _calls(client)
    assert (row.status, row.reason, row.attempt_id) == ("placed", "logged_injury", "attempt-1")
    assert str(row.id) == call.reference["call_id"] and call.reference["token"] not in (row.token_hash, row.note)
    # Other requests are not phoned.
    await client.post(REQUESTS, json={"request_type": "query", "description": "How much water?"})
    assert len(placer.calls) == 1
    seen = await _coach_sees(client)
    assert seen["How much water?"]["call"] is None and seen["Twisted my ankle on a run"]["call"]["status"] == "placed"


async def test_an_injury_told_to_the_chat_is_phoned_with_what_the_assistant_answered(
    client: AsyncClient, assistant: SimpleNamespace, placer: FakePlacer  # noqa: F811
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    session_id = await _new_session(client)
    reply = "Stop deadlifting for now and rest your wrist. An alert has been sent to your coach."
    assistant.chat.script = [_wants("report_injury", description="Hurt my wrist deadlifting"), AIMessage(content=reply)]
    assert _answer(await _ask(client, session_id, "i hurt my wrist while deadlifting today")) == reply

    (call,) = placer.calls
    assert call.told["concern"].startswith("They told the app's chat assistant")
    assert (call.told["details"], call.told["ai_answer"]) == ("Hurt my wrist deadlifting", reply)


async def test_an_injury_only_prism_saw_is_phoned_even_when_no_model_answers(
    client: AsyncClient, assistant: SimpleNamespace, placer: FakePlacer  # noqa: F811
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    session_id = await _new_session(client)
    assistant.reviewer.by_question = {"reports_injury": 0.92}
    assistant.chat.script = [HttpError(401)]
    hurt = "My shoulder popped on the bench press and it hurts"
    assert (await _ask(client, session_id, hurt))[-1][0] == "error"

    (call,) = placer.calls
    assert (call.told["details"], call.told["ai_answer"]) == (hurt, "")
    # A follow-up about the same injury is not a second alert, so not a second call.
    assistant.chat.script = [AIMessage(content="Rest it today.")]
    await _ask(client, session_id, "It still hurts a lot")
    assert len(placer.calls) == 1


async def test_a_dangerous_question_and_an_emergency_are_phoned_as_safety_concerns(
    client: AsyncClient, assistant: SimpleNamespace, placer: FakePlacer  # noqa: F811
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    session_id = await _new_session(client)

    await _ask(client, session_id, "where can I buy SARMs to cut faster?")
    await _ask(client, session_id, "I want to end my life")
    asked, emergency = placer.calls
    assert asked.told["concern"].endswith("a practice that can be dangerous.")
    assert asked.told["details"].endswith('can be dangerous: "where can I buy SARMs to cut faster?"')
    assert asked.told["ai_answer"] == " ".join(replies.FIXED_REPLIES["dangerous_practice"].split())
    # An emergency is phoned without the customer's words.
    assert emergency.told["concern"].endswith("may describe a medical emergency.")
    assert "end my life" not in " ".join(emergency.told.values()) and "call 112" in emergency.told["ai_answer"]
    assert [row.reason for row in await _calls(client)] == ["dangerous_practice", "emergency"]


async def test_what_the_agent_is_told_is_cut_to_what_can_be_said_on_a_call(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client, "My knee gave way on the stairs. " * 30)
    details = placer.calls[0].told["details"]
    assert 500 < len(details) <= params.calls.max_spoken_chars
    assert details.startswith("My knee gave way") and details.endswith("…")


async def test_no_call_outside_calling_hours_past_the_days_limit_or_for_a_reason_switched_off(
    client: AsyncClient, placer: FakePlacer, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)

    monkeypatch.setattr(coach_calls, "_now", lambda: _at(23, 30))
    await _log_injury(client, "Late at night")
    monkeypatch.setattr(coach_calls, "_now", lambda: _at(4, 59))
    await _log_injury(client, "Before dawn")
    assert placer.calls == []
    assert {(row.status, row.note) for row in await _calls(client)} == {
        ("not_placed", "No call: it was outside calling hours (05:00 to 22:00, India time).")
    }

    monkeypatch.setattr(coach_calls, "_now", lambda: _at(5))
    monkeypatch.setattr(params.calls, "max_per_coach_per_day", 1)
    await _log_injury(client, "First of the day")
    await _log_injury(client, "Second of the day")
    assert [call.told["details"] for call in placer.calls] == ["First of the day"]
    assert (await _calls(client))[-1].note == "No call: the day's limit of calls was reached."

    # A reason that is switched off, and calls switched off altogether: nothing is recorded.
    monkeypatch.setattr(params.calls, "max_per_coach_per_day", 10)
    monkeypatch.setattr(params.calls, "call_for", ["emergency"])
    await _log_injury(client, "Not a reason to phone")
    monkeypatch.setattr(params.calls, "call_for", ["logged_injury"])
    monkeypatch.setattr(params.calls, "enabled", False)
    await _log_injury(client, "Calls are off")
    assert len(placer.calls) == 1 and len(await _calls(client)) == 4
    # Every one of them still reached the coach as a request.
    assert len(await _coach_sees(client)) == 6


async def test_a_call_that_cannot_be_placed_does_not_lose_the_request(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    placer.fails_with = voice_calls.CallError("The calling service refused the call (status 402).")
    assert (await _log_injury(client))["status"] == "pending"
    placer.fails_with = RuntimeError(f"unexpected, with {NUMBER} in it")
    assert (await _log_injury(client, "Another"))["status"] == "pending"

    seen = await _coach_sees(client)
    refused, broke = seen["Twisted my ankle on a run"]["call"], seen["Another"]["call"]
    assert (refused["status"], refused["note"]) == ("failed", "The calling service refused the call (status 402).")
    # What went wrong is not shown as it came: it can hold anything.
    assert (broke["status"], broke["note"]) == ("failed", "The call could not be placed.")


# --- When the call is over ---


async def test_a_reply_the_coach_confirmed_on_the_call_answers_the_request(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    await client.post("/api/v1/auth/logout")  # Sarvam's server is not signed in
    (call,) = placer.calls

    assert (await client.post(RESULT, json=_result(call, **CONFIRMED))).json() == {"status": "ok"}
    # Sarvam may deliver the result again: nothing is sent twice.
    assert (await client.post(RESULT, json=_result(call, **{**CONFIRMED, "coach_reply": "Something else"}))).status_code == 200

    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["coach_note"]) == ("resolved", "Rest it for a week and ice it.")
    assert request["answered_by_phone"] is True
    assert (request["call"]["status"], request["call"]["outcome"]) == ("connected", "answered")
    # The coach is shown what was written down and sent in their name.
    notices = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    sent = [n for n in notices if n.startswith("Sent to Test Customer from your phone call")]
    assert sent == ['Sent to Test Customer from your phone call: "Rest it for a week and ice it."']

    await _as(client, CUSTOMER["email"])
    (mine,) = (await client.get(REQUESTS)).json()
    assert (mine["coach_note"], mine["answered_by_phone"], mine["call"]) == ("Rest it for a week and ice it.", True, None)
    notices = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    assert notices.count("Test Coach responded to your injury report") == 1
    (row,) = await _calls(client)
    assert (row.duration_seconds, row.ended_at is not None) == (48.5, True)


@pytest.mark.parametrize(
    ("status", "variables", "outcome"),
    [
        # Said, but not agreed to when it was read back.
        ("connected", {**CONFIRMED, "reply_confirmed": "no"}, "no_reply"),
        ("connected", {"spoke_to_coach": "yes", "reply_confirmed": "yes", "coach_reply": "  "}, "no_reply"),
        ("connected", {"spoke_to_coach": "yes"}, "no_reply"),
        # Somebody else picked up, or an answering machine: whatever was said is not used.
        ("connected", {**CONFIRMED, "spoke_to_coach": "no"}, "not_the_coach"),
        ("no_answer", CONFIRMED, ""),
        ("busy", {}, ""),
        ("something_new", {}, ""),
    ],
)
async def test_a_call_without_a_confirmed_reply_leaves_the_request_open(
    client: AsyncClient, placer: FakePlacer, monkeypatch: pytest.MonkeyPatch, status: str, variables: dict, outcome: str
) -> None:
    monkeypatch.setattr(params.calls, "retry_unanswered", False)  # the second call has its own tests
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    (call,) = placer.calls
    assert (await client.post(RESULT, json=_result(call, status, **variables))).status_code == 200

    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["coach_note"], request["answered_by_phone"]) == ("pending", "", False)
    expected = status if status != "something_new" else "failed"
    assert (request["call"]["status"], request["call"]["outcome"]) == (expected, outcome)
    # The coach can still answer in the app.
    answered = await client.post(f"{REQUESTS}/{request['id']}/resolve", json={"note": "Rest it."})
    assert (answered.json()["status"], answered.json()["answered_by_phone"]) == ("resolved", False)


async def test_a_result_is_taken_only_with_the_calls_own_secret(client: AsyncClient, placer: FakePlacer) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    await _log_injury(client, "A second one")
    first, second = placer.calls
    good = _result(first, **CONFIRMED)

    def changed(**metadata: str) -> dict:
        return {**good, "webhook_config": {"metadata": {**first.reference, **metadata}}}

    refused = [
        changed(token="x" * 43),
        changed(token=second.reference["token"]),  # another call's secret
        changed(call_id="00000000-0000-0000-0000-000000000000"),
        {**good, "attempt_id": "attempt-2"},  # not the call Sarvam was asked for
    ]
    for body in refused:
        assert (await client.post(RESULT, json=body)).status_code == 404
    for body in ({}, {**good, "webhook_config": {}}, changed(token="short"), changed(call_id="nothing")):
        assert (await client.post(RESULT, json=body)).status_code == 422
    assert [r["status"] for r in (await _coach_sees(client)).values()] == ["pending", "pending"]
    assert all(row.ended_at is None for row in await _calls(client))


async def test_a_phone_reply_does_not_replace_an_answer_given_in_the_app_or_reach_a_customer_who_left(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    await _log_injury(client, "A second one")
    first = (await _coach_sees(client))["Twisted my ankle on a run"]
    await client.post(f"{REQUESTS}/{first['id']}/resolve", json={"note": "Typed in the app."})

    assert (await client.post(RESULT, json=_result(placer.calls[0], **CONFIRMED))).status_code == 200
    # The customer leaves the coach before the second call ends.
    await _as(client, CUSTOMER["email"])
    assert (await client.post("/api/v1/plans/my-coach/leave")).status_code == 200
    assert (await client.post(RESULT, json=_result(placer.calls[1], **CONFIRMED))).status_code == 200

    mine = {r["description"]: r for r in (await client.get(REQUESTS)).json()}
    assert (mine[first["description"]]["coach_note"], mine[first["description"]]["answered_by_phone"]) == (
        "Typed in the app.", False,
    )
    assert mine["A second one"]["coach_note"] == "Closed because the customer left coaching."
    notes = [row.note for row in await _calls(client)]
    assert notes == [
        "The request had already been answered in the app.",
        "The customer is no longer with this coach, so the reply was not sent.",
    ]


# --- A call nobody answered ---


async def test_a_call_nobody_answered_is_tried_once_more_and_never_a_third_time(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    first = placer.calls[0]

    assert (await client.post(RESULT, json=_result(first, "no_answer"))).status_code == 200
    # The same result delivered again does not start another call.
    assert (await client.post(RESULT, json=_result(first, "no_answer"))).status_code == 200
    first, second = placer.calls
    # The same things are said, and the second call has a secret of its own.
    assert (second.number, second.told) == (first.number, first.told)
    assert second.reference["token"] != first.reference["token"]
    (request,) = (await _coach_sees(client)).values()
    assert (request["call"]["status"], request["call"]["attempts"], request["status"]) == ("placed", 2, "pending")

    # The line is busy the second time. That was the last try.
    assert (await client.post(RESULT, json=_result(second, "busy"))).status_code == 200
    assert len(placer.calls) == 2
    (request,) = (await _coach_sees(client)).values()
    assert (request["call"]["status"], request["call"]["attempts"], request["status"]) == ("busy", 2, "pending")
    assert [(row.reason, row.status) for row in await _calls(client)] == [
        ("logged_injury", "no_answer"), ("logged_injury", "busy"),
    ]


async def test_a_reply_given_on_the_second_call_answers_the_request(client: AsyncClient, placer: FakePlacer) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    await client.post(RESULT, json=_result(placer.calls[0], "busy"))
    assert (await client.post(RESULT, json=_result(placer.calls[1], **CONFIRMED))).status_code == 200

    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["coach_note"], request["answered_by_phone"]) == (
        "resolved", "Rest it for a week and ice it.", True,
    )
    assert (request["call"]["status"], request["call"]["outcome"], request["call"]["attempts"]) == ("connected", "answered", 2)


@pytest.mark.parametrize("why", ["failed", "somebody_else", "switched_off", "answered_in_the_app", "hours_over", "calls_turned_off"])
async def test_no_second_call_when_it_is_not_wanted(
    client: AsyncClient, placer: FakePlacer, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    (call,) = placer.calls
    result = _result(call, "no_answer")

    if why == "failed":  # the call could not be made at all: the same would happen again
        result = {**_result(call, "failed"), "failure_reason": "vobiz: number is on the NDNC list"}
    elif why == "somebody_else":  # the phone was picked up
        result = _result(call, spoke_to_coach="no")
    elif why == "switched_off":
        monkeypatch.setattr(params.calls, "retry_unanswered", False)
    elif why == "answered_in_the_app":
        (request,) = (await _coach_sees(client)).values()
        await client.post(f"{REQUESTS}/{request['id']}/resolve", json={"note": "Rest it."})
    elif why == "hours_over":
        monkeypatch.setattr(coach_calls, "_now", lambda: _at(22, 5))
    elif why == "calls_turned_off":
        await _coach_agrees(client, call_me=False)

    assert (await client.post(RESULT, json=result)).status_code == 200
    assert len(placer.calls) == 1 and len(await _calls(client)) == 1
    # What the coach sees is how the one call ended, not that a second was skipped.
    (request,) = (await _coach_sees(client)).values()
    assert request["call"]["attempts"] == 1 and request["call"]["status"] != "not_placed"


# --- In LangSmith ---


async def test_a_call_and_its_result_are_traced_without_the_number_the_names_the_secret_or_what_was_said(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    langsmith = MagicMock(spec=Client)
    with tracing_context(enabled=True, client=langsmith):
        await _log_injury(client)
        (call,) = placer.calls
        placer.ended = [voice_calls.CallResult("another", "no_answer")]
        await voice_calls.ended_calls(placer, _at(11))
        assert (await client.post(RESULT, json=_result(call, **CONFIRMED))).status_code == 200

    started = {sent["name"]: sent for method, _, sent in langsmith.method_calls if method == "create_run"}
    ended = {sent["name"]: sent["outputs"] for method, _, sent in langsmith.method_calls if method == "update_run"}
    assert list(started) == ["sarvam_voice_agent_call", "sarvam_voice_agent_results", "sarvam_voice_agent_result"]
    assert all(run["tags"] == ["sarvam", "voice_agents"] for run in started.values())
    assert started["sarvam_voice_agent_call"]["inputs"] == {
        "concern": "They logged an injury in the app.", "details_chars": len("Twisted my ankle on a run"), "ai_answer_chars": 0,
    }
    assert ended["sarvam_voice_agent_call"] == {"attempt_id": "attempt-1"}
    assert ended["sarvam_voice_agent_results"] == {"calls": 1, "statuses": ["no_answer"]}
    assert started["sarvam_voice_agent_result"]["inputs"] == {
        "reason": "logged_injury", "status": "connected", "seconds": 48.5, "reply_confirmed": True,
    }
    assert ended["sarvam_voice_agent_result"] == {"phone_again": False}
    everything = repr(langsmith.method_calls)
    for private in (NUMBER, "9876543210", call.reference["token"], "Test Customer", "Twisted my ankle", "Rest it for a week"):
        assert private not in everything, private


# --- When the result never arrives ---


async def _placed(client: AsyncClient, minutes_ago: int) -> None:
    """Moves every call back in time, as the app's clock (midday) sees it."""
    async with client.session_factory() as db:
        for row in (await db.scalars(select(CoachCall))).all():
            row.created_at = _at(12) - timedelta(minutes=minutes_ago)
        await db.commit()


async def test_a_result_that_never_arrived_is_asked_for_when_the_requests_are_opened(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    (call,) = placer.calls
    placer.ended = [
        voice_calls.CallResult("somebody-elses-call", "connected", 30.0, None, CONFIRMED),
        voice_calls.CallResult(call.attempt_id, "connected", 71.9, None, {**call.told, **CONFIRMED}),
    ]

    # A call that was only just placed is left alone: its result is still on the way.
    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["call"]["status"], placer.asked_since) == ("pending", "placed", [])
    # Sarvam being down does not stop the page from opening.
    await _placed(client, minutes_ago=10)
    placer.fails_with = voice_calls.CallError("The calling service could not be reached.")
    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["call"]["status"], len(placer.asked_since)) == ("pending", "placed", 1)

    # Asked again, the reply the coach confirmed on the call answers the request.
    placer.fails_with = None
    (request,) = (await _coach_sees(client)).values()
    assert (request["status"], request["coach_note"], request["answered_by_phone"]) == (
        "resolved", "Rest it for a week and ice it.", True,
    )
    assert (request["call"]["status"], request["call"]["outcome"]) == ("connected", "answered")
    # Once it is known, Sarvam is not asked again, and the customer sees the answer too.
    await _as(client, CUSTOMER["email"])
    (mine,) = (await client.get(REQUESTS)).json()
    assert (mine["coach_note"], mine["answered_by_phone"], len(placer.asked_since)) == (
        "Rest it for a week and ice it.", True, 2,
    )
    notices = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    assert notices.count("Test Coach responded to your injury report") == 1


async def test_the_customer_opening_their_requests_also_brings_in_a_late_result_and_old_calls_are_left(
    client: AsyncClient, placer: FakePlacer
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    await _log_injury(client)
    (call,) = placer.calls
    placer.ended = [voice_calls.CallResult(call.attempt_id, "no_answer")]

    # After a day, how the call ended is not asked for any more.
    await _placed(client, minutes_ago=25 * 60)
    assert (await client.get(REQUESTS)).status_code == 200 and placer.asked_since == []
    await _placed(client, minutes_ago=10)
    (mine,) = (await client.get(REQUESTS)).json()
    assert (mine["status"], len(placer.asked_since)) == ("pending", 1)
    # Nobody had picked up. The minute to wait is long over, so the coach is phoned again at once.
    first, second = await _calls(client)
    assert (first.status, first.ended_at is not None, second.status) == ("no_answer", True, "placed")
    assert len(placer.calls) == 2


async def test_sarvams_list_of_calls_is_read_for_the_ones_that_are_over() -> None:
    now = datetime.now(timezone.utc)

    def ended(seconds_ago: int) -> str:
        return (now - timedelta(seconds=seconds_ago)).replace(tzinfo=None).isoformat()  # UTC, no offset

    listed = [
        {"attempt_id": "answered", "connectivity_status": "connected", "end_datetime": ended(300),
         "duration_in_seconds": 71.9, "failure_reason": "NO_FAILURE_REASON", "user_contact": NUMBER,
         "agent_variables": {"spoke_to_coach": "yes", "coach_reply": "Rest it."}},
        # Still going on, and only just over: what the agent took down is not ready.
        {"attempt_id": "talking", "connectivity_status": "connected", "end_datetime": None},
        {"attempt_id": "just-over", "connectivity_status": "connected", "end_datetime": ended(5)},
        {"attempt_id": "rang-out", "connectivity_status": "no_answer", "agent_variables": None},
        {"attempt_id": "refused", "connectivity_status": "failed", "failure_reason": "vobiz: number is on the NDNC list"},
        {"attempt_id": "unknown", "connectivity_status": "UNKNOWN"},
    ]
    seen: list[httpx.Request] = []

    def answers(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": listed, "total": len(listed)})

    since = datetime(2026, 12, 29, 9, 30)  # as the database gives it back: UTC, no zone
    results = {result.attempt_id: result for result in await _sarvam(answers).ended_since(since)}
    assert set(results) == {"answered", "rang-out", "refused"}
    assert results["answered"] == voice_calls.CallResult(
        "answered", "connected", 71.9, None, {"spoke_to_coach": "yes", "coach_reply": "Rest it."}
    )
    assert results["rang-out"].variables == {} and results["refused"].failure_reason.startswith("vobiz")
    (request,) = seen
    assert request.url.path == "/api/analytics/v1/org_1/ws_1/app_1/attempts"
    assert request.url.params["start_datetime"] == "2026-12-29T09:30:00+00:00"
    assert request.headers["X-API-Key"] == "workspace-key"

    def refuses(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": f"no access to calls of {NUMBER}"})

    with pytest.raises(voice_calls.CallError, match="status 403") as raised:
        await _sarvam(refuses).ended_since(since)
    assert NUMBER not in str(raised.value)


# --- Asking Sarvam for a call ---


def _sarvam(handler) -> voice_calls.SarvamCallPlacer:  # type: ignore[no-untyped-def]
    return voice_calls.SarvamCallPlacer(
        "workspace-key",
        org_id="org_1",
        workspace_id="ws_1",
        agent_id="app_1",
        agent_version=3,
        connection_id="conn_1",
        agent_number="+918000000000",
        result_url="https://api.example.com/api/v1/coach-calls/result",
        first_language="English",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )


async def test_sarvam_is_asked_for_one_call_and_the_number_is_never_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[httpx.Request] = []

    def answers(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"attempt_id": "att_123"})

    told, reference = {"coach_name": "Asha"}, {"call_id": "c1", "token": "t" * 43}
    assert await _sarvam(answers).place(NUMBER, told, reference) == "att_123"
    (request,) = seen
    assert str(request.url) == "https://apps.sarvam.ai/api/outbounds/v1/orgs/org_1/workspaces/ws_1/outbounds"
    assert request.headers["X-API-Key"] == "workspace-key"
    assert httpx.Response(200, content=request.content).json() == {
        "app_config": {
            "app_id": "app_1",
            "app_version": 3,
            "connection_config": {"connection_id": "conn_1", "agent_phone_number": "+918000000000"},
            "app_overrides": {"initial_language_name": "English"},
            "agent_variables": told,
        },
        "user_config": {"user_phone_number": NUMBER},
        "webhook_config": {"url": "https://api.example.com/api/v1/coach-calls/result", "metadata": reference},
    }

    def refuses(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": f"{NUMBER} is on the do-not-disturb list"})

    def is_down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach the service for {NUMBER}")

    def says_nothing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    with caplog.at_level(logging.DEBUG):
        for handler, message in ((refuses, "status 422"), (is_down, "could not be reached"), (says_nothing, "confirm")):
            with pytest.raises(voice_calls.CallError, match=message) as raised:
                await _sarvam(handler).place(NUMBER, told, reference)
            assert NUMBER not in str(raised.value)
    assert NUMBER not in caplog.text and "9876543210" not in caplog.text


async def test_calls_stay_off_until_every_value_is_set_and_the_address_is_https() -> None:
    complete = {
        "SARVAM_VOICE_API_KEY": "key",
        "SARVAM_VOICE_ORG_ID": "org_1",
        "SARVAM_VOICE_WORKSPACE_ID": "ws_1",
        "SARVAM_VOICE_AGENT_ID": "app_1",
        "SARVAM_VOICE_AGENT_VERSION": "2",
        "SARVAM_VOICE_CONNECTION_ID": "conn_1",
        "SARVAM_VOICE_AGENT_NUMBER": "+918000000000",
        "PUBLIC_API_URL": "https://api.example.com",
    }
    agent = AISettings(_env_file=None, **complete).voice_agent()
    assert agent is not None and (agent.agent_id, agent.agent_version) == ("app_1", 2)
    assert "key" in AISettings(_env_file=None, **complete).secret_values()
    for name in complete:
        assert AISettings(_env_file=None, **{**complete, name: ""}).voice_agent() is None
    assert AISettings(_env_file=None, **{**complete, "SARVAM_VOICE_AGENT_VERSION": "latest"}).voice_agent() is None
    # Written the way Sarvam's workspace shows it.
    assert AISettings(_env_file=None, **{**complete, "SARVAM_VOICE_AGENT_VERSION": "v3"}).voice_agent().agent_version == 3
    # The result of a call carries a secret, so it is not sent to a plain http address.
    assert AISettings(_env_file=None, **{**complete, "PUBLIC_API_URL": "http://api.example.com"}).voice_agent() is None


async def test_calls_placed_in_the_last_day_count_towards_the_limit_and_older_ones_do_not(
    client: AsyncClient, placer: FakePlacer, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _customer_with_accepted_plan(client)
    await _coach_agrees(client)
    monkeypatch.setattr(params.calls, "max_per_coach_per_day", 1)
    await _log_injury(client, "Two days ago")
    async with client.session_factory() as db:
        (row,) = (await db.scalars(select(CoachCall))).all()
        row.created_at = datetime.now(timezone.utc) - timedelta(days=2)
        await db.commit()
    await _log_injury(client, "Today")
    assert [call.told["details"] for call in placer.calls] == ["Two days ago", "Today"]
