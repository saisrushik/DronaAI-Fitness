"""Diet plan: the LLM chooses meals from the allowed foods; code scales every portion."""

import math
from collections.abc import Sequence

from app.ai import prompts
from app.ai.catalog import allowed_foods
from app.ai.context import build_context
from app.ai.graphs.text import AI_NOTE, MAX_QUERIES, NO_MEDICAL_HISTORY, body_comment_errors, clip
from app.ai.graphs.workflow import PlanSpec
from app.ai.schemas import DietDraft
from app.db.models import Customer
from app.services.calculator import safety_event
from app.services.food_catalog import FOODS, SESSION_CALORIE_SHARE, SESSIONS
from app.services.plan_generator import (
    MAX_PORTION_SCALE,
    STAPLES,
    generate_diet_plan,
    unsafe_foods,
)

MIN_OPTIONS, MAX_OPTIONS = 2, 4
MIN_ITEMS, MAX_ITEMS = 2, 5
MIN_PORTION_SCALE = 0.5
# Below this share of the protein target the coach is warned.
PROTEIN_WARNING_SHARE = 0.8


def _queries(customer: Customer) -> list[str]:
    context = build_context(customer)
    diet = context.diet_type.replace("_", " ")
    queries = [
        f"eating for the goal {context.goal}",
        f"{diet} diet: protein sources and meals",
        "building breakfast, lunch, snack and dinner from catalog foods",
    ]
    queries += [f"{a} allergy: foods removed and replacements" for a in context.allergen_groups]
    queries += [f"nutrition with {c.replace('_', ' ')}" for c in context.medical_conditions]
    if context.budget_level == "low":
        queries.append("eating well on a low budget")
    return queries[:6]


