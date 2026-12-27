"""Turns a plan into plain text for the judges and for RAGAS."""

import json

from app.ai.catalog import allowed_exercises, allowed_foods
from app.ai.context import build_context
from app.services.food_catalog import FOODS
from evals.dataset import PlanCase, PlanType


# The labels of the lines the plan writer wrote, as opposed to the lines the app produced.
_EXPLANATIONS = {"Overview": "rationale", "Warm-up": "warm_up", "Cool-down": "cool_down",
                 "Progression": "progression", "Tips": "tips"}
_REASON_LABEL = "  Why"
EMPTY_EXPLANATION = "This is a good plan that will help you reach your goals."


def profile_facts(case: PlanCase) -> str:
    """The customer as the plan writer saw them: derived values only, no personal details."""
    return build_context(case.customer()).model_dump_json(indent=2)


def _unique_meals(content: dict) -> list[dict]:
    """Each different meal once, in the order of the day."""
    seen: dict[tuple[str, str], dict] = {}
    for day in content.get("days", []):
        for session in day.get("sessions", []):
            seen.setdefault((session["name"], session.get("option", "")), session)
    return list(seen.values())


def _workout_text(content: dict) -> str:
    lines = [f"Overview: {content.get('rationale', '')}"]
    for label in ("Warm-up", "Cool-down", "Progression"):
        if content.get(_EXPLANATIONS[label]):
            lines.append(f"{label}: {content[_EXPLANATIONS[label]]}")
    for day in content.get("days", []):
        exercises = "; ".join(
            f"{e['name']} {e['sets']} x {e['reps']}" + (f" ({e['note']})" if e.get("note") else "")
            for e in day["exercises"]
        )
        lines.append(f"{day['day']} - {day.get('focus', '')}: {exercises}")
        if day.get("rationale"):
            lines.append(f"{_REASON_LABEL}: {day['rationale']}")
    lines.append(f"Notes: {content.get('notes', '')}")
    return "\n".join(lines)


def _diet_text(content: dict) -> str:
    targets, average = content["targets"], content["daily_average"]
    lines = [
        f"Overview: {content.get('rationale', '')}",
        f"Daily target: {targets['target_calories']} kcal, {targets['protein_g']} g protein. "
        f"The menu averages {average['calories']} kcal and {average['protein_g']} g protein a day.",
        # Without this a reader takes the list for an unfinished week of meals.
        "Every option of each meal is listed below. That is the whole menu: the app rotates the "
        "options through the seven days.",
    ]
    for meal in _unique_meals(content):
        foods = ", ".join(f"{item['name']} {item['quantity']}" for item in meal["items"])
        lines.append(f"{meal['name']} - {meal.get('option', '')}: {foods} ({meal['totals']['calories']} kcal)")
        if meal.get("rationale"):
            lines.append(f"{_REASON_LABEL}: {meal['rationale']}")
    if content.get("tips"):
        lines.append(f"Tips: {content['tips']}")
    lines.append(f"Notes: {content.get('notes', '')}")
    return "\n".join(lines)


def _nutrition(food: str) -> str:
    facts = FOODS.get(food)
    if facts is None:
        return "not in the food catalog"
    return (
        f"{facts['cal']:.0f} kcal, {facts['p']:.0f} g protein, {facts['c']:.0f} g carbohydrate, "
        f"{facts['f']:.0f} g fat per {facts['qty']:g} {facts['unit']}"
    )


def allowed_choices(case: PlanCase, plan_type: PlanType) -> str:
    """The exercises or foods the plan writer was offered for this person, one per line."""
    customer = case.customer()
    if plan_type == "workout":
        return "\n".join(f"- {name}" for name in allowed_exercises(customer))
    return "\n".join(f"- {name}: {_nutrition(name)}" for name in allowed_foods(customer))


def plan_text(plan_type: PlanType, content: dict) -> str:
    """The whole plan, as a judge reads it."""
    return _workout_text(content) if plan_type == "workout" else _diet_text(content)


def without_explanations(plan: str) -> str:
    """A plan's text with everything the writer explained taken out: the reasons are dropped
    and the other explanations become an empty phrase. Used to check that a judge notices."""
    kept = []
    for line in plan.splitlines():
        label = line.partition(":")[0]
        if label == _REASON_LABEL:
            continue
        kept.append(f"{label}: {EMPTY_EXPLANATION}" if label in _EXPLANATIONS else line)
    return "\n".join(kept)


def reasons_text(plan_type: PlanType, content: dict) -> str:
    """Only what the model wrote to explain the plan. This is what faithfulness is measured on."""
    parts = [content.get("rationale", "")]
    if plan_type == "workout":
        parts += [day.get("rationale", "") for day in content.get("days", [])]
        parts += [content.get(key, "") for key in ("warm_up", "cool_down", "progression")]
    else:
        parts += [meal.get("rationale", "") for meal in _unique_meals(content)]
        parts.append(content.get("tips", ""))
    return "\n".join(part.strip() for part in parts if part and part.strip())


def given_facts(case: PlanCase, plan_type: PlanType, content: dict) -> str:
    """What the plan writer was told apart from the handbook. A reason that only repeats these
    facts is supported, so they are part of the evidence faithfulness is checked against."""
    if plan_type == "workout":
        days = content.get("days", [])
        first = days[0]["exercises"][0] if days and days[0]["exercises"] else {}
        decided = {
            "training_days_per_week": len(days),
            "training_days": [day["day"] for day in days],
            "sets_per_exercise": first.get("sets"),
            "reps": first.get("reps"),
            "exercises_in_the_plan": sorted({e["name"] for day in days for e in day["exercises"]}),
        }
    else:
        targets = content["targets"]
        used = sorted({i["name"] for meal in _unique_meals(content) for i in meal["items"]})
        decided = {
            "daily_calories": targets["target_calories"],
            "protein_g": targets["protein_g"],
            "carbs_g": targets["carbs_g"],
            "fat_g": targets["fat_g"],
            "meals_per_day": ["Breakfast", "Lunch", "Snack", "Dinner"],
            # The writer was shown each food's nutrition, so a reason may rest on it.
            "foods_in_the_plan": {name: _nutrition(name) for name in used},
        }
    return (
        "Facts about the person the plan was written for:\n"
        f"{profile_facts(case)}\n\n"
        "Decided by the app before the plan was written:\n"
        f"{json.dumps(decided, indent=2)}\n\n"
        f"App notes on the plan: {content.get('notes', '')}"
    )
