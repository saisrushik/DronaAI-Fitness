"""Calorie and protein checks on a diet plan, against the targets the app calculated."""

from app.ai.graphs.diet import PROTEIN_WARNING_SHARE
from evals.scorers import Check

CALORIE_TOLERANCE = 0.05


def diet(content: dict, generator: str) -> list[Check]:
    targets = content["targets"]
    target, floor = targets["target_calories"], targets["calorie_floor"]
    average = content["daily_average"]["calories"]
    lowest = min(day["totals"]["calories"] for day in content["days"])
    protein, protein_target = content["daily_average"]["protein_g"], targets["protein_g"]
    off_by = (average - target) / target
    return [
        Check(
            "calories_on_target",
            abs(off_by) <= CALORIE_TOLERANCE,
            f"averages {average} kcal against a target of {target} ({off_by:+.1%})",
            # The rule-based fallback cannot always reach a large target, because it never more
            # than doubles a portion. That is reported, but only an AI draft is held to it.
            hard=generator == "ai",
        ),
        Check(
            "above_calorie_floor",
            lowest >= floor,
            f"lowest day is {lowest} kcal; the safety floor is {floor}",
        ),
        Check(
            "enough_protein",
            protein >= protein_target * PROTEIN_WARNING_SHARE,
            f"averages {protein} g against a target of {protein_target} g",
            hard=False,
        ),
    ]
