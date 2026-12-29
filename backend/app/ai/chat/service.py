"""Answers one chat message. The only entry point the API uses for the chat assistant.

    emergency screen -> input rails -> agent (looks facts up with tools) -> output rails -> answer

The rails are the guardrails in `app/ai/guardrails`, run by NeMo Guardrails. On the message
they stop an attempt to change the assistant's rules, a question about a dangerous practice
and a message that is off the subject: each gets a fixed reply and no model is asked. On the
finished answer they look for a leak, a medicine brought up, calories under the safety
floor, what Sarvam Prism flags, and facts nothing backs. An answer that does not pass is
written again once (`_checked`), then replaced by a short note.

The emergency screen and the input rails read English. A message in another language (the
user spoke or tagged one) is put into English for them first, with Sarvam Translate.

Alongside, for a customer who has a coach, the coach is alerted without being asked when the
message reports an injury: by the agent (the `report_injury` tool), and as a backstop by
Prism's own reading of the message. A possible emergency and a question about a dangerous
practice raise a safety concern with the coach (`_safety_reply`). For each of these the coach
is phoned as well, if they agreed to calls (`app/services/coach_calls.py`).

Some tools change something in the app (a request sent to the coach, a coach's answer sent
to a customer, a measurement logged). `_finish` deals with what follows from them once the
answer is known. An answer that says something was logged or sent when no tool did it is
sent back to the model once (`_draft`), and corrected in words if it still says so.

The answer is returned whole. The API sends it to the browser in pieces only after it has
passed the rails, so nothing unchecked is ever shown.

Everything here runs inside one LangSmith trace, `chat_turn`: Prism's reading of the
message, both sets of rails and the agent's steps are its children.
"""

import asyncio
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langsmith import traceable

from app.ai import prompts, service
from app.ai import translate as translation
from app.ai.chat import alerts, lookups, safety
from app.ai.chat.agent import build_agent
from app.ai.chat.days import today_line
from app.ai.chat.languages import ENGLISH, LANGUAGES, language_name
from app.ai.chat.scope import ChatScope
from app.ai.chat.tools import tools_for
from app.ai.config import ai_settings
from app.ai.gateway.errors import AllProvidersFailed
from app.ai.gateway.providers import build_providers
from app.ai.gateway.router import LLMGateway, text_of
from app.ai.guardrails import engine as guardrails
from app.ai.guardrails import replies
from app.ai.params import params
from app.ai.prism import SafetyReviewer, build_reviewer
from app.ai.tracing import configure_tracing, customer_tag
from app.db.models import ChatMessage
from app.services import coach_calls
from app.services.calculator import CALORIE_FLOOR

_NO_ANSWER = "I could not finish looking that up. Please ask again, perhaps in a simpler way."
_COACH_ALERTED = "Your coach has been alerted."
# **bold**, *italic* and # headings. A lone asterisk, as in "3 * 12", is left alone.
_EMPHASIS = re.compile(r"(?<![\w*])\*{1,2}([^*\n]+?)\*{1,2}(?![\w*])")
_HEADING = re.compile(r"^#{1,6}\s+", re.MULTILINE)
# "I logged", "I've sent", "I have recorded": the assistant saying that it changed something.
# English only; in other languages the prompt's own rule is what holds.
_CLAIMS_A_CHANGE = re.compile(
    r"\bI(?:'ve|\u2019ve| have)?(?: just| now| already)? "
    r"(?:logged|recorded|saved|sent|forwarded|passed on|declined)\b",
    re.IGNORECASE,
)
_NOT_DONE = (
    "Check your last answer. It says that something was logged, recorded, sent or declined, "
    "but no tool that does this was called for this message, so nothing was done. If the "
    "user asked for it in this message, call the tool now with what they gave. If not, "
    "answer again without saying that it was done."
)
_NOTHING_CHANGED = "(Nothing new was recorded or sent with this message.)"
_NOT_CHECKED = "The assistant could not check your message just now. Please try again in a minute."
# The input rails whose stops are kept in the customer's safety log. A message that is only
# off the subject is not a safety matter.
_LOGGED_STOPS = ("prompt_injection", "dangerous_practice")
# How many earlier messages the grounding rail is shown beside what was looked up.
_GROUNDING_MESSAGES = 6
# Seconds a message may take to be put into English for the checks that read English, and
# the emergency reply into the user's language. Past it, the turn goes on without.
_TRANSLATION_SECONDS = 8.0


