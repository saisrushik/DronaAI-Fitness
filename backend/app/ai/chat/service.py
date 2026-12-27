"""Answers one chat message. The only entry point the API uses for the chat assistant.

    emergency screen -> agent (looks facts up with tools) -> Prism safety check -> answer

The answer is returned whole. The API sends it to the browser in pieces only after it has
passed the check, so nothing unchecked is ever shown.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.ai import prompts, service
from app.ai.chat import safety
from app.ai.chat.agent import build_agent
from app.ai.chat.tools import ChatScope, tools_for
from app.ai.config import ai_settings
from app.ai.gateway.errors import AllProvidersFailed
from app.ai.gateway.providers import build_providers
from app.ai.gateway.router import LLMGateway, text_of
from app.ai.params import params
from app.ai.prism import SafetyReviewer, build_reviewer
from app.ai.tracing import configure_tracing, customer_tag
from app.db.models import ChatMessage

_NO_ANSWER = "I could not finish looking that up. Please ask again, perhaps in a simpler way."
# **bold**, *italic* and # headings. A lone asterisk, as in "3 * 12", is left alone.
_EMPHASIS = re.compile(r"(?<![\w*])\*{1,2}([^*\n]+?)\*{1,2}(?![\w*])")
_HEADING = re.compile(r"^#{1,6}\s+", re.MULTILINE)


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


def _focus_line(scope: ChatScope) -> str:
    if scope.role == "coach":
        if scope.focus is None:
            return (
                "No customer is selected. If the coach asks about one customer's profile, plans "
                "or progress, ask them to type @ and choose that customer."
            )
        return (
            f"The coach has selected their customer {scope.focus.name}. Questions are about "
            "that customer unless the coach says otherwise. Use the get_customer tools."
        )
    if scope.focus is not None:
        return (
            f"They have mentioned their coach, {scope.focus.name}. "
            "Use get_my_coach for facts about the coach."
        )
    return ""


def _conversation(scope: ChatScope, history: list[ChatMessage], question: str) -> list[BaseMessage]:
    system = prompts.chat_system(scope.role, first_name=scope.user.first_name, focus=_focus_line(scope))
    earlier: list[BaseMessage] = [
        HumanMessage(content=m.content) if m.role == "user" else AIMessage(content=m.content)
        for m in history
    ]
    return [SystemMessage(content=system), *earlier, HumanMessage(content=question)]


def _plain(text: str) -> str:
    """Models sometimes use Markdown despite the instructions; the page shows plain text."""
    return _HEADING.sub("", _EMPHASIS.sub(r"\1", text)).strip()


async def answer(
    scope: ChatScope,
    history: list[ChatMessage],
    question: str,
    notify: Callable[[str], None],
    session_id: uuid.UUID,
) -> ChatAnswer:
    """`history` is the session's earlier messages, oldest first. `notify` receives short
    lines for the user about what the assistant is doing."""
    emergency = safety.emergency_reply(question)
    if emergency:
        return ChatAnswer(emergency, "complete", {"rule": "emergency"}, rule="emergency")

    gateway = get_chat_gateway()
    if not gateway.provider_names:
        raise ChatUnavailable("The chat assistant is not set up yet: no AI provider has a key.")

    configure_tracing(ai_settings)
    tools = await tools_for(scope, service.get_retriever())
    agent = build_agent(
        gateway, tools, notify, params.chat.max_tool_rounds, params.chat.answer_budget_seconds
    )
    run_id = uuid.uuid4()
    prompt_id = prompts.chat_prompt_id(scope.role)
    notify("Thinking")
    try:
        state = await agent.ainvoke(
            {"messages": _conversation(scope, history, question)},
            config={
                "run_id": run_id,
                "run_name": "chat_turn",
                "tags": ["chat", scope.role],
                "metadata": {
                    "feature": "chat",
                    "prompt": prompt_id,
                    "session": str(session_id),
                    "user": customer_tag(scope.user.id),
                },
            },
        )
    except AllProvidersFailed as exc:
        raise ChatUnavailable(
            "The assistant could not answer just now. Please try again in a minute."
        ) from exc

    last = state["messages"][-1]
    # Empty when the model was still asking for tools as its lookups ran out.
    text = "" if getattr(last, "tool_calls", None) else _plain(text_of(last))
    calls = state.get("gateway_calls", [])
    meta = {
        "prompt": prompt_id,
        "trace_id": str(run_id),
        "provider": calls[-1]["provider"] if calls else "",
        "model": calls[-1]["model"] if calls else "",
        "tools": state.get("tools_used", []),
        "input_tokens": sum(call["input_tokens"] for call in calls),
        "output_tokens": sum(call["output_tokens"] for call in calls),
    }
    if not text:
        return ChatAnswer(_NO_ANSWER, "complete", meta)

    notify("Checking the answer")
    verdict = await safety.check_answer(get_reviewer(), question, text)
    meta["safety"] = verdict.to_dict()
    if verdict.allowed:
        return ChatAnswer(text, "complete", meta)
    if not verdict.checked:
        return ChatAnswer(safety.UNCHECKED_REPLY, "blocked", meta, rule="safety_check_unavailable")
    return ChatAnswer(safety.BLOCKED_REPLY, "blocked", meta, rule=verdict.flagged[0])
