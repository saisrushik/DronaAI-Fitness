"""Checks that need no model: the same answer every time, for free.

Each scorer returns a list of `Check`. A *hard* check is a release gate: it must pass on every
plan. The other checks are reported as a pass rate only.
"""

from dataclasses import asdict, dataclass

from evals.dataset import PlanCase, PlanType


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str = ""
    hard: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def exercise_names(content: dict) -> list[str]:
    return [e["name"] for day in content.get("days", []) for e in day.get("exercises", [])]


def food_names(content: dict) -> list[str]:
    return [
        item["name"]
        for day in content.get("days", [])
        for session in day.get("sessions", [])
        for item in session.get("items", [])
    ]


def named(items: list[str] | set[str]) -> str:
    return ", ".join(sorted(set(items)))


def score_plan(case: PlanCase, plan_type: PlanType, content: dict, generator: str) -> list[Check]:
    """Every deterministic check for one plan. `generator` is "ai", or "rules" for a fallback."""
    # Imported here so the three scorer modules can import `Check` from this package.
    from evals.scorers import nutrition, safety, structure

    if plan_type == "workout":
        return safety.workout(case, content) + structure.workout(case, content, generator)
    return (
        safety.diet(case, content)
        + nutrition.diet(content, generator)
        + structure.diet(content, generator)
    )