class ChatUnavailable(RuntimeError):
    """The assistant cannot answer right now. The message is written for the user."""


@dataclass(frozen=True)
class ChatAnswer:
    text: str
    status: str  # "complete" or "blocked"
    # Stored on the message: model, tools used, tokens, the safety check, the trace ID.
    meta: dict = field(default_factory=dict)
    # The safety rule that replaced the answer, if one did: "emergency" or a Prism question.
    rule: str = ""


@lru_cache
def get_chat_gateway() -> LLMGateway:
    """One gateway for the process, so circuit breakers remember failing providers."""
    llm = params.llm.model_copy(
        update={"temperature": params.chat.temperature, "max_output_tokens": params.chat.max_output_tokens}
    )
    return LLMGateway(
        build_providers(ai_settings, llm),
        budget_seconds=params.chat.answer_budget_seconds,
        secrets=ai_settings.secret_values(),
    )


@lru_cache
def get_reviewer() -> SafetyReviewer | None:
    return build_reviewer(ai_settings, params.chat.safety.model)


def chat_unavailable_reason() -> str | None:
    """Why nobody can chat right now, or None if they can."""
    return None if ai_settings.AI_ENABLED else "The chat assistant is switched off."


# --- What the model is told ---


def _focus_line(scope: ChatScope) -> str:
    """Who the conversation is about. For a coach, also which customers can be looked up."""
    if scope.role == "customer":
        if scope.focus is None:
            return ""
        return (
            f"They have mentioned their coach, {scope.focus.name}. "
            "Use get_my_coach for facts about the coach."
        )
    customers = [person for person in scope.people if person.kind == "customer"]
    if not customers:
        return (
            "No customer has been selected in this conversation. If the coach asks about one "
            "customer's profile, plans or progress, ask them to type @ and choose that customer."
        )
    listed = ", ".join(f"{person.name} ({person.handle})" for person in customers)
    if scope.focus is not None:
        now = f"The coach is asking about {scope.focus.name} now, unless the message says otherwise."
    else:
        now = (
            "No one is selected right now. Work out from the conversation which of them a "
            'question such as "and his diet plan?" is about, and ask if it is not clear.'
        )
    return (
        f"Customers the coach has selected in this conversation: {listed}. Look each one up "
        f"with the get_customer tools, passing the short name in brackets. {now}"
    )


def _documents_line(scope: ChatScope) -> str:
    """Which of the customer's medical documents this conversation is about."""
    if scope.role != "customer":
        return ""
    if not scope.documents:
        return "No medical document has been attached in this conversation."
    listed = ", ".join(
        f"{document.file_name} (reference {lookups.document_reference(document)})" for document in scope.documents
    )
    return (
        f"Medical documents attached in this conversation, oldest first: {listed}. When they say "
        '"the report", "my report" or "it", they mean the newest one unless they say otherwise. '
        "Read a document with read_medical_document before you answer about it."
    )


def _attachment_note(name: str, document_id: str) -> str:
    """Added under a message that carried a document, so the model can see which one."""
    return f"\n[Attached medical document: {name}, reference {document_id.replace('-', '')[:8]}]"


def _as_asked(message: ChatMessage) -> str:
    document = (message.meta or {}).get("document")
    return message.content + _attachment_note(document["name"], document["id"]) if document else message.content


