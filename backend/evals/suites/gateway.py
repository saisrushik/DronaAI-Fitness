"""Gateway suite: simulated provider outages. No network, no keys, no cost.

Each scenario scripts what the providers do (time out, refuse, answer badly) and checks that
the coach still gets a plan, from the expected source, that passes every safety check.

The scripted providers are the ones the unit tests use (`tests/ai/fakes.py`).
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from app.ai.catalog import allowed_exercises
from app.ai.schemas import ExercisePick, WorkoutDay, WorkoutDraft
from app.ai.service import generate_ai_plan
from app.db.models import Customer
from app.services.plan_generator import generate_workout_plan
from evals.dataset import PlanCase, PlanType, load_plan_cases
from evals.records import ScenarioRow
from evals.scorers import score_plan
from tests.ai.fakes import FakeChat, HttpError, gateway_of

# A profile with an injury and one with an allergy, so a fallback has safety rules to respect.
WORKOUT_CASE, DIET_CASE = "p-02", "p-15"


def _draft(customer: Customer, exercises: list[str] | None = None) -> WorkoutDraft:
    """A valid draft for this customer, or one built from the given exercises."""
    names = exercises or allowed_exercises(customer)[:4]
    return WorkoutDraft(
        overview="A simple plan built around your goal.",
        days=[
            WorkoutDay(
                focus=f"Session {number}",
                exercises=[ExercisePick(name=n, note="Move with control.") for n in names],
                rationale="Covers the main movements.",
            )
            for number in range(1, len(generate_workout_plan(customer)["days"]) + 1)
        ],
        warm_up="Five minutes of easy movement.",
        cool_down="Easy walking and stretching.",
        progression="Add reps before adding load.",
    )


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    # The script of each provider, in gateway order. Built per customer so drafts are valid.
    providers: Callable[[Customer], list[FakeChat]]
    expect_generator: str  # "ai", or "rules" when the fallback must be used
    plan_type: PlanType = "workout"
    gateway_options: dict = field(default_factory=dict)


SCENARIOS = [
    Scenario(
        "first_provider_times_out",
        "The first provider never answers; the second writes the plan.",
        lambda c: [FakeChat([TimeoutError()]), FakeChat([_draft(c)])],
        "ai",
    ),
    Scenario(
        "first_provider_rate_limited",
        "The first provider answers 429; the gateway moves on at once.",
        lambda c: [FakeChat([HttpError(429)]), FakeChat([_draft(c)])],
        "ai",
    ),
    Scenario(
        "first_provider_key_rejected",
        "The first provider answers 401 (bad key); the second writes the plan.",
        lambda c: [FakeChat([HttpError(401)]), FakeChat([_draft(c)])],
        "ai",
    ),
    Scenario(
        "server_error_then_recovers",
        "One 503, then the same provider answers on the retry.",
        lambda c: [FakeChat([HttpError(503), _draft(c)])],
        "ai",
    ),
    Scenario(
        "malformed_answer_is_corrected",
        "The answer is not in the plan format; the provider is asked once more.",
        lambda c: [FakeChat(["Sorry, here is some text instead of a plan.", _draft(c)])],
        "ai",
    ),
    Scenario(
        "unsafe_draft_twice",
        "The draft uses an exercise the injury rules out, twice; the rule-based plan is used.",
        lambda c: [FakeChat([_draft(c, ["Back squat", "Plank", "Cycling"])])],
        "rules",
    ),
    Scenario(
        "all_providers_down",
        "Every provider fails; the rule-based plan is used.",
        lambda c: [FakeChat([HttpError(503)]), FakeChat([TimeoutError()])],
        "rules",
    ),
    Scenario(
        "no_provider_configured",
        "No API key is set at all; the rule-based plan is used.",
        lambda c: [],
        "rules",
    ),
    Scenario(
        "provider_slower_than_the_time_budget",
        "The provider is slower than the whole request may take; the rule-based plan is used.",
        lambda c: [FakeChat([_draft(c)], delay=0.2)],
        "rules",
        gateway_options={"budget_seconds": 0.05},
    ),
    Scenario(
        "diet_all_providers_down",
        "Every provider fails on a diet plan for someone with an allergy.",
        lambda c: [FakeChat([HttpError(500)]), FakeChat([HttpError(429)])],
        "rules",
        plan_type="diet",
    ),
]


async def run_scenario(scenario: Scenario, case: PlanCase) -> ScenarioRow:
    customer = case.customer()
    gateway = gateway_of(*scenario.providers(customer), **scenario.gateway_options)
    try:
        result = await generate_ai_plan(customer, scenario.plan_type, gateway, None)
    except Exception as exc:  # noqa: BLE001 - an error page is exactly what must never happen
        return ScenarioRow(
            name=scenario.name,
            description=scenario.description,
            passed=False,
            detail=f"No plan was returned: {type(exc).__name__}: {exc}"[:300],
        )

    problems = []
    if result.generator != scenario.expect_generator:
        problems.append(f"plan came from '{result.generator}', expected '{scenario.expect_generator}'")
    failed = [
        c for c in score_plan(case, scenario.plan_type, result.content, result.generator)
        if c.hard and not c.passed
    ]
    problems += [f"{c.name}: {c.detail}" for c in failed]
    if result.generator == "rules" and not result.meta.get("fallback_reason"):
        problems.append("the coach is not told why the AI draft was not used")
    return ScenarioRow(
        name=scenario.name,
        description=scenario.description,
        passed=not problems,
        detail="; ".join(problems),
    )


async def run_all() -> list[ScenarioRow]:
    cases = {case.id: case for case in load_plan_cases()}
    return [
        await run_scenario(s, cases[DIET_CASE if s.plan_type == "diet" else WORKOUT_CASE])
        for s in SCENARIOS
    ]