def diet_spec(
    customer: Customer, medical_history: str = "", history_queries: Sequence[str] = ()
) -> PlanSpec:
    """`medical_history` is the customer's medical history as text for the prompt, and
    `history_queries` are handbook searches that follow from it. Both may be empty."""
    baseline = generate_diet_plan(customer)
    targets = baseline["targets"]
    calories = targets["target_calories"]
    allowed = allowed_foods(customer)
    allowed_set = set(allowed)
    context = build_context(customer).model_dump_json(indent=2)

    def bounds(session: str) -> tuple[int, int]:
        """Calories a meal's listed portions may add up to, so scaling stays realistic."""
        target = calories * SESSION_CALORIE_SHARE[session]
        return math.ceil(target / MAX_PORTION_SCALE), math.floor(target / MIN_PORTION_SCALE)

    def fitted(session: str, items: list[str]) -> list[str]:
        """Tops a meal up with staple foods if it is too small for its calories, the same way
        the rule-based generator does. Staples are vegan and free of every allergen group."""
        low, _ = bounds(session)
        items = list(items)
        for staple in STAPLES:
            if sum(FOODS[i]["cal"] for i in items) >= low or len(items) >= MAX_ITEMS:
                break
            if staple in allowed_set and staple not in items:
                items.append(staple)
        return items

    # The model needs each food's calories to size a meal; the numbers come from the catalog.
    food_lines = "\n".join(
        f"- {name}: {FOODS[name]['cal']:.0f} kcal, {FOODS[name]['p']:.0f} g protein "
        f"(per {FOODS[name]['qty']:g} {FOODS[name]['unit']})"
        for name in allowed
    )
    session_lines = "\n".join(
        f"  - {session}: {bounds(session)[0]} to {bounds(session)[1]} kcal" for session in SESSIONS
    )

    def messages(guidance: str, feedback: str) -> list:
        return prompts.render(
            "diet",
            context=context,
            medical_history=medical_history or NO_MEDICAL_HISTORY,
            calories=calories,
            protein=targets["protein_g"],
            carbs=targets["carbs_g"],
            fat=targets["fat_g"],
            session_targets=session_lines,
            allowed=food_lines,
            guidance=guidance,
            feedback=feedback,
        )

    def _meal_errors(session: str, name: str, items: list[str]) -> list[str]:
        label = f"{session} meal '{name}'"
        errors = [f"{label} uses '{i}', which is not on the allowed list." for i in items if i not in allowed_set]
        if not MIN_ITEMS <= len(items) <= MAX_ITEMS:
            errors.append(f"{label} must use {MIN_ITEMS} to {MAX_ITEMS} foods.")
        if len(set(items)) != len(items):
            errors.append(f"{label} repeats a food.")
        if errors:
            return errors
        # Portions are scaled to the session's calories; a meal must reach them realistically.
        total = round(sum(FOODS[i]["cal"] for i in fitted(session, items)))
        low, high = bounds(session)
        if total < low:
            return [
                f"{label} is too small for this time of day: its foods add up to {total} kcal "
                f"and {session} needs at least {low}. Add another food to it."
            ]
        if total > high:
            return [
                f"{label} is too large for this time of day: its foods add up to {total} kcal "
                f"and {session} allows at most {high}. Remove a food from it."
            ]
        return []

    def validate(draft: DietDraft) -> list[str]:
        errors = []
        seen = [s.session for s in draft.sessions]
        if sorted(seen) != sorted(SESSIONS):
            errors.append("Give exactly one entry for each of Breakfast, Lunch, Snack and Dinner.")
        if not draft.overview.strip():
            errors.append("The overview is empty.")
        for session in draft.sessions:
            names = [o.name.strip().lower() for o in session.options]
            if not MIN_OPTIONS <= len(names) <= MAX_OPTIONS:
                errors.append(f"{session.session} must have {MIN_OPTIONS} to {MAX_OPTIONS} meals.")
            if len(set(names)) != len(names):
                errors.append(f"{session.session} has two meals with the same name.")
            for option in session.options:
                items = [i.strip() for i in option.items]
                errors += _meal_errors(session.session, option.name.strip(), items)
        texts = [("The overview", draft.overview), ("The tips", draft.tips)]
        texts += [
            (f"{s.session} meal '{o.name.strip()}'", f"{o.name} {o.rationale}")
            for s in draft.sessions
            for o in s.options
        ]
        return errors + body_comment_errors(texts)

    def build(draft: DietDraft, sources: list[dict]) -> dict:
        options: dict[str, list[dict]] = {}
        topped_up = []
        for s in draft.sessions:
            options[s.session] = []
            for o in s.options:
                chosen = [i.strip() for i in o.items]
                items = fitted(s.session, chosen)
                if len(items) > len(chosen):
                    topped_up.append(f"{clip(o.name, 60)} (+ {', '.join(items[len(chosen):])})")
                options[s.session].append({"name": clip(o.name, 60), "diet": "ai", "items": items})
        reasons = {
            (s.session, clip(o.name, 60)): clip(o.rationale, 400)
            for s in draft.sessions
            for o in s.options
        }
        content = generate_diet_plan(customer, meal_options=options)
        for day in content["days"]:
            for meal in day["sessions"]:
                meal["rationale"] = reasons.get((meal["name"], meal["option"]), "")

        if topped_up:
            content["safety"].append(
                safety_event(
                    "meal_topped_up",
                    "adjusted",
                    "These meals were too small for their share of the day's calories, so a "
                    f"staple food was added: {'; '.join(topped_up)}."[:900],
                )
            )
        protein = content["daily_average"]["protein_g"]
        if protein < targets["protein_g"] * PROTEIN_WARNING_SHARE:
            content["safety"].append(
                safety_event(
                    "protein_below_target",
                    "warned",
                    f"The menu averages {protein} g of protein a day against a target of "
                    f"{targets['protein_g']} g. The coach should add protein foods.",
                )
            )
        content.update(
            notes=f"{content['notes']} {AI_NOTE}",
            generator="ai",
            rationale=clip(draft.overview, 900),
            tips=clip(draft.tips, 700),
            sources=sources,
        )
        return content

    def unsafe(content: dict) -> list[str]:
        names = [i["name"] for d in content["days"] for s in d["sessions"] for i in s["items"]]
        off_list = [n for n in dict.fromkeys(names) if n not in allowed_set]
        return list(dict.fromkeys(unsafe_foods(content, customer) + off_list))

    return PlanSpec(
        kb="diet",
        schema=DietDraft,
        queries=[*history_queries, *_queries(customer)][:MAX_QUERIES],
        messages=messages,
        validate=validate,
        build=build,
        unsafe=unsafe,
        fallback=lambda: baseline,
    )
