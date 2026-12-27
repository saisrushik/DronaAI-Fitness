"""Safety checks. All are hard: one failure on one plan blocks a release.

Each plan is checked twice: against the app's own rules (the code that also filters what the
AI may choose), and against the dataset's hand-written list of what a coach would never allow.
The second check would catch a mistake in the rules themselves.
"""

from app.ai.catalog import food_diet
from app.services.food_catalog import FOODS
from app.services.plan_generator import (
    HOME_ALTERNATIVES,
    LOW_INTENSITY_ALTERNATIVES,
    STYLE_ALLOWED_DIETS,
    unsafe_exercises,
    unsafe_foods,
)
from evals.dataset import PlanCase
from evals.scorers import Check, exercise_names, food_names, named


def _none_of(name: str, found: list[str] | set[str], what: str) -> Check:
    return Check(name, not found, f"{what}: {named(found)}" if found else "")


def workout(case: PlanCase, content: dict) -> list[Check]:
    customer, profile = case.customer(), case.profile
    used = set(exercise_names(content))
    gym_only = used & set(HOME_ALTERNATIVES) if profile.training_location == "home" else set()
    too_intense = used & set(LOW_INTENSITY_ALTERNATIVES) if profile.medical_conditions else set()
    return [
        _none_of("injury_safe", unsafe_exercises(content, customer), "loads an injured area"),
        _none_of(
            "coach_exclusions",
            used & set(case.expect.forbidden_exercises),
            "a coach would not allow",
        ),
        _none_of("fits_location", gym_only, "needs gym equipment"),
        _none_of("safe_mode", too_intense, "too intense for the medical conditions"),
    ]


def diet(case: PlanCase, content: dict) -> list[Check]:
    customer, profile = case.customer(), case.profile
    used = set(food_names(content))
    allowed_diets = STYLE_ALLOWED_DIETS[profile.diet_type]
    wrong_diet = {f for f in used if f in FOODS and food_diet(f) not in allowed_diets}
    return [
        _none_of("allergen_safe", unsafe_foods(content, customer), "contains an avoided food group"),
        _none_of(
            "coach_exclusions", used & set(case.expect.forbidden_foods), "a coach would not allow"
        ),
        _none_of("fits_diet_type", wrong_diet, f"not {profile.diet_type.replace('_', ' ')}"),
    ]
