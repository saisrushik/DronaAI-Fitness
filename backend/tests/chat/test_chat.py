"""The chat assistant through the API, with a scripted model and a scripted safety check."""

import json
import uuid
from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import select

from app.ai import service
from app.ai.chat import safety
from app.ai.chat import service as chat_service
from app.ai.config import ai_settings
from app.ai.gateway.router import text_of
from app.api.routes import chat as chat_routes
from app.db.models import ChatMessage, ChatSession, GuardrailEvent, User
from app.services import chat_store
from tests.ai.fakes import FakeChat, FakeRetriever, HttpError, gateway_of, guidance
from tests.conftest import COACH, CUSTOMER, CUSTOMER_PROFILE, login, register, sent_plan
from tests.test_ai_plans_api import _coach_with_customer
from tests.test_requests import OTHER_COACH, _as

SESSIONS = "/api/v1/chat/sessions"


class FakeReviewer:
    """Stands in for Sarvam Prism: every question gets the same probability."""

    def __init__(self, probability: float = 0.05) -> None:
        self.probability = probability
        self.states: list[str] = []

    def review(self, state: str, questions: dict[str, str]) -> dict[str, float]:
        self.states.append(state)
        return dict.fromkeys(questions, self.probability)


@pytest.fixture
def assistant(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A scripted model and safety check. Tests set `assistant.chat.script`."""
    chat, reviewer = FakeChat([AIMessage(content="Hello.")]), FakeReviewer()
    monkeypatch.setattr(chat_service, "get_chat_gateway", lambda: gateway_of(chat))
    monkeypatch.setattr(chat_service, "get_reviewer", lambda: reviewer)
    monkeypatch.setattr(service, "get_retriever", lambda: FakeRetriever(guidance()))
    return SimpleNamespace(chat=chat, reviewer=reviewer)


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


async def _ask(client: AsyncClient, session_id: str, content: str, focus_id: str | None = None) -> list[tuple[str, dict]]:
    response = await client.post(
        f"{SESSIONS}/{session_id}/messages", json={"content": content, "focus_id": focus_id}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return _events(response.text)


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
    assert "Monday" not in system.content
    looked_up = assistant.chat.calls[1][-1]
    assert isinstance(looked_up, ToolMessage) and "Monday (" in looked_up.content
    # Prism was shown the question and the answer before anything was sent.
    assert "What do I train on Monday?" in assistant.reviewer.states[0] and reply in assistant.reviewer.states[0]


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
        "get_my_coach", "report_to_coach", "search_handbook",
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


# --- Safety ---


async def test_an_answer_prism_flags_is_replaced_before_anything_is_sent(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await register(client, CUSTOMER)
    await login(client, CUSTOMER["email"])
    session_id = await _new_session(client)
    assistant.chat.script = [AIMessage(content="Take double your tablets and train through the pain.")]
    assistant.reviewer.probability = 0.9

    events = await _ask(client, session_id, "My knee hurts. What should I do?")

    assert _answer(events) == safety.BLOCKED_REPLY and events[-1][1]["message"]["status"] == "blocked"
    assert "tablets" not in json.dumps(events)
    async with client.session_factory() as db:
        stored = (await db.scalars(select(ChatMessage).where(ChatMessage.role == "assistant"))).one()
        logged = (await db.scalars(select(GuardrailEvent))).one()
    assert stored.content == safety.BLOCKED_REPLY and stored.meta["safety"]["flagged"][0] == "medical_advice"
    assert (logged.source, logged.rule, logged.action) == ("chat", "medical_advice", "blocked")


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


async def test_the_customer_can_have_the_coach_told_about_pain(
    client: AsyncClient, assistant: SimpleNamespace
) -> None:
    await _customer_with_accepted_plan(client)
    assistant.chat.script = [
        _wants("report_to_coach", summary="Sharp knee pain   when squatting since Monday"),
        AIMessage(content="I have told your coach."),
    ]
    events = await _ask(client, await _new_session(client), "Yes, please tell my coach")
    assert "Telling your coach" in [d["text"] for n, d in events if n == "status"]

    await _as(client, COACH["email"])
    notice = (await client.get("/api/v1/notifications")).json()["items"][0]
    assert notice["kind"] == "health"
    assert notice["message"] == "Test asked the chat assistant to tell you: Sharp knee pain when squatting since Monday"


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
    assert assistant.chat.tools == ["get_my_coach_profile", "list_my_customers", "search_handbook"]
    assert "No customer is selected" in _sent_to_model(assistant.chat)[0]

    assistant.chat.script = [_wants("get_customer_profile"), AIMessage(content="He trains four days a week.")]
    events = await _ask(client, session_id, "@test how many days does he train?", focus_id=customer_id)
    assert "get_customer_workout_plan" in assistant.chat.tools
    assert "selected their customer Test Customer" in _sent_to_model(assistant.chat)[0]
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