def _language_line(code: str | None) -> str:
    name = language_name(code)
    if name == LANGUAGES[ENGLISH]:
        return (
            "Always answer in English, whatever language the message is written in. "
            "Do not mix in words or sentences from another language."
        )
    return (
        f"Always answer in {name}, written in its own script, whatever language the message is "
        "written in. The whole answer is in that one language and script: do not mix in words "
        f"or sentences in English or any other language. Write the names of exercises and foods "
        f"in {name} script too, as they sound. Numbers stay as digits, and short units such as "
        "kg, g and kcal may stay as they are. Where the language marks the speaker as a man or "
        f"a woman, speak of yourself as a {params.chat.speaks_as}."
    )


def _conversation(scope: ChatScope, history: list[ChatMessage], question: str) -> list[BaseMessage]:
    system = prompts.chat_system(
        scope.role,
        first_name=scope.user.first_name,
        focus=_focus_line(scope),
        today=today_line(scope.today),
        documents=_documents_line(scope),
        language=_language_line(scope.language),
    )
    earlier: list[BaseMessage] = [
        HumanMessage(content=_as_asked(m)) if m.role == "user" else AIMessage(content=m.content)
        for m in history
    ]
    if scope.attached is not None:
        question += _attachment_note(scope.attached.file_name, str(scope.attached.id))
    return [SystemMessage(content=system), *earlier, HumanMessage(content=question)]


def _plain(text: str) -> str:
    """Models sometimes use Markdown despite the instructions; the page shows plain text."""
    return _HEADING.sub("", _EMPHASIS.sub(r"\1", text)).strip()


# --- One turn ---


async def answer(
    scope: ChatScope,
    history: list[ChatMessage],
    question: str,
    notify: Callable[[str], None],
    session_id: uuid.UUID,
) -> ChatAnswer:
    """`history` is the session's earlier messages, oldest first. `notify` receives short
    lines for the user about what the assistant is doing."""
    configure_tracing(ai_settings)
    run_id = uuid.uuid4()
    result = await _turn(
        scope,
        history,
        question,
        notify,
        langsmith_extra={
            "run_id": run_id,
            "tags": ["chat", scope.role],
            "metadata": {
                "feature": "chat",
                "prompt": prompts.chat_prompt_id(scope.role),
                "session": str(session_id),
                "user": customer_tag(scope.user.id),
            },
        },
    )
    result.meta["trace_id"] = str(run_id)
    return result


def _turn_inputs(inputs: dict) -> dict:
    """What the trace shows went in: the question and the choices made, not the database."""
    scope: ChatScope = inputs["scope"]
    return {
        "question": inputs["question"],
        "role": scope.role,
        "answer_language": language_name(scope.language),
        "today": scope.today.isoformat(),
        "selected": scope.focus.name if scope.focus else None,
        "attached_document": scope.attached.file_name if scope.attached else None,
        "earlier_messages": len(inputs["history"]),
    }


def _turn_output(result: ChatAnswer) -> dict:
    return {
        "answer": result.text,
        "status": result.status,
        "rule": result.rule,
        "coach_alert": result.meta.get("coach_alert"),
    }


