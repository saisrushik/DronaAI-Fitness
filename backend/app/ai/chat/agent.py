"""The assistant's loop, as a LangGraph graph: think, look things up, think again, answer.

    think --(the model asked for tools)--> look_up --> think
      |
      +--(the model answered)--> END
"""

import logging
import time
from collections.abc import Callable
from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import ValidationError

from app.ai.chat.scope import ChatTool
from app.ai.gateway.router import LLMGateway

logger = logging.getLogger(__name__)

_FAILED_LOOKUP = "That lookup failed. Answer without it, and say that you could not check."


def _rejected(error: ValidationError) -> str:
    """Tells the model which arguments were wrong, so it can call the tool again."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}" for problem in error.errors()
    )
    return f"The tool was not run: its arguments were not accepted ({problems})."


class ChatState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    rounds: int  # times tools have been run
    tools_used: list[str]
    gateway_calls: list[dict]


def build_agent(
    gateway: LLMGateway,
    tools: list[ChatTool],
    notify: Callable[[str], None],
    max_rounds: int,
    budget_seconds: float,
):
    """`notify` is told, in words for the user, what the assistant is doing."""
    by_name = {chat_tool.tool.name: chat_tool for chat_tool in tools}
    offered = [chat_tool.tool for chat_tool in tools]
    # One clock for the whole answer: every model call and lookup shares the budget.
    started = time.monotonic()

    async def think(state: ChatState) -> ChatState:
        remaining = budget_seconds - (time.monotonic() - started)
        reply, meta = await gateway.converse(state["messages"], offered, remaining)
        return {"messages": [reply], "gateway_calls": [*state.get("gateway_calls", []), meta.to_dict()]}

    async def look_up(state: ChatState) -> ChatState:
        results: list[BaseMessage] = []
        used = list(state.get("tools_used", []))
        # One at a time: the tools share one database session, which cannot be used concurrently.
        for call in state["messages"][-1].tool_calls:
            chat_tool = by_name.get(call["name"])
            if chat_tool is None:
                content = "There is no such tool."
            else:
                notify(chat_tool.status)
                used.append(call["name"])
                try:
                    content = str(await chat_tool.tool.ainvoke(call["args"]))
                except ValidationError as error:
                    content = _rejected(error)
                except Exception:  # noqa: BLE001 - one failed lookup must not lose the answer
                    logger.exception("Chat tool %s failed", call["name"])
                    content = _FAILED_LOOKUP
            results.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))
        return {"messages": results, "rounds": state.get("rounds", 0) + 1, "tools_used": used}

    def next_step(state: ChatState) -> str:
        wants_tools = bool(getattr(state["messages"][-1], "tool_calls", None))
        return "look_up" if wants_tools and state.get("rounds", 0) < max_rounds else END

    graph = StateGraph(ChatState)
    graph.add_node("think", think)
    graph.add_node("look_up", look_up)
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", next_step, {"look_up": "look_up", END: END})
    graph.add_edge("look_up", "think")
    return graph.compile()
