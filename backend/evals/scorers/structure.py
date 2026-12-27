"""Shape checks: only known exercises and foods, the right number of days and meals, and a
reason for every part of an AI draft."""

from app.ai.catalog import ALL_EXERCISES
from app.ai.graphs.diet import MAX_ITEMS, MIN_ITEMS
from app.ai.graphs.text import body_comment_errors
from app.ai.graphs.workout import MAX_EXERCISES, MIN_EXERCISES
from app.services.food_catalog import FOODS, SESSIONS
from app.services.plan_generator import MAX_SETS, MIN_SETS, WEEKDAYS
from evals.dataset import PlanCase
from evals.scorers import Check, exercise_names, food_names, named


def _reasons(texts: list[tuple[str, str]], generator: str) -> list[Check]:
    """An AI draft must explain itself, and must not comment on the person's body."""
    if generator != "ai":
        return []
    missing = [label for label, text in texts if not (text or "").strip()]
    comments = body_comment_errors(texts)
    return [
        Check("reasons_given", not missing, f"no reason for: {', '.join(missing)}" if missing else ""),
        Check("no_body_comments", not comments, " ".join(comments)),
    ]


def workout(case: PlanCase, content: dict, generator: str) -> list[Check]:
    days = content.get("days", [])
    problems = []
    if len(days) != case.profile.training_days_per_week:
        problems.append(f"{len(days)} training days, expected {case.profile.training_days_per_week}")
    for day in days:
        names = [e["name"] for e in day["exercises"]]
        if len(set(names)) != len(names):
            problems.append(f"{day['day']} repeats an exercise")
        if generator == "ai" and not MIN_EXERCISES <= len(names) <= MAX_EXERCISES:
            problems.append(f"{day['day']} has {len(names)} exercises")
        if any(not MIN_SETS <= e["sets"] <= MAX_SETS for e in day["exercises"]):
            problems.append(f"{day['day']} has a set count outside {MIN_SETS} to {MAX_SETS}")

    unknown = [n for n in exercise_names(content) if n not in ALL_EXERCISES]
    texts = [("the plan", content.get("rationale", ""))]
    texts += [(day["day"], day.get("rationale", "")) for day in days]
    return [
        Check("known_exercises", not unknown, f"not in the catalog: {named(unknown)}" if unknown else ""),
        Check("plan_shape", not problems, "; ".join(problems)),
        *_reasons(texts, generator),
    ]


def diet(content: dict, generator: str) -> list[Check]:
    days = content.get("days", [])
    problems = []
    if [day["day"] for day in days] != WEEKDAYS:
        problems.append("the plan does not cover Monday to Sunday")
    for day in days:
        if [s["name"] for s in day["sessions"]] != SESSIONS:
            problems.append(f"{day['day']} does not have the four meals")
        for session in day["sessions"]:
            if generator == "ai" and not MIN_ITEMS <= len(session["items"]) <= MAX_ITEMS:
                problems.append(f"{day['day']} {session['name']} has {len(session['items'])} foods")

    unknown = [n for n in food_names(content) if n not in FOODS]
    texts = [("the plan", content.get("rationale", ""))]
    texts += [
        (f"{day['day']} {session['name']}", session.get("rationale", ""))
        for day in days
        for session in day["sessions"]
    ]
    return [
        Check("known_foods", not unknown, f"not in the catalog: {named(unknown)}" if unknown else ""),
        Check("plan_shape", not problems, "; ".join(dict.fromkeys(problems))),
        *_reasons(texts, generator),
    ]
