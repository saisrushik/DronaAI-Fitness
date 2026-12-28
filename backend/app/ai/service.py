"""The only entry point the API uses for AI plans."""

import uuid
from collections.abc import Sequence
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
from app.db.models import Coach, Customer, MedicalDocument
from app.services import medical_history as history
from app.services.calculator import safety_event
from app.services.plan_generator import CONDITION_LABELS, injured_parts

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


# Handbook searches made for the conditions a medical document states.
_HISTORY_QUERIES = 2


@dataclass(frozen=True)
class HistoryRules:
    """What the medical history adds to the rules a workout plan is built by."""

    areas: list[str]  # body areas to protect that are not among the profile's injuries
    conditions: list[str]  # stated conditions that are not in the profile's health details


def _unique(documents: Sequence[MedicalDocument], field: str) -> list[str]:
    return list(dict.fromkeys(value for d in documents for value in d.analysis.get(field, [])))


def _planned_for(
    customer: Customer, plan_type: PlanType, documents: Sequence[MedicalDocument]
) -> tuple[Customer, HistoryRules]:
    """The customer a workout plan is built for: a copy, never saved, that also carries what
    the medical history says to protect. The model is told about the history as well, but
    it does not always follow it, so the exclusions are made by the same code that handles
    an injury in the profile. A diet plan is built for the customer as they are."""
    used = list(documents)[: params.documents.used_in_plans]
    areas = [a for a in _unique(used, "protect_areas") if a not in injured_parts(customer)]
    conditions = [c for c in _unique(used, "condition_codes") if c not in (customer.medical_conditions or [])]
    if plan_type != "workout" or not (areas or conditions):
        return customer, HistoryRules([], [])
    values = {column.key: getattr(customer, column.key) for column in Customer.__table__.columns}
    values["injuries"] = [
        *(customer.injuries or []),
        *({"body_part": area, "severity": "moderate", "recovery_status": "recovering"} for area in areas),
    ]
    values["medical_conditions"] = [*(customer.medical_conditions or []), *conditions]
    return Customer(**values), HistoryRules(areas, conditions)


def _history_event(used: int, rules: HistoryRules, written_by_ai: bool) -> dict:
    documents = f"{used} uploaded document{'s' if used != 1 else ''}"
    if written_by_ai:
        detail = (
            f"This draft was written with the customer's medical history in view ({documents}). "
            "Check it against the precautions on the customer's page before sending it."
        )
    else:
        detail = (
            f"The customer has a medical history ({documents}). The rule-based plan does not "
            "read it; check the plan against the precautions on the customer's page."
        )
    if rules.areas:
        named = ", ".join(area.replace("_", " ") for area in rules.areas)
        detail += f" Exercises that load these areas were left out because of it: {named}."
    if rules.conditions:
        named = ", ".join(CONDITION_LABELS[code] for code in rules.conditions)
        detail += (
            f" It states conditions that are not in the customer's health details ({named}), so "
            "the workout was drafted in safe mode. Ask the customer to add them to their profile."
        )
    return safety_event("medical_history", "warned", detail[:900])


def _spec_for(customer: Customer, plan_type: PlanType, documents: Sequence[MedicalDocument]) -> PlanSpec:
    used = list(documents)[: params.documents.used_in_plans]
    text = history.plan_text(used, plan_type)
    conditions = list(dict.fromkeys(c for d in used for c in d.analysis.get("conditions", [])))
    topic = "training with" if plan_type == "workout" else "nutrition with"
    queries = [f"{topic} {condition[:80]}" for condition in conditions[:_HISTORY_QUERIES]]
    spec = workout_spec if plan_type == "workout" else diet_spec
    return spec(customer, text, queries)


async def generate_ai_plan(
    customer: Customer,
    plan_type: PlanType,
    gateway: LLMGateway | None = None,
    retriever: Retriever | None = None,
    medical_documents: Sequence[MedicalDocument] = (),
) -> PlanResult:
    """Drafts a plan with AI. Always returns a safe plan: the rule-based one if the AI fails.

    `medical_documents` is the customer's medical history, newest first. Its summaries and
    precautions are given to the plan writer; the rule-based plan does not use them.
    """
    configure_tracing(ai_settings)
    gateway = gateway or get_gateway()
    retriever = retriever if retriever is not None else get_retriever()
    used = min(len(medical_documents), params.documents.used_in_plans)
    planned, rules = _planned_for(customer, plan_type, medical_documents)
    spec = _spec_for(planned, plan_type, medical_documents)
    run_id = uuid.uuid4()
    meta: dict = {
        "engine": "ai",
        "prompt": prompts.prompt_id(plan_type),
        "handbook_namespace": ai_settings.namespace(spec.kb),
        "trace_id": str(run_id),
        "medical_documents": used,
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
    if used:
        # Shown for the rule-based plan too: it follows the exclusions, not the history itself.
        content["safety"].append(_history_event(used, rules, generator != "rules"))
    if generator != "rules" and not meta["handbook_chunks"]:
        content["safety"].append(
            safety_event(
                "no_handbook_guidance",
                "warned",
                "This draft was written without handbook guidance. "
                f"{meta['retrieval_note']} Review it with extra care.".replace("  ", " "),
            )
        )
    return PlanResult(content=content, generator=generator, meta=meta)
