"""What the AI is allowed to choose from. Everything here comes from the rule-based catalogs,
so the existing injury and allergen rules apply to AI plans unchanged."""

from app.db.models import Customer
from app.services.food_catalog import FOODS
from app.services.plan_generator import (
    GENTLE_SESSION,
    GOAL_SESSIONS,
    HOME_ALTERNATIVES,
    LOW_INTENSITY_ALTERNATIVES,
    STYLE_ALLOWED_DIETS,
    avoided_tags_for,
    excluded_exercises,
)

_MEAT = {"Chicken breast", "Lean beef"}


def _all_exercises() -> list[str]:
    names = [e for sessions in GOAL_SESSIONS.values() for _, exercises in sessions for e in exercises]
    names += list(HOME_ALTERNATIVES.values())
    names += list(LOW_INTENSITY_ALTERNATIVES.values())
    names += GENTLE_SESSION
    return list(dict.fromkeys(names))


ALL_EXERCISES: list[str] = _all_exercises()


def allowed_exercises(customer: Customer) -> list[str]:
    """Exercises that suit the customer's location, injuries and medical conditions."""
    excluded = excluded_exercises(customer)
    if (customer.training_location or "gym") == "home":
        excluded |= set(HOME_ALTERNATIVES)  # these need gym equipment
    if customer.medical_conditions:
        excluded |= set(LOW_INTENSITY_ALTERNATIVES)  # safe mode: no high-intensity work
    return [name for name in ALL_EXERCISES if name not in excluded]


def food_diet(name: str) -> str:
    """The strictest diet type a catalog food fits."""
    tags = FOODS[name]["tags"]
    if name in _MEAT or "fish" in tags:
        return "non_vegetarian"
    if "egg" in tags:
        return "eggetarian"
    if "dairy" in tags:
        return "vegetarian"
    return "vegan"


def allowed_foods(customer: Customer) -> list[str]:
    """Catalog foods that fit the customer's diet type and contain nothing they must avoid."""
    diets = STYLE_ALLOWED_DIETS.get(customer.diet_type or "non_vegetarian", {"vegan"})
    avoided = avoided_tags_for(customer)
    return [
        name
        for name, food in FOODS.items()
        if food_diet(name) in diets and not food["tags"] & avoided
    ]
