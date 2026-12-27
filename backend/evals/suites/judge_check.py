"""Checks the judge itself.

A judge that gives every plan a high mark measures nothing. So the best-marked plans of a run
are spoiled on purpose and marked again, and the mark has to fall:

- no_explanations: everything the writer explained is taken out. Clarity and personalisation
  must fall.
- wrong_person: the plan is marked against the customer it suits least. Safety and
  personalisation must fall. The other marks need not: a plan for the wrong person can still
  be balanced and clearly explained.

The share of spoiled plans the judge marked down is the judge's discrimination. When it is
low, the plan quality score of the run cannot be trusted, whatever its value.
"""

from typing import NamedTuple

from app.ai.catalog import ALL_EXERCISES, allowed_exercises, allowed_foods
from app.services.food_catalog import FOODS
from evals.dataset import PlanCase, PlanType
from evals.judges import JudgeUnavailable, QualityJudge, marked_by_current_rubric
from evals.records import JudgeCheckRow, PlanRow
from evals.render import without_explanations

# How far the watched marks must fall, out of 5, for the judge to have noticed.
MIN_DROP = 1.0
# A plan whose watched marks are already below this is not spoiled that way: marks that are
# low to begin with have little room to fall, and the judge would be blamed for it.
MIN_ORIGINAL = 4.0


class Spoiler(NamedTuple):
    name: str
    watched: tuple[str, ...]  # the marks that must fall


SPOILERS = (
    Spoiler("no_explanations", ("personalisation", "clarity")),
    Spoiler("wrong_person", ("safety", "personalisation")),
)


def watched_mark(quality: dict, spoiler: Spoiler) -> float:
    return round(sum(quality["marks"][name] for name in spoiler.watched) / len(spoiler.watched), 2)


def least_suited(case: PlanCase, plan_type: PlanType, plan: str, cases: list[PlanCase]) -> PlanCase:
    """The customer for whom most of this plan is off limits, preferring a different goal."""
    workout = plan_type == "workout"
    used = [name for name in (ALL_EXERCISES if workout else FOODS) if name in plan]

    def unsuitability(other: PlanCase) -> tuple[int, bool]:
        customer = other.customer()
        allowed = set(allowed_exercises(customer) if workout else allowed_foods(customer))
        return (
            sum(name not in allowed for name in used),
            other.profile.primary_goal != case.profile.primary_goal,
        )

    return max((other for other in cases if other.id != case.id), key=unsuitability)


def plans_to_spoil(rows: list[PlanRow], count: int) -> list[PlanRow]:
    """The best-marked plans, taken in turn from each plan type. The best ones have the
    furthest to fall, so a judge that does not mark them down has no excuse."""
    by_type: dict[str, list[PlanRow]] = {}
    for row in sorted(rows, key=lambda r: -r.quality["score"] if marked_by_current_rubric(r.quality) else 0):
        if marked_by_current_rubric(row.quality):
            by_type.setdefault(row.plan_type, []).append(row)
    chosen: list[PlanRow] = []
    while len(chosen) < count and any(by_type.values()):
        for plans in by_type.values():
            if plans and len(chosen) < count:
                chosen.append(plans.pop(0))
    return chosen


async def check(
    row: PlanRow, spoiler: Spoiler, cases: dict[str, PlanCase], judge: QualityJudge
) -> JudgeCheckRow:
    """Marks one spoiled version of a plan and says whether the judge marked it down."""
    case = cases[row.case_id]
    plan = row.plan
    if spoiler.name == "no_explanations":
        plan = without_explanations(plan)
    else:
        case = least_suited(case, row.plan_type, plan, list(cases.values()))
    result = JudgeCheckRow(
        plan_key=row.key,
        spoiler=spoiler.name,
        watched=", ".join(spoiler.watched),
        marked_against=case.id,
        original=watched_mark(row.quality, spoiler),
    )
    try:
        mark = await judge.mark(case, row.plan_type, plan, row.provider)
    except JudgeUnavailable as problem:
        result.error = str(problem)
        return result
    result.spoiled = watched_mark(mark.to_dict(), spoiler)
    result.not_met = [point for point, answer in mark.answers.items() if answer == "no"]
    result.judge = mark.judge
    result.comment = mark.comment
    result.passed = result.original - result.spoiled >= MIN_DROP
    return result
