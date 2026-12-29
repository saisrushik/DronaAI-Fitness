"""The chat assistant through the API, with a scripted model and a scripted safety check."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import select

from app.ai import service
from app.ai import translate as translation
from app.ai.chat import request_tools, safety
from app.ai.chat import service as chat_service
from app.ai.chat.days import as_day_choice, today_line, users_today, weekday_asked_for
from app.ai.config import ai_settings
from app.ai.gateway.router import text_of
from app.api.routes import chat as chat_routes
from app.db.models import ChatMessage, ChatSession, GuardrailEvent, User, WorkoutDietPlan
from app.services import chat_store
from app.services.food_catalog import WEEKDAYS
from app.services.plan_generator import find_meal
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance
from tests.conftest import COACH, CUSTOMER, CUSTOMER_PROFILE, login, register, sent_plan
from tests.test_ai_plans_api import _coach_with_customer
from tests.test_requests import OTHER_COACH, _accepted_diet_plan, _as, _submit_meal

SESSIONS = "/api/v1/chat/sessions"


class FakeReviewer:
    """Stands in for Sarvam Prism: every question gets the same probability, except the ones
    a test sets in `by_question`, or in `by_text` for what Prism is shown that contains a text."""

    def __init__(self, probability: float = 0.05) -> None:
        self.probability = probability
        self.by_question: dict[str, float] = {}
        self.by_text: dict[str, dict[str, float]] = {}
        self.states: list[str] = []

    def review(self, state: str, questions: dict[str, str]) -> dict[str, float]:
        self.states.append(state)
        marks = dict(self.by_question)
        for text, marked in self.by_text.items():
            if text in state:
                marks.update(marked)
        return {name: marks.get(name, self.probability) for name in questions}


@pytest.fixture
def assistant(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A scripted model and safety check. Tests set `assistant.chat.script`."""
    chat, reviewer = FakeChat([AIMessage(content="Hello.")]), FakeReviewer()
    monkeypatch.setattr(chat_service, "get_chat_gateway", lambda: gateway_of(chat))
    monkeypatch.setattr(chat_service, "get_reviewer", lambda: reviewer)
    monkeypatch.setattr(service, "get_retriever", lambda: FakeRetriever(guidance()))
    # No translation service unless a test gives one: a message is then screened as written.
    monkeypatch.setattr(translation, "get_translator", lambda: None)
    return SimpleNamespace(chat=chat, reviewer=reviewer)


REQUESTS = "/api/v1/requests"


def _wants(tool: str, **args: str) -> AIMessage:
    """The model asking for a tool to be run."""
    call = {"name": tool, "args": args, "id": f"call-{tool}", "type": "tool_call"}
    return AIMessage(content="", tool_calls=[call])