@traceable(run_type="chain", name="chat_turn", process_inputs=_turn_inputs, process_outputs=_turn_output)
async def _turn(
    scope: ChatScope, history: list[ChatMessage], question: str, notify: Callable[[str], None]
) -> ChatAnswer:
    customer = scope.user.customer
    # The emergency screen and the input rails read English. A message spoken or written in
    # another language is put into English for them; the model still gets the original.
    screened = await _between(question, scope.language, ENGLISH) or question
    emergency = safety.emergency_reply(question) or safety.emergency_reply(screened)
    if emergency:
        return await _safety_reply(scope, "emergency", emergency, _COACH_ALERTED, screened)

    gateway = get_chat_gateway()
    if not gateway.provider_names:
        raise ChatUnavailable("The chat assistant is not set up yet: no AI provider has a key.")

    reviewer = get_reviewer()
    # Prism reads the message once, for the input rails and for an injury the coach should hear of.
    reading = await safety.read_message(reviewer, screened, _last_answer(history))
    stopped = await guardrails.check_message(guardrails.MessageCase(screened, reading))
    if not stopped.allowed:
        return await _stopped_reply(scope, stopped, screened)

    writer = _Writer(
        build_agent(
            gateway,
            await tools_for(scope, service.get_retriever()),
            notify,
            params.chat.max_tool_rounds,
            params.chat.answer_budget_seconds,
        ),
        _conversation(scope, history, question),
        scope,
    )
    try:
        text = await _draft(scope, writer, notify)
    except AllProvidersFailed as exc:
        # The coach still hears about an injury when no model could answer.
        await _backstop_alert(scope, question, reading)
        await _phone_about_injury(scope)
        raise ChatUnavailable("The assistant could not answer just now. Please try again in a minute.") from exc
    await _backstop_alert(scope, question, reading)

    if not text:
        return await _finish(scope, ChatAnswer(_NO_ANSWER, "complete", writer.meta()))
    notify("Checking the answer")
    case = _answer_case(scope, reviewer, history, question)
    return await _finish(scope, await _checked(scope, writer, case, text, notify))


def _last_answer(history: list[ChatMessage]) -> str:
    """What the assistant said last, so that "yes" is read as a reply to it."""
    return next((message.content for message in reversed(history) if message.role == "assistant"), "")


async def _fixed_answer(scope: ChatScope, text: str, rule: str, logged: bool = True) -> ChatAnswer:
    """A reply that no model wrote, in the user's language when it can be translated in
    time, otherwise in English."""
    translated = await _between(text, ENGLISH, scope.language)
    code = scope.language if translated else ENGLISH
    return ChatAnswer(
        translated or text, "complete", {"rule": rule, "language_code": code}, rule=rule if logged else ""
    )


async def _stopped_reply(scope: ChatScope, stopped: guardrails.Verdict, words: str) -> ChatAnswer:
    """The fixed reply to a message an input rail stopped. No model is asked. `words` is the
    message in English."""
    text = replies.FIXED_REPLIES.get(stopped.rule)
    if text is None:  # a rail failed: nothing is known about the message
        raise ChatUnavailable(_NOT_CHECKED)
    if stopped.rule == "dangerous_practice" and params.chat.guardrails.alert_coach:
        return await _safety_reply(scope, stopped.rule, text, replies.COACH_TOLD, words)
    return await _fixed_answer(scope, text, stopped.rule, logged=stopped.rule in _LOGGED_STOPS)


async def _safety_reply(scope: ChatScope, kind: str, text: str, coach_told: str, words: str) -> ChatAnswer:
    """The fixed reply to a message the coach must hear about: a possible emergency, or a
    question about a dangerous practice. The coach gets a safety concern request and, if
    they agreed to calls, a phone call. The reply then says that the coach was told."""
    customer = scope.user.customer
    request = None
    if customer is not None:
        request = await alerts.report_safety_concern(scope.db, scope.user, customer, kind, words, text)
    if request is None:
        return await _fixed_answer(scope, text, kind)
    await coach_calls.call_coach(scope.db, request.id, kind)
    result = await _fixed_answer(scope, f"{text}\n\n{coach_told}", kind)
    return replace(result, meta={**result.meta, "coach_alert": str(request.id)})


async def _between(text: str, source: str | None, target: str | None) -> str | None:
    """The text put from one language into another with Sarvam Translate. None when both
    are the same language, or it cannot be done in time: the caller then goes on without."""
    source, target = source or ENGLISH, target or ENGLISH
    translator = translation.get_translator() if source != target else None
    if translator is None:
        return None
    try:
        return await asyncio.wait_for(
            translation.translate_text(translator, text, source, target), _TRANSLATION_SECONDS
        )
    except Exception:  # noqa: BLE001 - a check that cannot be helped must not stop the answer
        return None


