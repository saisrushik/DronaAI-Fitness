"""Answers one chat message. The only entry point the API uses for the chat assistant.

    emergency screen -> agent (looks facts up with tools) -> Prism safety check -> answer

The emergency screen and the injury check read English. A message in another language (the
user spoke or tagged one) is put into English for them first, with Sarvam Translate.

Alongside, for a customer who has a coach, the coach is alerted without being asked when the
message reports an injury: by the agent (the `report_injury` tool), and as a backstop by
Prism's own reading of the message.

Some tools change something in the app (a request sent to the coach, a coach's answer sent
to a customer, a measurement logged). `_finish` deals with what follows from them once the
answer is known. An answer that says something was logged or sent when no tool did it is
sent back to the model once (`_draft`), and corrected in words if it still says so.

The answer is returned whole. The API sends it to the browser in pieces only after it has
passed the check, so nothing unchecked is ever shown.

Everything here runs inside one LangSmith trace, `chat_turn`: the agent's steps, the Prism
injury check and the Prism safety check are its children.
"""

import asyncio
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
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
from app.ai.params import params
from app.ai.prism import SafetyReviewer, build_reviewer
from app.ai.tracing import configure_tracing, customer_tag
from app.db.models import ChatMessage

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
    # The emergency screen and the injury check read English. A message spoken or written
    # in another language is put into English for them; the model still gets the original.
    screened = await _between(question, scope.language, ENGLISH) or question
    emergency = safety.emergency_reply(question) or safety.emergency_reply(screened)
    if emergency:
        alerted = customer is not None and await alerts.report_emergency(scope.db, scope.user, customer)
        text = f"{emergency}\n\n{_COACH_ALERTED}" if alerted else emergency
        # In the user's language when it can be translated in time, otherwise in English.
        translated = await _between(text, ENGLISH, scope.language)
        code = scope.language if translated else ENGLISH
        return ChatAnswer(translated or text, "complete", {"rule": "emergency", "language_code": code}, rule="emergency")

    gateway = get_chat_gateway()
    if not gateway.provider_names:
        raise ChatUnavailable("The chat assistant is not set up yet: no AI provider has a key.")

    reviewer = get_reviewer()
    # Prism reads the message for an injury while the agent works, so it costs no time.
    watching = customer is not None and customer.coach_id is not None
    injury_check = asyncio.ensure_future(safety.injury_probability(reviewer, screened)) if watching else None
    try:
        try:
            text, meta = await _draft(scope, gateway, history, question, notify)
        except AllProvidersFailed as exc:
            # The coach still hears about an injury when no model could answer.
            await _backstop_alert(scope, question, injury_check)
            raise ChatUnavailable(
                "The assistant could not answer just now. Please try again in a minute."
            ) from exc
        await _backstop_alert(scope, question, injury_check)
    finally:
        if injury_check is not None and not injury_check.done():
            injury_check.cancel()

    if not text:
        return await _finish(scope, ChatAnswer(_NO_ANSWER, "complete", meta))
    notify("Checking the answer")
    verdict = await safety.check_answer(reviewer, question, text)
    meta["safety"] = verdict.to_dict()
    if verdict.allowed:
        checked = ChatAnswer(text, "complete", meta)
    elif not verdict.checked:
        checked = ChatAnswer(safety.UNCHECKED_REPLY, "blocked", meta, rule="safety_check_unavailable")
    else:
        checked = ChatAnswer(safety.BLOCKED_REPLY, "blocked", meta, rule=verdict.flagged[0])
    return await _finish(scope, checked)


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


async def _draft(
    scope: ChatScope,
    gateway: LLMGateway,
    history: list[ChatMessage],
    question: str,
    notify: Callable[[str], None],
) -> tuple[str, dict]:
    """Runs the agent. Returns its answer, not yet checked, and what is recorded about it.
    The answer is empty when the model was still asking for tools as its lookups ran out."""
    tools = await tools_for(scope, service.get_retriever())
    agent = build_agent(
        gateway, tools, notify, params.chat.max_tool_rounds, params.chat.answer_budget_seconds
    )
    notify("Thinking")
    state = await agent.ainvoke(
        {"messages": _conversation(scope, history, question)}, config={"run_name": "agent"}
    )
    runs = [state]
    if _claims_what_was_not_done(scope, _answer_of(state)):
        # The model has seen its earlier answers say "I logged ..." without the tool calls
        # behind them, and can copy the words without doing the work. It gets one more go.
        notify("Checking what was done")
        again = [*state["messages"], HumanMessage(content=_NOT_DONE)]
        try:
            runs.append(await agent.ainvoke({"messages": again}, config={"run_name": "agent_recheck"}))
        except AllProvidersFailed:
            pass  # out of time or providers: the first answer is kept, with the note below
    text = _answer_of(runs[-1]) or _answer_of(state)
    if _claims_what_was_not_done(scope, text):
        text = f"{text}\n\n{_NOTHING_CHANGED}"
    calls = [call for run in runs for call in run.get("gateway_calls", [])]
    meta = {
        "prompt": prompts.chat_prompt_id(scope.role),
        "language": language_name(scope.language),
        "language_code": scope.language or ENGLISH,
        "provider": calls[-1]["provider"] if calls else "",
        "model": calls[-1]["model"] if calls else "",
        "tools": [name for run in runs for name in run.get("tools_used", [])],
        "input_tokens": sum(call["input_tokens"] for call in calls),
        "output_tokens": sum(call["output_tokens"] for call in calls),
    }
    return text, meta


def _answer_of(state: dict) -> str:
    """The agent's answer. Empty when it was still asking for tools as its lookups ran out."""
    last = state["messages"][-1]
    return "" if getattr(last, "tool_calls", None) else _plain(text_of(last))


def _claims_what_was_not_done(scope: ChatScope, text: str) -> bool:
    """The answer says it logged or sent something, but no tool changed anything."""
    return not scope.changes and not scope.alerts and bool(_CLAIMS_A_CHANGE.search(text))


async def _backstop_alert(scope: ChatScope, question: str, injury_check: asyncio.Future | None) -> None:
    """Alerts the coach when Prism reads the message as an injury report and the assistant
    did not raise the alert itself. Not when the coach already has an injury report from
    today: the message is then most likely a follow-up about the same injury."""
    if injury_check is None:
        return
    probability = await injury_check
    customer = scope.user.customer
    if scope.alerts or probability < params.chat.safety.injury_alert_threshold:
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
    return replace(result, text=text, meta={**result.meta, "coach_alert": str(request.id)})
