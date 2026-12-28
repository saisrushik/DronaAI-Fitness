"""Workout plan: the LLM chooses and explains; code decides days, sets, reps and safety."""

import copy
from collections.abc import Sequence

from app.ai import prompts
from app.ai.catalog import ALL_EXERCISES, allowed_exercises
from app.ai.context import build_context
from app.ai.graphs.text import AI_NOTE, MAX_QUERIES, NO_MEDICAL_HISTORY, body_comment_errors, clip
from app.ai.graphs.workflow import PlanSpec
from app.ai.schemas import WorkoutDraft
from app.db.models import Customer
from app.services.calculator import safety_event
from app.services.plan_generator import (
    excluded_exercises,
    generate_workout_plan,
    injured_parts,
    medical_note,
    unsafe_exercises,
)

MIN_EXERCISES, MAX_EXERCISES = 3, 6


def _queries(customer: Customer, days: int) -> list[str]:
    context = build_context(customer)
    queries = [
        f"training programme for the goal {context.goal}, {context.experience} level, "
        f"{context.training_location}",
        f"weekly split for {days} training days at {context.training_location}",
    ]
    queries += [
        f"training around a {i.severity} {i.body_part.replace('_', ' ')} injury, {i.status}"
        for i in context.injuries
    ]
    queries += [f"training with {c.replace('_', ' ')} in safe mode" for c in context.medical_conditions]
    if context.stress_level == "high":
        queries.append("adjusting training and recovery under high stress")
    return queries[:6]


def _notes(customer: Customer, days: int, sets: int, reps: str) -> str:
    notes = [
        f"{days} training days a week, {sets} sets of {reps} reps per exercise for your "
        f"{customer.training_experience or 'intermediate'} level."
    ]
    if customer.stress_level == "high":
        notes.append("One set removed from every exercise because stress is high.")
    if (customer.training_location or "gym") == "home":
        notes.append("Home version: bodyweight and resistance band exercises only.")
    parts = [p for p in injured_parts(customer) if p != "other"]
    if parts:
        named = ", ".join(p.replace("_", " ") for p in parts)
        notes.append(f"No exercises in this plan load the injured areas on file ({named}).")
    notes.append(AI_NOTE)
    return " ".join(notes) + medical_note(customer)


def _safety(customer: Customer, baseline: dict) -> list[dict]:
    """The rule-based plan's safety events, with the injury event reworded for an AI plan."""
    events = [e for e in copy.deepcopy(baseline["safety"]) if e["rule"] != "injury_exclusion"]
    excluded = sorted(excluded_exercises(customer) & set(ALL_EXERCISES))
    if excluded:
        named = ", ".join(p.replace("_", " ") for p in injured_parts(customer))
        events.append(
            safety_event(
                "injury_exclusion",
                "blocked",
                f"Exercises that load the injured areas ({named}) were not offered to the AI: "
                f"{', '.join(excluded)}."[:900],
            )
        )
    return events


def workout_spec(
    customer: Customer, medical_history: str = "", history_queries: Sequence[str] = ()
) -> PlanSpec:
    """`medical_history` is the customer's medical history as text for the prompt, and
    `history_queries` are handbook searches that follow from it. Both may be empty."""
    baseline = generate_workout_plan(customer)
    slots = baseline["days"]
    first = slots[0]["exercises"][0]
    sets, reps = first["sets"], first["reps"]
    allowed = allowed_exercises(customer)
    allowed_set = set(allowed)
    context = build_context(customer).model_dump_json(indent=2)

    def messages(guidance: str, feedback: str) -> list:
        return prompts.render(
            "workout",
            context=context,
            medical_history=medical_history or NO_MEDICAL_HISTORY,
            days_per_week=len(slots),
            sets=sets,
            reps=reps,
            allowed="\n".join(f"- {name}" for name in allowed),
            guidance=guidance,
            feedback=feedback,
        )

    def validate(draft: WorkoutDraft) -> list[str]:
        errors = []
        if len(draft.days) != len(slots):
            errors.append(f"The plan must have exactly {len(slots)} training days, not {len(draft.days)}.")
        if not draft.overview.strip():
            errors.append("The overview is empty.")
        for number, day in enumerate(draft.days, start=1):
            names = [e.name.strip() for e in day.exercises]
            if not MIN_EXERCISES <= len(names) <= MAX_EXERCISES:
                errors.append(f"Day {number} must have {MIN_EXERCISES} to {MAX_EXERCISES} exercises.")
            if len(set(names)) != len(names):
                errors.append(f"Day {number} repeats an exercise.")
            errors += [
                f"Day {number} uses '{name}', which is not on the allowed list."
                for name in dict.fromkeys(names)
                if name not in allowed_set
            ]
            if not day.focus.strip() or not day.rationale.strip():
                errors.append(f"Day {number} needs a focus and a reason.")
        texts = [
            ("The overview", draft.overview),
            ("The warm-up", draft.warm_up),
            ("The cool-down", draft.cool_down),
            ("The progression", draft.progression),
        ]
        for number, day in enumerate(draft.days, start=1):
            cues = " ".join(e.note for e in day.exercises)
            texts.append((f"Day {number}", f"{day.focus} {day.rationale} {cues}"))
        return errors + body_comment_errors(texts)

    def build(draft: WorkoutDraft, sources: list[dict]) -> dict:
        days = [
            {
                "day": slot["day"],
                "focus": clip(day.focus, 80),
                "exercises": [
                    {"name": e.name.strip(), "sets": sets, "reps": reps, "note": clip(e.note, 200)}
                    for e in day.exercises
                ],
                "removed_for_safety": [],
                "rationale": clip(day.rationale, 500),
            }
            for slot, day in zip(slots, draft.days, strict=True)
        ]
        return {
            "goal": baseline["goal"],
            "days_per_week": baseline["days_per_week"],
            "experience": baseline["experience"],
            "location": baseline["location"],
            "days": days,
            "safety": _safety(customer, baseline),
            "notes": _notes(customer, len(slots), sets, reps),
            "generator": "ai",
            "rationale": clip(draft.overview, 900),
            "warm_up": clip(draft.warm_up, 600),
            "cool_down": clip(draft.cool_down, 600),
            "progression": clip(draft.progression, 700),
            "sources": sources,
        }

    def unsafe(content: dict) -> list[str]:
        names = [e["name"] for day in content["days"] for e in day["exercises"]]
        off_list = [n for n in dict.fromkeys(names) if n not in allowed_set]
        return list(dict.fromkeys(unsafe_exercises(content, customer) + off_list))

    return PlanSpec(
        kb="workout",
        schema=WorkoutDraft,
        queries=[*history_queries, *_queries(customer, len(slots))][:MAX_QUERIES],
        messages=messages,
        validate=validate,
        build=build,
        unsafe=unsafe,
        fallback=lambda: baseline,
    )