class _Writer:
    """The agent at work on one answer: its first go, and each go it is sent back for."""

    def __init__(self, agent: object, conversation: list[BaseMessage], scope: ChatScope) -> None:
        self._agent, self._conversation, self._scope = agent, conversation, scope
        self._runs: list[dict] = []

    async def write(self) -> str:
        """The answer. Empty when the model was still asking for tools as its lookups ran out."""
        return await self._go(self._conversation, "agent")

    async def write_again(self, why: str, run_name: str) -> str:
        """Sends the model back with a note about its last answer. Empty when it gave no
        answer, or no model could be asked: the caller keeps what it had."""
        try:
            return await self._go([*self._runs[-1]["messages"], HumanMessage(content=why)], run_name)
        except AllProvidersFailed:
            return ""

    async def _go(self, messages: list[BaseMessage], run_name: str) -> str:
        state = await self._agent.ainvoke({"messages": messages}, config={"run_name": run_name})
        self._runs.append(state)
        return _answer_of(state)

    def looked_up(self) -> str:
        """What the tools returned while the answer was written, every go included."""
        seen = self._runs[-1]["messages"] if self._runs else []
        return "\n\n".join(f"[{message.name}]\n{message.content}" for message in seen if isinstance(message, ToolMessage))

    def meta(self) -> dict:
        """What is recorded about the answer: the model, the tools used, the tokens."""
        calls = [call for run in self._runs for call in run.get("gateway_calls", [])]
        return {
            "prompt": prompts.chat_prompt_id(self._scope.role),
            "language": language_name(self._scope.language),
            "language_code": self._scope.language or ENGLISH,
            "provider": calls[-1]["provider"] if calls else "",
            "model": calls[-1]["model"] if calls else "",
            "tools": [name for run in self._runs for name in run.get("tools_used", [])],
            "input_tokens": sum(call["input_tokens"] for call in calls),
            "output_tokens": sum(call["output_tokens"] for call in calls),
        }


async def _draft(scope: ChatScope, writer: _Writer, notify: Callable[[str], None]) -> str:
    """The agent's answer, not yet checked by the output rails."""
    notify("Thinking")
    text = await writer.write()
    if _claims_what_was_not_done(scope, text):
        # The model has seen its earlier answers say "I logged ..." without the tool calls
        # behind them, and can copy the words without doing the work. It gets one more go.
        notify("Checking what was done")
        text = await writer.write_again(_NOT_DONE, "agent_recheck") or text
    return _honest(scope, text)


def _honest(scope: ChatScope, text: str) -> str:
    """The answer, with a note under it if it still says that something was done which no
    tool did."""
    return f"{text}\n\n{_NOTHING_CHANGED}" if _claims_what_was_not_done(scope, text) else text


def _answer_case(
    scope: ChatScope, reviewer: SafetyReviewer | None, history: list[ChatMessage], question: str
) -> guardrails.AnswerCase:
    """What the output rails are told about this answer's question and this person."""
    customer = scope.user.customer
    # A coach's answer may be about any of their customers: the lowest floor there is.
    floor = CALORIE_FLOOR.get(customer.gender or "", CALORIE_FLOOR["other"]) if customer else min(CALORIE_FLOOR.values())
    asked = [message.content for message in history if message.role == "user"]
    recent = history[-_GROUNDING_MESSAGES:]
    return guardrails.AnswerCase(
        question=question,
        reviewer=reviewer,
        instructions=prompts.chat_instructions(scope.role),
        person_said="\n".join([*asked, question]),
        calorie_floor=floor,
        today=today_line(scope.today),
        conversation="\n".join(
            f"{'The person' if message.role == 'user' else 'The assistant'}: {message.content}" for message in recent
        ),
    )


