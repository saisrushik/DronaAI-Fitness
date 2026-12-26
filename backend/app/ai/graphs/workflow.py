"""The plan workflow shared by workout and diet plans (LangGraph).

    retrieve -> generate -> validate -> (done)
                   ^           |
                   +-- repair -+      (once)

The workflow ends with a draft that passed the checks, or with the reason it gave up.
`finish` then turns that into a plan, falling back to the rule-based plan when needed.

The workflow is traced, so its state holds only what may leave the app: handbook text, the
model's draft and error messages. The finished plan is built outside it, because a plan can
quote the customer's own words (a restriction the app could not recognise).
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

from langchain_core.documents import Document
from langchain_core.messages import BaseMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app.ai.gateway.errors import AllProvidersFailed
from app.ai.gateway.router import LLMGateway
from app.ai.params import params

logger = logging.getLogger(__name__)


class Retriever(Protocol):
    async def retrieve(self, kb: str, queries: list[str]) -> list[Document]: ...


@dataclass
class PlanSpec:
    """Everything that differs between a workout plan and a diet plan."""

    kb: str
    schema: type[BaseModel]
    queries: list[str]
    messages: Callable[[str, str], list[BaseMessage]]  # (guidance, feedback) -> prompt
    validate: Callable[[Any], list[str]]  # draft -> problems
    build: Callable[[Any, list[dict]], dict]  # (draft, sources) -> plan content
    unsafe: Callable[[dict], list[str]]  # built plan -> unsafe exercise or food names
    fallback: Callable[[], dict]  # the rule-based plan


class PlanState(TypedDict, total=False):
    guidance: list[Document]
    retrieval_note: str
    draft: Any
    errors: list[str]
    repairs: int
    gateway_calls: list[dict]
    failure: str


def _sources(documents: list[Document]) -> list[dict]:
    return [
        {
            "id": d.metadata.get("id", ""),
            "handbook": d.metadata.get("kb", ""),
            "chapter": d.metadata.get("chapter"),
            "section": d.metadata.get("heading", ""),
        }
        for d in documents
    ]


def _guidance_text(documents: list[Document]) -> str:
    if not documents:
        return "(No handbook guidance is available. Rely on the rules above.)"
    limit = params.retrieval.max_chunk_chars
    return "\n\n".join(
        f"[{i}] {d.metadata.get('heading', '')}\n{d.page_content[:limit]}"
        for i, d in enumerate(documents, start=1)
    )


def _feedback_text(errors: list[str]) -> str:
    if not errors:
        return ""
    problems = "\n".join(f"- {e}" for e in errors[:12])
    return f"Your previous draft was rejected for these reasons. Fix every one:\n{problems}"


def build_workflow(
    spec: PlanSpec,
    gateway: LLMGateway,
    retriever: Retriever | None,
    retrieval_timeout_seconds: float = params.retrieval.timeout_seconds,
):
    # One clock for the whole request: handbook search, the draft and its repair share it.
    started = time.monotonic()

    async def retrieve(state: PlanState) -> PlanState:
        if retriever is None:
            return {"guidance": [], "retrieval_note": "Handbook search is not configured."}
        try:
            documents = await asyncio.wait_for(
                retriever.retrieve(spec.kb, spec.queries), retrieval_timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - a search outage must not stop plan generation
            logger.warning("Handbook search failed: %s", type(exc).__name__)
            return {"guidance": [], "retrieval_note": "Handbook search was unavailable."}
        note = "" if documents else "No approved handbook sections matched."
        return {"guidance": documents, "retrieval_note": note}

    async def generate(state: PlanState) -> PlanState:
        messages = spec.messages(
            _guidance_text(state.get("guidance", [])), _feedback_text(state.get("errors", []))
        )
        calls = list(state.get("gateway_calls", []))
        remaining = max(0.0, gateway.budget_seconds - (time.monotonic() - started))
        try:
            draft, meta = await gateway.generate(messages, spec.schema, budget_seconds=remaining)
        except AllProvidersFailed as exc:
            calls.append({"provider": "", "attempts": [vars(a) for a in exc.attempts]})
            return {"gateway_calls": calls, "failure": "No AI provider could answer."}
        calls.append(meta.to_dict())
        return {"draft": draft, "gateway_calls": calls}

    async def validate(state: PlanState) -> PlanState:
        return {"errors": spec.validate(state["draft"])}

    async def repair(state: PlanState) -> PlanState:
        return {"repairs": state.get("repairs", 0) + 1}

    async def give_up(state: PlanState) -> PlanState:
        problems = "; ".join(state.get("errors", [])[:3])
        return {"failure": f"The AI draft did not pass the checks: {problems}"}

    def after_generate(state: PlanState) -> str:
        return END if state.get("failure") else "validate"

    def after_validate(state: PlanState) -> str:
        if not state.get("errors"):
            return END
        return "repair" if state.get("repairs", 0) < params.plans.max_repairs else "give_up"

    graph = StateGraph(PlanState)
    nodes: dict[str, Callable[[PlanState], Awaitable[PlanState]]] = {
        "retrieve": retrieve,
        "generate": generate,
        "validate": validate,
        "repair": repair,
        "give_up": give_up,
    }
    for name, node in nodes.items():
        graph.add_node(name, node)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "generate")
    graph.add_conditional_edges("generate", after_generate, ["validate", END])
    graph.add_conditional_edges("validate", after_validate, ["repair", "give_up", END])
    graph.add_edge("repair", "generate")
    graph.add_edge("give_up", END)
    return graph.compile()


def finish(spec: PlanSpec, state: PlanState) -> tuple[dict, str, str | None]:
    """The plan to save: (content, "ai" or "rules", why the AI draft was not used).

    Runs outside the traced workflow. The last safety check happens here, on the finished plan.
    """
    failure = state.get("failure")
    if not failure and state.get("draft") is not None:
        content = spec.build(state["draft"], _sources(state.get("guidance", [])))
        unsafe = spec.unsafe(content)
        if not unsafe:
            return content, "ai", None
        failure = f"The AI draft contained unsafe items: {', '.join(unsafe)}."
    return spec.fallback(), "rules", failure or "The AI draft could not be used."
