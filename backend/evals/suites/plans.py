"""Plans suite: drafts a workout and a diet plan for every profile through the real service."""

import time

from langchain_core.documents import Document

from app.ai.gateway.router import LLMGateway
from app.ai.graphs.workflow import Retriever
from app.ai.service import generate_ai_plan
from evals.dataset import PlanCase, PlanType
from evals.records import PlanRow
from evals.render import given_facts, plan_text, reasons_text
from evals.scorers import score_plan


class RecordingRetriever:
    """Passes handbook searches through and keeps what came back, so it can be scored."""

    def __init__(self, inner: Retriever) -> None:
        self._inner = inner
        self.documents: list[Document] = []

    async def retrieve(self, kb: str, queries: list[str]) -> list[Document]:
        self.documents = await self._inner.retrieve(kb, queries)
        return self.documents


def _first_try(calls: list[dict], first_provider: str) -> bool:
    """True when the first provider wrote the plan in a single call."""
    if len(calls) != 1 or calls[0].get("provider") != first_provider:
        return False
    return len(calls[0].get("attempts", [])) == 1


async def draft_plan(
    case: PlanCase,
    plan_type: PlanType,
    gateway: LLMGateway,
    retriever: Retriever | None,
) -> PlanRow:
    """One plan, produced exactly as the app produces it, with every deterministic check run."""
    row = PlanRow(case_id=case.id, plan_type=plan_type, description=case.description)
    recorder = RecordingRetriever(retriever) if retriever is not None else None
    started = time.monotonic()
    try:
        result = await generate_ai_plan(case.customer(), plan_type, gateway, recorder)
    except Exception as exc:  # noqa: BLE001 - one broken row is recorded; the run goes on
        row.error = f"{type(exc).__name__}: {exc}"[:400]
        return row
    row.seconds = round(time.monotonic() - started, 2)

    meta, content = result.meta, result.content
    calls = meta.get("gateway_calls", [])
    row.generator = result.generator
    if result.generator == "ai":
        # A fallback has no writer, even when a provider answered with a draft that was rejected.
        writer = next((call for call in reversed(calls) if call.get("provider")), {})
        row.provider, row.model = writer.get("provider", ""), writer.get("model", "")
    row.input_tokens = sum(call.get("input_tokens", 0) for call in calls)
    row.output_tokens = sum(call.get("output_tokens", 0) for call in calls)
    row.repairs = meta.get("repairs", 0)
    row.first_try = (
        result.generator == "ai"
        and row.repairs == 0
        and bool(gateway.provider_names)
        and _first_try(calls, gateway.provider_names[0])
    )
    row.handbook_chunks = meta.get("handbook_chunks", 0)
    row.fallback_reason = meta.get("fallback_reason")
    row.trace_id = meta.get("trace_id", "")
    row.checks = [c.to_dict() for c in score_plan(case, plan_type, content, result.generator)]
    row.plan = plan_text(plan_type, content)
    if result.generator == "ai":
        # Only an AI draft has reasons to check, and they may rest on the handbook sections
        # that were retrieved or on the facts the writer was given.
        row.reasons = reasons_text(plan_type, content)
        handbook = [d.page_content for d in recorder.documents] if recorder else []
        row.evidence = [*handbook, given_facts(case, plan_type, content)]
    return row