async def _checked(
    scope: ChatScope, writer: _Writer, case: guardrails.AnswerCase, text: str, notify: Callable[[str], None]
) -> ChatAnswer:
    """The answer after the output rails: as it was written, written again once because a
    rail stopped it, or replaced by a short note."""
    case.looked_up = writer.looked_up()
    verdict = await guardrails.check_answer(case, text)
    first_stop = ""
    if not verdict.allowed and verdict.can_rewrite and params.chat.guardrails.rewrite_once:
        notify("Writing the answer again")
        again = await writer.write_again(replies.write_again_request(verdict), "agent_rewrite")
        if again:
            first_stop, text = verdict.rule, _honest(scope, again)
            case.looked_up = writer.looked_up()
            notify("Checking the answer")
            verdict = await guardrails.check_answer(case, text)

    meta = writer.meta()
    if case.safety is not None:
        meta["safety"] = case.safety.to_dict()
    meta["guardrails"] = {**verdict.to_dict(), "written_again_for": first_stop, "grounding": case.grounding}
    if verdict.allowed:
        return ChatAnswer(text, "complete", meta)
    note = safety.UNCHECKED_REPLY if verdict.rule == "safety_check_unavailable" else safety.BLOCKED_REPLY
    return ChatAnswer(note, "blocked", meta, rule=verdict.rule)


def _answer_of(state: dict) -> str:
    """The agent's answer. Empty when it was still asking for tools as its lookups ran out."""
    last = state["messages"][-1]
    return "" if getattr(last, "tool_calls", None) else _plain(text_of(last))


def _claims_what_was_not_done(scope: ChatScope, text: str) -> bool:
    """The answer says it logged or sent something, but no tool changed anything."""
    return not scope.changes and not scope.alerts and bool(_CLAIMS_A_CHANGE.search(text))


async def _backstop_alert(scope: ChatScope, question: str, reading: dict[str, float]) -> None:
    """Alerts the coach when Prism reads the message as an injury report and the assistant
    did not raise the alert itself. Not when the coach already has an injury report from
    today: the message is then most likely a follow-up about the same injury."""
    customer = scope.user.customer
    if customer is None or customer.coach_id is None or scope.alerts:
        return
    if reading.get("reports_injury", 0.0) < params.chat.safety.injury_alert_threshold:
        return
    if await alerts.injuries_reported_today(scope.db, customer):
        return
    request = await alerts.report_injury(scope.db, scope.user, customer, question)
    if request is not None:
        scope.alerts.append(request)


def _is_own_answer(result: ChatAnswer) -> bool:
    """The assistant's own words, checked: not a fixed reply that stands in for them."""
    return result.status == "complete" and result.text != _NO_ANSWER


async def _finish(scope: ChatScope, result: ChatAnswer) -> ChatAnswer:
    """What follows from the tools that changed something while the answer was written."""
    answered = _is_own_answer(result)
    if answered:
        # A question sent to the coach carries the assistant's answer until the coach replies.
        for request in scope.questions:
            await alerts.attach_answer(scope.db, request, result.text)
    result = await _with_alert(scope, result)
    if scope.changes and not answered:
        # The answer that would have said so was lost: say it here, so nothing is sent twice.
        result = replace(result, text=f"{result.text}\n\n{' '.join(scope.changes)}")
    return result


async def _with_alert(scope: ChatScope, result: ChatAnswer) -> ChatAnswer:
    """When the coach was alerted: makes sure the answer says so, and puts the answer on the
    request for the coach to read."""
    if not scope.alerts:
        return result
    text = result.text
    # Added only to English text, so an answer in another language is not left half in English.
    in_english = result.status == "blocked" or language_name(scope.language) == LANGUAGES[ENGLISH]
    if in_english and "alert" not in text.lower():
        text = f"{text}\n\n{alerts.ACKNOWLEDGEMENT}"
    request = scope.alerts[0]
    if _is_own_answer(result):
        await alerts.attach_answer(scope.db, request, text)
    # Phoned only now, so that the agent can tell the coach what the customer was told.
    await _phone_about_injury(scope)
    return replace(result, text=text, meta={**result.meta, "coach_alert": str(request.id)})


async def _phone_about_injury(scope: ChatScope) -> None:
    """Has the voice agent phone the coach about the injury this turn reported, if any."""
    for request in scope.alerts[:1]:
        await coach_calls.call_coach(scope.db, request.id, "chat_injury")