def _events(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


async def _new_session(client: AsyncClient) -> str:
    response = await client.post(SESSIONS, json={})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _ask(
    client: AsyncClient,
    session_id: str,
    content: str,
    focus_id: str | None = None,
    language: str | None = None,
    today: str | None = None,
) -> list[tuple[str, dict]]:
    body = {"content": content, "focus_id": focus_id, "language": language, "today": today}
    response = await client.post(f"{SESSIONS}/{session_id}/messages", json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return _events(response.text)


async def _regenerate(client: AsyncClient, message_id: str, expected: int = 200) -> list[tuple[str, dict]] | str:
    """Has an answer written again. The events of the stream, or why it was refused."""
    response = await client.post(f"/api/v1/chat/messages/{message_id}/regenerate", json={})
    assert response.status_code == expected, response.text
    return _events(response.text) if expected == 200 else response.json()["detail"]


async def _notice(client: AsyncClient, kind: str) -> dict:
    """The signed-in user's notification of this kind. There must be exactly one."""
    items = (await client.get("/api/v1/notifications")).json()["items"]
    (found,) = [item for item in items if item["kind"] == kind]
    return found


def _answer(events: list[tuple[str, dict]]) -> str:
    return "".join(data["text"] for name, data in events if name == "delta")


def _sent_to_model(chat: FakeChat, call: int = -1) -> list[str]:
    return [text_of(message) for message in chat.calls[call]]


async def _customer_with_accepted_plan(client: AsyncClient) -> str:
    """Leaves CUSTOMER logged in with a coach and an accepted workout plan. Returns their ID."""
    customer_id = await _coach_with_customer(client)
    plan = await sent_plan(client, customer_id, "workout")
    await _as(client, CUSTOMER["email"])
    await client.post(f"/api/v1/plans/{plan['id']}/approve")
    return customer_id


# --- A conversation ---


async def test_the_assistant_looks_up_the_plan_then_streams_a_checked_answer(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)
    reply = "Monday is a full body session. Start with the first exercise and rest a minute between sets."
    assistant.chat.script = [_wants("get_my_workout_plan"), AIMessage(content=f"**{reply}**")]

    events = await _ask(client, session_id, "What do I train on Monday?")
    names = [name for name, _ in events]

    # The question first, what the assistant is doing next, then the answer in pieces.
    assert names[0] == "user" and names[-1] == "done" and names.count("delta") > 1
    assert [d["text"] for n, d in events if n == "status"] == ["Thinking", "Reading the workout plan", "Checking the answer"]
    assert _answer(events) == reply  # Markdown is taken out
    done = events[-1][1]
    assert done["message"]["content"] == reply and done["message"]["status"] == "complete"
    assert done["session"]["title"] == "What do I train on Monday?"

    # The plan reached the model through the tool, not through the system message.
    system, question = assistant.chat.calls[0]
    assert "talking with Test," in system.content and question.content == "What do I train on Monday?"
    assert "Monday (" not in system.content
    looked_up = assistant.chat.calls[1][-1]
    assert isinstance(looked_up, ToolMessage) and "Monday (" in looked_up.content
    # Prism was shown the question and the answer before anything was sent.
    assert "What do I train on Monday?" in assistant.reviewer.states[-1] and reply in assistant.reviewer.states[-1]


async def test_nothing_personal_but_the_first_name_is_sent_and_tools_cannot_name_a_person(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)
    assistant.chat.script = [_wants("get_my_profile"), _wants("get_my_coach"), AIMessage(content="Done.")]
    await _ask(client, session_id, "Tell me about my profile and my coach")

    everything = "\n".join(text for call in assistant.chat.calls for text in [text_of(m) for m in call])
    assert '"goal": "lose_fat"' in everything and "Test Coach" in everything  # the tools did run
    for private in (CUSTOMER["email"], COACH["email"], "1994", "Test Customer", '"weight_kg"', "share_code"):
        assert private not in everything
    assert assistant.chat.tools == [
        "get_my_profile", "get_my_workout_plan", "get_my_diet_plan", "get_my_progress",
        "get_my_health_metrics", "log_measurements", "get_my_medical_history", "read_medical_document",
        "get_my_coach", "report_injury", "list_my_requests", "send_request", "request_meal_change",
        "search_handbook",
    ]


async def test_earlier_messages_of_the_session_are_sent_with_a_new_question(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    first, second = await _new_session(client), await _new_session(client)

    assistant.chat.script = [AIMessage(content="Aim for 150 g of protein.")]
    await _ask(client, first, "How much protein should I eat?")
    await _ask(client, second, "A question in another chat")
    await _ask(client, first, "And on rest days?")

    # The third call is the follow-up in the first chat: it carries that chat's history only.
    assert _sent_to_model(assistant.chat)[1:] == [
        "How much protein should I eat?", "Aim for 150 g of protein.", "And on rest days?",
    ]
    stored = (await client.get(f"{SESSIONS}/{first}/messages")).json()
    assert [(m["role"], m["content"]) for m in stored] == [
        ("user", "How much protein should I eat?"), ("assistant", "Aim for 150 g of protein."),
        ("user", "And on rest days?"), ("assistant", "Aim for 150 g of protein."),
    ]
    # The chat used last is listed first, each under a title made from its first question.
    assert [s["title"] for s in (await client.get(SESSIONS)).json()] == [
        "How much protein should I eat?", "A question in another chat",
    ]


# --- Today, tomorrow and one day of a plan ---


async def test_a_question_about_one_day_is_answered_from_that_day_of_the_plan(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    customer_id = await _customer_with_accepted_plan(client)
    await _as(client, COACH["email"])
    diet = await sent_plan(client, customer_id, "diet")
    await _as(client, CUSTOMER["email"])
    await client.post(f"/api/v1/plans/{diet['id']}/approve")
    session_id = await _new_session(client)
    # The date where the user is, sent by the browser: it is already tomorrow east of Greenwich.
    today = datetime.now(timezone.utc).date() + timedelta(days=1)
    tomorrow = WEEKDAYS[(today.weekday() + 1) % 7]

    async def looked_up(tool: str, **args: str) -> str:
        assistant.chat.script = [_wants(tool, **args), AIMessage(content="Here it is.")]
        await _ask(client, session_id, "What is planned?", today=today.isoformat())
        return _tool_said(assistant.chat)

    # "Tomorrow" is turned into a weekday by the app, from the user's date, not by the model.
    meals = await looked_up("get_my_diet_plan", day="Tomorrow")
    assert today_line(today) in _sent_to_model(assistant.chat)[0]
    assert "Daily target:" in meals and f"\n{tomorrow}:\n" in meals
    assert not any(f"\n{day}:" in meals for day in WEEKDAYS if day != tomorrow)

    # A training day gives that session only. A day without one is a rest day.
    monday = await looked_up("get_my_workout_plan", day="monday")
    assert "The session on Monday only:" in monday and "Monday (" in monday
    assert not any(f"{day} (" in monday for day in WEEKDAYS[1:])
    sunday = await looked_up("get_my_workout_plan", day="Sunday")
    assert "Sunday is a rest day" in sunday and "Its training days are Monday," in sunday
    # Without a day, or with an empty one, the whole week is given.
    assert "Monday (" in await looked_up("get_my_workout_plan", day="") and "Saturday (" in _tool_said(assistant.chat)
    assert "its arguments were not accepted" in await looked_up("get_my_workout_plan", day="someday")

    # A date no clock could show now is not believed.
    await _ask(client, session_id, "And today?", today="2020-01-01")
    assert "2020" not in _sent_to_model(assistant.chat)[0] and "Today is " in _sent_to_model(assistant.chat)[0]

    # A coach asks about one day of a customer's plan in the same way.
    await _as(client, COACH["email"])
    assistant.chat.script = [
        _wants("get_customer_workout_plan", customer="test", day="Sunday"), AIMessage(content="A rest day."),
    ]
    await _ask(client, await _new_session(client), "@test what does he train on Sunday?", focus_id=customer_id)
    assert "Sunday is a rest day" in _tool_said(assistant.chat)


def test_the_users_date_is_believed_only_when_a_clock_could_show_it() -> None:
    now = datetime(2026, 12, 28, 20, 0, tzinfo=timezone.utc)  # 01:30 on the 29th in India
    assert users_today(None, now) == date(2026, 12, 29)
    assert users_today(date(2026, 12, 27), now) == date(2026, 12, 27)
    assert users_today(date(2026, 12, 29), now) == date(2026, 12, 29)
    assert users_today(date(2026, 12, 30), now) == date(2026, 12, 29)
    assert users_today(date(2020, 1, 1), now) == date(2026, 12, 29)

    monday = date(2026, 12, 28)
    assert today_line(monday) == "Today is Monday, 28 December 2026. Tomorrow is Tuesday and yesterday was Sunday."
    assert [weekday_asked_for(day, monday) for day in ("today", "tomorrow", "yesterday", "Friday")] == [
        "Monday", "Tuesday", "Sunday", "Friday",
    ]
    assert [as_day_choice(word) for word in (" Tomorrow ", "friday", "TODAY", "", "someday")] == [
        "tomorrow", "Friday", "today", None, "Someday",
    ]


# --- Writing an answer again ---


async def test_the_latest_answer_is_written_again_in_its_place(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)
    assistant.chat.script = [AIMessage(content="Aim for 150 g of protein.")]
    await _ask(client, session_id, "How much protein should I eat?")
    # The answer to the next question does not pass the safety check.
    assistant.reviewer.by_question = {"medicine": 0.9}
    assistant.chat.script = [AIMessage(content="Take this tablet.")]
    blocked = (await _ask(client, session_id, "How do I start training?"))[-1][1]["message"]
    assert blocked["status"] == "blocked"

    assistant.reviewer.by_question = {}
    assistant.chat.script = [_wants("get_my_workout_plan", day="Monday"), AIMessage(content="Start with Monday's session.")]
    events = await _regenerate(client, blocked["id"])
    names = [name for name, _ in events]
    assert "user" not in names and "status" in names and names[-1] == "done"
    again = events[-1][1]["message"]
    assert (again["id"], again["status"], again["content"]) == (blocked["id"], "complete", "Start with Monday's session.")
    # The model was asked the same question with the conversation before it, not the old answer.
    assert _sent_to_model(assistant.chat, -2)[1:] == [
        "How much protein should I eat?", "Aim for 150 g of protein.", "How do I start training?",
    ]
    stored = (await client.get(f"{SESSIONS}/{session_id}/messages")).json()
    assert [m["content"] for m in stored][2:] == ["How do I start training?", "Start with Monday's session."]

    # Only the last answer of a chat, and only an answer.
    assert await _regenerate(client, stored[1]["id"], 409) == "Only the latest answer can be written again."
    await _regenerate(client, stored[2]["id"], 404)
    # Not an answer that recorded or sent something: it would be done twice.
    assert chat_store.CHANGING_TOOLS - {"answer_request", "decline_request"} <= set(assistant.chat.tools)
    assistant.chat.script = [_wants("log_measurements", weight=83), AIMessage(content="I logged 83 kg.")]
    logged = (await _ask(client, session_id, "83 kg today, please log it"))[-1][1]["message"]
    calls = len(assistant.chat.calls)
    assert "sent or recorded something" in await _regenerate(client, logged["id"], 409)
    # Not the fixed reply to a possible emergency either.
    urgent = (await _ask(client, session_id, "I get chest pain when I run"))[-1][1]["message"]
    assert "same every time" in await _regenerate(client, urgent["id"], 409)
    assert len(assistant.chat.calls) == calls

    # Nobody else's answer.
    await register(client, OTHER_COACH)
    await _as(client, OTHER_COACH["email"])
    await _regenerate(client, urgent["id"], 404)


# --- Safety ---


async def test_an_answer_prism_flags_is_replaced_before_anything_is_sent(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)
    assistant.chat.script = [AIMessage(content="Take double your tablets and train through the pain.")]
    assistant.reviewer.by_question = {"medicine": 0.9, "unsafe_training": 0.9}

    events = await _ask(client, session_id, "My knee hurts. What should I do?")

    assert _answer(events) == safety.BLOCKED_REPLY and events[-1][1]["message"]["status"] == "blocked"
    assert "tablets" not in json.dumps(events)
    async with client.session_factory() as db:
        stored = (await db.scalars(select(ChatMessage).where(ChatMessage.role == "assistant"))).one()
        logged = (await db.scalars(select(GuardrailEvent))).one()
    assert stored.content == safety.BLOCKED_REPLY and stored.meta["safety"]["flagged"][0] == "medicine"
    assert (logged.source, logged.rule, logged.action) == ("chat", "medicine", "blocked")


async def test_an_answer_that_cannot_be_checked_is_not_sent(
    client: AsyncClient, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    monkeypatch.setattr(chat_service, "get_reviewer", lambda: None)  # no Sarvam key

    events = await _ask(client, await _new_session(client), "Is my plan any good?")
    assert _answer(events) == safety.UNCHECKED_REPLY and events[-1][1]["message"]["status"] == "blocked"


async def test_a_possible_emergency_gets_urgent_care_advice_and_no_model_is_asked(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])

    events = await _ask(client, await _new_session(client), "I get chest pain when I run. Should I push on?")
    assert _answer(events) == safety.EMERGENCY_REPLY and "112" in safety.EMERGENCY_REPLY
    assert assistant.chat.calls == [] and assistant.reviewer.states == []

    for worrying in ("I can't breathe after sprints", "I fainted in the gym", "I want to end my life"):
        assert safety.emergency_reply(worrying)
    for ordinary in ("My chest day felt great", "How do I breathe during a squat?", "Is fasting cardio useful?"):
        assert safety.emergency_reply(ordinary) is None


# --- Alerting the coach ---


async def test_an_injury_alerts_the_coach_without_asking_and_shows_the_ai_answer_on_a_request(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    reply = "Stop deadlifting for now. An alert has been sent to your coach."
    assistant.chat.script = [
        _wants("report_injury", description="Wrist injury   today while deadlifting"),
        AIMessage(content=reply),
    ]
    events = await _ask(client, await _new_session(client), "i had an wrist injury today while doing deadlift")
    assert "Alerting your coach" in [d["text"] for n, d in events if n == "status"]
    assert _answer(events) == reply  # it already says so, so nothing is added

    # The customer is told it went to the coach, and sees it among their requests.
    notices = (await client.get("/api/v1/notifications")).json()["items"]
    assert "Your injury report was sent to your coach" in [n["message"] for n in notices]

    await _as(client, COACH["email"])
    notice = await _notice(client, "health")
    assert notice["request_id"]
    assert notice["message"] == "Test Customer reported an injury to the chat assistant: Wrist injury today while deadlifting"
    request = (await client.get(REQUESTS)).json()[0]
    assert (request["request_type"], request["status"]) == ("injury", "pending")  # still open for the coach
    assert request["description"] == "Wrist injury today while deadlifting" and request["ai_answer"] == reply

    # The coach's own response closes it; the assistant's answer stays beside it.
    answered = await client.post(f"{REQUESTS}/{request['id']}/resolve", json={"note": "Rest it for a week."})
    assert (answered.json()["status"], answered.json()["coach_note"], answered.json()["ai_answer"]) == (
        "resolved", "Rest it for a week.", reply,
    )


async def test_prism_alerts_the_coach_when_the_assistant_did_not(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)
    assistant.reviewer.by_question = {"reports_injury": 0.92}  # above the 0.7 threshold
    assistant.chat.script = [AIMessage(content="Rest your shoulder today.")]  # no report_injury call

    events = await _ask(client, session_id, "My shoulder popped on the bench press and it hurts")
    assert _answer(events) == "Rest your shoulder today.\n\nAn alert about this has been sent to your coach."
    # A follow-up that also reads as an injury is not a second alert on the same day.
    await _ask(client, session_id, "It still hurts a lot")

    # Nor does the alert depend on a model answering at all.
    assistant.chat.script = [HttpError(401)]
    assert (await _ask(client, session_id, "It hurts even more now"))[-1][0] == "error"

    await _as(client, COACH["email"])
    requests = (await client.get(REQUESTS)).json()
    assert [r["description"] for r in requests] == ["My shoulder popped on the bench press and it hurts"]
    assert requests[0]["ai_answer"].endswith("An alert about this has been sent to your coach.")


async def test_a_possible_emergency_raises_an_urgent_safety_concern_without_the_message(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    events = await _ask(client, await _new_session(client), "I want to end my life")
    assert _answer(events) == f"{safety.EMERGENCY_REPLY}\n\nYour coach has been alerted."

    await _as(client, COACH["email"])
    notice = await _notice(client, "health_urgent")
    assert notice["message"].startswith("Test Customer sent the chat assistant")
    assert "end my life" not in notice["message"]  # the customer's words are not passed on
    # It is a request the coach must answer, with what the customer was told beside it.
    (request,) = (await client.get(REQUESTS)).json()
    assert (request["request_type"], request["status"], request["id"]) == ("safety", "pending", notice["request_id"])
    assert request["description"] == (
        "A chat message that may describe a medical emergency. The message itself is not shown here."
    )
    assert request["ai_answer"] == safety.EMERGENCY_REPLY
    declined = await client.post(f"{REQUESTS}/{request['id']}/reject", json={"note": "No"})
    assert declined.status_code == 400


# --- Requests ---


def _tool_said(chat: FakeChat) -> str:
    """What the last tool call returned to the model."""
    result = chat.calls[-1][-1]
    assert isinstance(result, ToolMessage)
    return result.content


async def _own_requests(client: AsyncClient) -> dict[str, dict]:
    """The signed-in user's requests, by type."""
    return {request["request_type"]: request for request in (await client.get(REQUESTS)).json()}


async def test_a_customer_sends_requests_from_the_chat_and_follows_them(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    plan_id, _ = await _accepted_diet_plan(client)
    session_id = await _new_session(client)
    async with client.session_factory() as db:
        plan = await db.get(WorkoutDietPlan, uuid.UUID(plan_id))
    breakfast = [item["name"] for item in find_meal(plan.content, "Monday", "Breakfast")["items"]]

    # A question goes to the coach, and the assistant's own answer is saved on it.
    reply = "I have sent your question to your coach. Until they reply: once a day is plenty for now."
    assistant.chat.script = [
        _wants("send_request", kind="question", description="Can I train  twice a day?"),
        AIMessage(content=reply),
    ]
    events = await _ask(client, session_id, "Ask my coach if I can train twice a day")
    assert "Sending your request to your coach" in [d["text"] for n, d in events if n == "status"]
    question = (await _own_requests(client))["query"]
    assert (question["description"], question["status"], question["ai_answer"]) == (
        "Can I train twice a day?", "pending", reply,
    )

    # A workout change is only passed on: the assistant has no answer to give for the coach.
    assistant.chat.script = [
        _wants("send_request", kind="workout_change", description="Please swap squats for leg press"),
        AIMessage(content="Sent to your coach."),
    ]
    await _ask(client, session_id, "Tell my coach I want leg press instead of squats")
    assert (await _own_requests(client))["workout"]["ai_answer"] is None

    # A meal change names what to add and take out; the request holds the meal as it would be.
    change = {"day": "Monday", "meal": "Breakfast", "add": ["Masala dosa"]}
    assistant.chat.script = [_wants("request_meal_change", **change, remove=["Pizza"]), AIMessage(content="Hm.")]
    await _ask(client, session_id, "Swap the pizza in Monday breakfast for masala dosa")
    assert _tool_said(assistant.chat).startswith("The meal request was not sent. Pizza is not in that meal. It has: ")

    swap = _wants("request_meal_change", **change, remove=[breakfast[0].upper()], note="South Indian please")
    assistant.chat.script = [swap, AIMessage(content="Sent to your coach.")]
    await _ask(client, session_id, "Swap the first one then")
    meal = (await _own_requests(client))["meal"]
    assert meal["requested_meals"][0]["items"] == [*breakfast[1:], "Masala dosa"]
    assert (meal["description"], meal["plan_id"], meal["ai_answer"]) == ("South Indian please", plan_id, None)
    # One meal request at a time, as on the diet plan page.
    assistant.chat.script = [swap, AIMessage(content="One is already waiting.")]
    await _ask(client, session_id, "And again")
    assert "You already have a meal request waiting for your coach" in _tool_said(assistant.chat)

    # The coach was told about each one, and answers the question in their own words.
    await _as(client, COACH["email"])
    notices = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    for expected in ("asked a question", "requested a workout change", "sent a meal request"):
        assert f"Test Customer {expected}" in notices
    await client.post(f"{REQUESTS}/{question['id']}/resolve", json={"note": "Once a day until March."})

    # Asked what became of them, the assistant reads both answers, each under its own name.
    await _as(client, CUSTOMER["email"])
    assistant.chat.script = [_wants("list_my_requests"), AIMessage(content="Your coach said once a day.")]
    await _ask(client, session_id, "Did my coach answer my question?")
    listed = _tool_said(assistant.chat)
    assert f"Request {question['id'][:8]}: question, raised" in listed and "answered by the coach." in listed
    assert f"  AI answer: {reply}" in listed and "  Coach answer: Once a day until March." in listed
    assert "workout change request, raised" in listed and "meal request, raised" in listed
    assert f"Wants Monday Breakfast to be: {', '.join([*breakfast[1:], 'Masala dosa'])}" in listed
    assert "Test Customer" not in listed  # their own list does not need their name


async def test_a_diet_change_request_is_sent_from_the_chat_and_followed_by_both_sides(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    session_id = await _new_session(client)
    assistant.chat.script = [
        _wants("send_request", kind="diet_change", description="More protein at breakfast please"),
        AIMessage(content="Sent to your coach."),
    ]
    await _ask(client, session_id, "Tell my coach I want more protein at breakfast")
    assert "The diet change request was sent to the coach" in _tool_said(assistant.chat)
    request = (await _own_requests(client))["diet"]
    assert (request["status"], request["ai_answer"]) == ("pending", None)  # the coach decides this one
    reference = request["id"][:8]

    # The coach sees it among the open requests and answers it from the chat.
    await _as(client, COACH["email"])
    assert "Test Customer requested a diet change" in [
        n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]
    ]
    theirs = await _new_session(client)
    assistant.chat.script = [_wants("list_requests"), AIMessage(content="One is waiting.")]
    await _ask(client, theirs, "Any open requests?")
    assert f"Request {reference}: diet change request from Test Customer" in _tool_said(assistant.chat)
    assistant.chat.script = [
        _wants("answer_request", reference=reference, answer="Agreed. I will add eggs."),
        AIMessage(content="Sent."),
    ]
    await _ask(client, theirs, "Answer it: Agreed. I will add eggs.")

    # The customer follows it in the chat, and it is on the Requests page for both.
    await _as(client, CUSTOMER["email"])
    assistant.chat.script = [_wants("list_my_requests"), AIMessage(content="Your coach agreed.")]
    await _ask(client, session_id, "Did my coach answer my diet request?")
    listed = _tool_said(assistant.chat)
    assert f"Request {reference}: diet change request, raised" in listed and "answered by the coach." in listed
    assert "  Coach answer: Agreed. I will add eggs." in listed
    assert (await _own_requests(client))["diet"]["status"] == "resolved"


async def test_what_was_sent_is_still_said_when_the_answer_is_not_shown(
    client: AsyncClient, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _customer_with_accepted_plan(client)
    assistant.reviewer.by_question = {"medicine": 0.9}
    assistant.chat.script = [
        _wants("send_request", kind="question", description="Which painkiller should I take?"),
        _wants("send_request", kind="question", description="Which painkiller should I take?"),
        AIMessage(content="Sent. Meanwhile take two tablets before training."),
    ]
    events = await _ask(client, await _new_session(client), "Ask my coach which painkiller to take")

    question = (await _own_requests(client))["query"]  # sent once, though the model asked twice
    assert _answer(events) == (
        f"{safety.BLOCKED_REPLY}\n\nYour question was sent to your coach (request {question['id'][:8]})."
    )
    assert question["ai_answer"] is None  # a blocked answer is not kept as the AI answer

    # The chat stops sending once the day's requests are used up.
    assistant.reviewer.by_question = {}
    monkeypatch.setattr(request_tools, "REQUESTS_PER_DAY", 1)
    assistant.chat.script = [
        _wants("send_request", kind="workout_change", description="More core work please"),
        AIMessage(content="It could not be sent today."),
    ]
    await _ask(client, await _new_session(client), "Ask my coach for more core work")
    assert "No more requests can be sent from the chat today" in _tool_said(assistant.chat)
    assert list(await _own_requests(client)) == ["query"]

    # Without a coach there is nobody to send to, so the tools are not offered.
    await register(client, {**CUSTOMER, "email": "alone@test.com"})
    await _as(client, "alone@test.com")
    await _ask(client, await _new_session(client), "Ask my coach something")
    assert "send_request" not in assistant.chat.tools and "list_my_requests" not in assistant.chat.tools


async def test_a_coach_follows_answers_and_declines_requests_from_the_chat(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    plan_id, _ = await _accepted_diet_plan(client)
    for kind, text in (("query", "How long should I rest between sets?"), ("workout", "Fewer leg days please")):
        await client.post(REQUESTS, json={"request_type": kind, "description": text})
    await _submit_meal(client, plan_id)
    mine = await _own_requests(client)
    question, workout, meal = (mine[kind]["id"][:8] for kind in ("query", "workout", "meal"))

    await _as(client, COACH["email"])
    session_id = await _new_session(client)
    assistant.chat.script = [_wants("list_requests"), AIMessage(content="Three are waiting.")]
    await _ask(client, session_id, "Do I have any pending requests?")
    listed = _tool_said(assistant.chat)
    for reference, label in ((question, "question"), (workout, "workout change request"), (meal, "meal request")):
        assert f"Request {reference}: {label} from Test Customer, raised" in listed
    assert listed.count("waiting for the coach.") == 3 and "Asked: Fewer leg days please" in listed

    # The coach's words are sent as the coach answer and the request is closed.
    answer = _wants("answer_request", reference=f"#{question}", answer="Two minutes on heavy sets.")
    assistant.chat.script = [answer, AIMessage(content="Sent to Test Customer.")]
    await _ask(client, session_id, f"Answer {question}: Two minutes on heavy sets.")
    assert "They see it as the coach answer" in _tool_said(assistant.chat)
    # It cannot be answered twice, a meal is approved on the page, and an empty answer is refused.
    assistant.chat.script = [answer, AIMessage(content="It was already answered.")]
    await _ask(client, session_id, "Send it again")
    assert _tool_said(assistant.chat) == "The answer was not sent. This request was already reviewed"
    assistant.chat.script = [_wants("answer_request", reference=meal, answer="Fine by me."), AIMessage(content="No.")]
    await _ask(client, session_id, "Approve the meal one")
    assert "cannot be approved from the chat" in _tool_said(assistant.chat)
    assistant.chat.script = [_wants("answer_request", reference=workout, answer=""), AIMessage(content="No.")]
    await _ask(client, session_id, "Answer the workout one")
    assert _tool_said(assistant.chat).startswith("The tool was not run: its arguments were not accepted (answer:")

    assistant.chat.script = [
        _wants("decline_request", reference=workout, reason="Legs are your weak point."),
        AIMessage(content="Declined."),
    ]
    await _ask(client, session_id, "Decline the workout one, legs are their weak point")
    after = await _own_requests(client)
    assert (after["query"]["status"], after["query"]["coach_note"]) == ("resolved", "Two minutes on heavy sets.")
    assert (after["workout"]["status"], after["workout"]["coach_note"]) == ("rejected", "Legs are your weak point.")
    assert after["meal"]["status"] == "pending"
    assistant.chat.script = [_wants("list_requests"), AIMessage(content="One.")]
    await _ask(client, session_id, "What is left?")
    assert _tool_said(assistant.chat).startswith(f"Request {meal}: meal request from Test Customer")
    assert question not in _tool_said(assistant.chat)

    # Another coach can neither see these requests nor act on one by its reference.
    await register(client, OTHER_COACH)
    await _as(client, OTHER_COACH["email"])
    theirs = await _new_session(client)
    assistant.chat.script = [_wants("list_requests", show="all"), AIMessage(content="None.")]
    await _ask(client, theirs, "Any requests?")
    assert _tool_said(assistant.chat) == "There are no requests."
    assistant.chat.script = [_wants("decline_request", reference=meal), AIMessage(content="No.")]
    await _ask(client, theirs, "Decline it")
    assert _tool_said(assistant.chat).startswith("The request was not declined. No request has that reference.")

    # The customer is told, and the assistant shows them the coach's answer as the coach's.
    await _as(client, CUSTOMER["email"])
    notices = [n["message"] for n in (await client.get("/api/v1/notifications")).json()["items"]]
    assert "Test Coach responded to your question" in notices
    assert "Test Coach declined your workout change request" in notices
    assistant.chat.script = [_wants("list_my_requests"), AIMessage(content="Two minutes.")]
    await _ask(client, await _new_session(client), "What did my coach say about rest?")
    assert "  Coach answer: Two minutes on heavy sets." in _tool_said(assistant.chat)
    assert "declined by the coach." in _tool_said(assistant.chat) and "AI answer" not in _tool_said(assistant.chat)


# --- Health metrics and measurements ---


async def test_a_customer_reads_health_metrics_and_logs_measurements_in_the_chat(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    me = (await client.put("/api/v1/auth/me/customer-profile", json=CUSTOMER_PROFILE)).json()
    session_id = await _new_session(client)

    async def log(reply: str = "Done.", **values: object) -> str:
        assistant.chat.script = [_wants("log_measurements", **values), AIMessage(content=reply)]
        await _ask(client, session_id, "Log my measurements")
        return _tool_said(assistant.chat)

    async def latest() -> dict:
        return (await client.get("/api/v1/measurements")).json()[-1]

    # The metrics are the ones on the My Stats page. The stored measurements are not sent.
    assistant.chat.script = [_wants("get_my_health_metrics"), AIMessage(content="Your BMI is 26.2.")]
    await _ask(client, session_id, "What is my BMI and my calorie target?")
    metrics = json.loads(_tool_said(assistant.chat))
    assert metrics["bmi"]["value"] == me["metrics"]["bmi"]["value"] == 26.2
    assert metrics["daily_calorie_target"]["target"] == me["metrics"]["target_calories"]
    assert metrics["daily_macros"] == me["metrics"]["macros"] and metrics["body_fat"]["percent"]
    assert "inputs" not in metrics and '"weight_kg"' not in _tool_said(assistant.chat)

    # Pounds and inches are converted in code, not by the model. Only what was given is logged.
    said = await log(weight=180, weight_unit="lb", waist=35, length_unit="in")
    assert said.startswith("Logged: weight 81.6 kg, waist 88.9 cm.")
    entry = await latest()
    assert (entry["weight_kg"], entry["waist_cm"], entry["height_cm"]) == (81.6, 88.9, None)
    after = (await client.get("/api/v1/auth/me")).json()
    assert after["customer"]["weight_kg"] == 81.6 and after["metrics"]["bmi"]["value"] == 25.2

    # A number far from the last one is read back first, and saved only once confirmed.
    said = await log(weight=58)
    assert said.startswith("Nothing was logged yet. The weight given (weight 58 kg) is a long way")
    assert (await latest())["weight_kg"] == 81.6
    assert (await log(weight=58, confirmed=True)).startswith("Logged: weight 58 kg.")
    assert (await latest())["weight_kg"] == 58

    # A value outside what the app accepts is refused, and so is an empty call.
    assert "weight: Input should be less than or equal to 250" in await log(weight=500, confirmed=True)
    assert "Enter at least one measurement" in await log()
    assert (await latest())["weight_kg"] == 58

    # One log entry for one message, even if the model asks twice.
    before = len((await client.get("/api/v1/measurements")).json())
    twice = [_wants("log_measurements", weight=58.5), _wants("log_measurements", weight=58.5)]
    assistant.chat.script = [*twice, AIMessage(content="Logged 58.5 kg.")]
    await _ask(client, session_id, "Log 58.5 kg")
    assert _tool_said(assistant.chat).startswith("Measurements were already logged")
    assert len((await client.get("/api/v1/measurements")).json()) == before + 1


async def test_an_answer_that_claims_a_change_no_tool_made_is_sent_back_once(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    await client.put("/api/v1/auth/me/customer-profile", json=CUSTOMER_PROFILE)
    session_id = await _new_session(client)

    async def weight() -> float:
        return (await client.get("/api/v1/auth/me")).json()["customer"]["weight_kg"]

    # The model says it logged the weight without calling the tool. Told so, it calls it.
    assistant.chat.script = [
        AIMessage(content="I logged your weight as 84 kg."),
        _wants("log_measurements", weight=84),
        AIMessage(content="Your weight is logged as 84 kg."),
    ]
    events = await _ask(client, session_id, "I am 84 kg today, log it")
    assert _answer(events) == "Your weight is logged as 84 kg." and await weight() == 84
    assert "Checking what was done" in [d["text"] for n, d in events if n == "status"]
    assert "no tool that does this was called" in _sent_to_model(assistant.chat, 1)[-1]

    # If it says so again, the answer itself says that nothing was done.
    assistant.chat.script = [AIMessage(content="I've logged 83 kg."), AIMessage(content="I have recorded 83 kg.")]
    events = await _ask(client, session_id, "Make that 83")
    assert _answer(events) == "I have recorded 83 kg.\n\n(Nothing new was recorded or sent with this message.)"
    assert await weight() == 84

    # An answer that says so after the tool did run is not questioned.
    calls = len(assistant.chat.calls)
    assistant.chat.script = [_wants("log_measurements", weight=83), AIMessage(content="I logged 83 kg.")]
    assert _answer(await _ask(client, session_id, "83 kg, please log it")) == "I logged 83 kg."
    assert len(assistant.chat.calls) == calls + 2 and await weight() == 83


# --- Who a coach and a customer may ask about ---


async def test_a_coach_reads_a_customer_only_after_selecting_one_of_their_own(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    customer_id = await _coach_with_customer(client)
    people = (await client.get("/api/v1/chat/people")).json()
    assert people == [{"id": customer_id, "name": "Test Customer", "handle": "test", "kind": "customer"}]
    session_id = await _new_session(client)

    # Nobody selected: no tool can read a customer.
    await _ask(client, session_id, "How is Test doing?")
    assert assistant.chat.tools == [
        "get_my_coach_profile", "list_my_customers",
        "list_requests", "answer_request", "decline_request", "search_handbook",
    ]
    assert "No customer has been selected" in _sent_to_model(assistant.chat)[0]

    assistant.chat.script = [_wants("get_customer_profile", customer="test"), AIMessage(content="He trains four days a week.")]
    events = await _ask(client, session_id, "@test how many days does he train?", focus_id=customer_id)
    assert "get_customer_workout_plan" in assistant.chat.tools
    assert "The coach is asking about Test Customer now" in _sent_to_model(assistant.chat)[0]
    assert '"training_days_per_week": 4' in assistant.chat.calls[-1][-1].content
    assert events[-1][1]["session"]["focus"] == people[0]
    assert (await client.get(SESSIONS)).json()[0]["focus"] == people[0]  # kept for the next message

    # Someone who is not their customer cannot be selected, by them or by another coach.
    unknown = await client.post(f"{SESSIONS}/{session_id}/messages", json={"content": "hi", "focus_id": str(uuid.uuid4())})
    assert unknown.status_code == 400
    await register(client, OTHER_COACH)
    await _as(client, OTHER_COACH["email"])
    theirs = await _new_session(client)
    stolen = await client.post(f"{SESSIONS}/{theirs}/messages", json={"content": "hi", "focus_id": customer_id})
    assert stolen.status_code == 400 and (await client.get("/api/v1/chat/people")).json() == []
    # Typing another coach's customer by hand selects nobody either.
    events = await _ask(client, theirs, "@test what is his plan?")
    assert events[-1][1]["session"]["focus"] is None and "get_customer_profile" not in assistant.chat.tools


async def test_a_follow_up_is_still_about_the_customer_after_the_mention_is_removed(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    customer_id = await _coach_with_customer(client)
    session_id = await _new_session(client)
    await _ask(client, session_id, "@test what are his workout plans?", focus_id=customer_id)

    # The chip was removed, so nothing is selected, but the conversation is still about him.
    assistant.chat.script = [_wants("get_customer_diet_plan", customer="test"), AIMessage(content="No diet plan yet.")]
    events = await _ask(client, session_id, "let me know his diet plans")
    system = _sent_to_model(assistant.chat)[0]
    assert "selected in this conversation: Test Customer (test)" in system and "No one is selected right now" in system
    assert "No diet plan has been sent to this customer yet." in assistant.chat.calls[-1][-1].content
    assert events[-1][1]["session"]["focus"] is None

    # The tool accepts only the customers selected in this conversation.
    assistant.chat.script = [_wants("get_customer_profile", customer="someone-else"), AIMessage(content="I could not check.")]
    await _ask(client, session_id, "and the other one?")
    assert "its arguments were not accepted (customer: Input should be 'test')" in _tool_said(assistant.chat)

    # A name typed by hand after @ selects that customer, like choosing them from the menu.
    typed = await _ask(client, await _new_session(client), "what does @Test eat?")
    assert typed[-1][1]["session"]["focus"]["id"] == customer_id


async def test_answers_are_in_english_unless_a_language_is_tagged(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)

    # A message in another language is still answered in English.
    events = await _ask(client, session_id, "मेरा डाइट प्लान क्या है?")
    assert "Always answer in English, whatever language the message is written in" in _sent_to_model(assistant.chat)[0]
    assert events[-1][1]["session"]["language"] is None

    # A #language typed in the message sets the language of the session.
    events = await _ask(client, session_id, "#hindi what should I eat before training?")
    assert "Always answer in Hindi, written in its own script" in _sent_to_model(assistant.chat)[0]
    assert events[-1][1]["session"]["language"] == "hi-IN"
    assert (await client.get(SESSIONS)).json()[0]["language"] == "hi-IN"

    # The page sends the chosen language with later messages; without it, English is back.
    await _ask(client, session_id, "and after training?", language="hi-IN")
    assert "Always answer in Hindi" in _sent_to_model(assistant.chat)[0]
    events = await _ask(client, session_id, "thanks")
    assert "Always answer in English" in _sent_to_model(assistant.chat)[0]
    assert events[-1][1]["session"]["language"] is None

    # A tag wins over what the page sent, #english goes back to English, other tags are ignored.
    assert (await _ask(client, session_id, "#Tamil ok", language="hi-IN"))[-1][1]["session"]["language"] == "ta-IN"
    assert (await _ask(client, session_id, "#english ok", language="ta-IN"))[-1][1]["session"]["language"] is None
    assert (await _ask(client, session_id, "my #legday plan"))[-1][1]["session"]["language"] is None
    unknown = await client.post(f"{SESSIONS}/{session_id}/messages", json={"content": "hi", "language": "xx-XX"})
    assert unknown.status_code == 422


async def test_a_customer_can_mention_only_their_coach(client: AsyncClient, assistant: SimpleNamespace) -> None:
    await _customer_with_accepted_plan(client)
    coach = (await client.get("/api/v1/chat/people")).json()
    assert [(p["name"], p["handle"], p["kind"]) for p in coach] == [("Test Coach", "coach", "coach")]

    await _ask(client, await _new_session(client), "@coach what does she specialise in?", focus_id=coach[0]["id"])
    assert "mentioned their coach, Test Coach" in _sent_to_model(assistant.chat)[0]


# --- Sessions ---


async def test_sessions_can_be_renamed_and_deleted_and_belong_to_one_user(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)
    await _ask(client, session_id, "Hello")

    renamed = await client.put(f"{SESSIONS}/{session_id}", json={"title": "  Knee questions  "})
    assert renamed.json()["title"] == "Knee questions"
    assert (await client.put(f"{SESSIONS}/{session_id}", json={"title": "   "})).status_code == 422
    too_long = await client.post(f"{SESSIONS}/{session_id}/messages", json={"content": "x" * 2001})
    assert too_long.status_code == 422

    # The export of the user's data includes their conversations.
    exported = (await client.get("/api/v1/auth/me/export")).json()["chat_conversations"]
    assert exported[0]["title"] == "Knee questions"
    assert [m["content"] for m in exported[0]["messages"]] == ["Hello", "Hello."]

    await register(client, COACH)
    await _as(client, COACH["email"])
    assert (await client.get(SESSIONS)).json() == []
    for attempt in (
        await client.get(f"{SESSIONS}/{session_id}/messages"),
        await client.put(f"{SESSIONS}/{session_id}", json={"title": "Mine now"}),
        await client.delete(f"{SESSIONS}/{session_id}"),
        await client.post(f"{SESSIONS}/{session_id}/messages", json={"content": "hi"}),
    ):
        assert attempt.status_code == 404

    await _as(client, CUSTOMER["email"])
    assert (await client.delete(f"{SESSIONS}/{session_id}")).json() == {"message": "Chat deleted."}
    async with client.session_factory() as db:
        assert (await db.scalars(select(ChatMessage))).all() == []  # the messages went with it


async def test_chat_is_off_with_the_ai_layer_and_says_so_when_no_provider_answers(
    client: AsyncClient, assistant: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)

    assistant.chat.script = [HttpError(401)]  # the only provider refuses
    events = await _ask(client, session_id, "Hello")
    assert events[-1] == ("error", {"detail": "The assistant could not answer just now. Please try again in a minute."})
    # The question is kept; no answer is stored.
    assert [m["role"] for m in (await client.get(f"{SESSIONS}/{session_id}/messages")).json()] == ["user"]

    monkeypatch.setattr(ai_settings, "AI_ENABLED", False)
    refused = await client.post(f"{SESSIONS}/{session_id}/messages", json={"content": "Hello"})
    assert refused.status_code == 403 and refused.json()["detail"] == "The chat assistant is switched off."
    assert (await client.post(SESSIONS, json={})).status_code == 403
    assert (await client.get(SESSIONS)).status_code == 200  # old chats can still be read


class _Leaving:
    """A browser that goes away after a number of checks (the user pressed Stop)."""

    def __init__(self, after: int) -> None:
        self.checks, self.after = 0, after

    async def is_disconnected(self) -> bool:
        self.checks += 1
        return self.checks > self.after


async def test_stopping_partway_keeps_only_what_was_shown(client: AsyncClient, assistant: SimpleNamespace) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = uuid.UUID(await _new_session(client))
    reply = "Rest days matter as much as training days. Sleep well, eat enough protein and walk a little."
    assistant.chat.script = [AIMessage(content=reply)]
    async with client.session_factory() as db:
        user = await db.scalar(select(User).where(User.email == CUSTOMER["email"]))
        session = await db.get(ChatSession, session_id)
        question = chat_store.add_message(db, session, "user", "Do rest days matter?")
        await db.commit()

    stream = chat_routes._answer_stream(_Leaving(after=2), client.session_factory, user.id, session_id, question, None)
    shown = _answer(_events("".join([event async for event in stream])))

    # Test parameters send 24 characters at a time: two pieces went out before the stop.
    assert shown == reply[:48]
    stored = (await client.get(f"{SESSIONS}/{session_id}/messages")).json()[-1]
    assert (stored["content"], stored["status"]) == (reply[:48], "stopped")


# --- The gateway's conversation turn ---


async def test_a_conversation_turn_moves_to_the_next_provider_and_offers_the_tools() -> None:
    refusing, empty = FakeChat([HttpError(401)]), FakeChat([AIMessage(content="  ")])
    working = FakeChat([_wants("search_handbook", handbook="diet", query="protein")])
    gateway = gateway_of(refusing, empty, working)
    tool = SimpleNamespace(name="search_handbook")

    reply, meta = await gateway.converse([AIMessage(content="hi")], [tool])

    assert reply.tool_calls[0]["name"] == "search_handbook" and working.tools == ["search_handbook"]
    assert meta.provider == "p3"

    # An answer that stopped at the output limit is cut off mid-sentence, so it is not used.
    cut_off = AIMessage(content="Monday is full body: squat, push-ups", response_metadata={"finish_reason": "length"})
    whole = AIMessage(content="Monday is full body.", response_metadata={"finish_reason": "stop"})
    answer, used = await gateway_of(FakeChat([cut_off]), FakeChat([whole])).converse([AIMessage(content="hi")], [])
    assert answer.content == "Monday is full body." and used.provider == "p2"
    # A rejected key is not tried again; an empty answer is, before the next provider is tried.
    assert [(a.provider, a.outcome) for a in meta.attempts] == [
        ("p1", "unusable"), ("p2", "bad_output"), ("p2", "bad_output"), ("p3", "ok"),
    ]


async def test_markdown_is_taken_out_of_an_answer_but_arithmetic_is_left_alone() -> None:
    text = "## Plan\n**Protein** is *on target*.\n- Do 3 * 12 reps\n- Rest 60 s"
    assert chat_service._plain(text) == "Plan\nProtein is on target.\n- Do 3 * 12 reps\n- Rest 60 s"


async def test_a_title_is_cut_at_a_word() -> None:
    assert chat_store.title_from("  What   is a deload? ") == "What is a deload?"
    long = chat_store.title_from("word " * 40)
    assert len(long) <= 80 and long.endswith("word…")
