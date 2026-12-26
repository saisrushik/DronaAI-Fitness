"""The only entry point the API uses for AI plans."""

import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from app.ai import prompts
from app.ai.config import ai_settings
from app.ai.gateway.providers import build_providers
from app.ai.gateway.router import LLMGateway
from app.ai.graphs.diet import diet_spec
from app.ai.graphs.workflow import PlanSpec, PlanState, Retriever, build_workflow, finish
from app.ai.graphs.workout import workout_spec
from app.ai.params import params
from app.ai.tracing import configure_tracing, customer_tag
from app.db.models import Coach, Customer
from app.services.calculator import safety_event

PlanType = Literal["workout", "diet"]


@dataclass
class PlanResult:
    content: dict
    generator: str  # "ai", or "rules" when the AI draft could not be used
    meta: dict  # stored on the plan as generation_meta


def ai_unavailable_reason(coach: Coach) -> str | None:
    """Why this coach can't generate plans right now, or None if they can."""
    if not ai_settings.AI_ENABLED:
        return "Plan generation is switched off."
    pilots = ai_settings.pilot_coach_ids
    if pilots and str(coach.id) not in pilots:
        return "Plan generation is not enabled for your account yet."
    return None


@lru_cache
def get_gateway() -> LLMGateway:
    """One gateway for the process, so circuit breakers remember failing providers."""
    return LLMGateway(build_providers(ai_settings), secrets=ai_settings.secret_values())


@lru_cache
def get_retriever() -> Retriever | None:
    from app.rag.retriever import build_retriever

    return build_retriever(ai_settings)


def _spec_for(customer: Customer, plan_type: PlanType) -> PlanSpec:
    return workout_spec(customer) if plan_type == "workout" else diet_spec(customer)


async def generate_ai_plan(
    customer: Customer,
    plan_type: PlanType,
    gateway: LLMGateway | None = None,
    retriever: Retriever | None = None,
) -> PlanResult:
    """Drafts a plan with AI. Always returns a safe plan: the rule-based one if the AI fails."""
    configure_tracing(ai_settings)
    gateway = gateway or get_gateway()
    retriever = retriever if retriever is not None else get_retriever()
    spec = _spec_for(customer, plan_type)
    run_id = uuid.uuid4()
    meta: dict = {
        "engine": "ai",
        "prompt": prompts.prompt_id(plan_type),
        "handbook_namespace": ai_settings.namespace(spec.kb),
        "trace_id": str(run_id),
    }

    state: PlanState
    if not gateway.provider_names:
        state = {"failure": "No AI provider is configured."}
    else:
        workflow = build_workflow(spec, gateway, retriever, params.retrieval.timeout_seconds)
        state = await workflow.ainvoke(
            {},
            config={
                "run_id": run_id,
                "run_name": f"{plan_type}_plan",
                "tags": ["plan", plan_type],
                "metadata": {
                    "feature": plan_type,
                    "prompt": meta["prompt"],
                    "handbook_namespace": meta["handbook_namespace"],
                    "customer": customer_tag(customer.id),
                },
            },
        )

    # The plan itself is built here, outside the traced workflow (see workflow.py).
    content, generator, fallback_reason = finish(spec, state)
    meta.update(
        generator=generator,
        handbook_chunks=len(state.get("guidance", [])),
        retrieval_note=state.get("retrieval_note", ""),
        repairs=state.get("repairs", 0),
        gateway_calls=state.get("gateway_calls", []),
        fallback_reason=fallback_reason,
    )
    if generator == "rules":
        content = {**content, "safety": [*content["safety"]]}
        content["safety"].append(
            safety_event(
                "ai_fallback",
                "adjusted",
                f"The AI draft was not used. {meta['fallback_reason']} "
                "The rule-based plan is shown instead."[:900],
            )
        )
    elif not meta["handbook_chunks"]:
        content["safety"].append(
            safety_event(
                "no_handbook_guidance",
                "warned",
                "This draft was written without handbook guidance. "
                f"{meta['retrieval_note']} Review it with extra care.".replace("  ", " "),
            )
        )
    return PlanResult(content=content, generator=generator, meta=meta)
