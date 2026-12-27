"""Rule-based plan generation. The AI agent layer will replace this later."""

import copy
import re

from app.db.models import Customer
from app.services.calculator import calculate_targets, safety_event
from app.services.food_catalog import (
    FOODS,
    MEAL_OPTIONS,
    SESSION_CALORIE_SHARE,
    SESSIONS,
    WEEKDAYS,
)

# Training sessions for each goal, most important first. Fewer training days keep the first
# sessions; more days than listed repeat the list from the start.
GOAL_SESSIONS: dict[str, list[tuple[str, list[str]]]] = {
    "lose_fat": [
        ("Full body + conditioning", ["Goblet squat", "Push-ups", "Kettlebell swings"]),
        ("Cardio intervals", ["Bike sprints", "Rowing intervals", "Plank"]),
        ("Full body strength", ["Deadlift", "Dumbbell press", "Lat pulldown"]),
        ("Steady-state cardio", ["Incline walk", "Cycling", "Core circuit"]),
    ],
    "lean_bulk": [
        ("Upper body — push", ["Bench press", "Overhead press", "Triceps pushdown"]),
        ("Lower body", ["Back squat", "Romanian deadlift", "Calf raise"]),
        ("Upper body — pull", ["Pull-ups", "Barbell row", "Barbell curl"]),
        ("Full body", ["Deadlift", "Dumbbell thrusters", "Face pulls"]),
    ],
    "aggressive_bulk": [
        ("Chest & triceps", ["Bench press", "Incline dumbbell press", "Triceps pushdown"]),
        ("Back & biceps", ["Barbell row", "Lat pulldown", "Barbell curl"]),
        ("Legs", ["Back squat", "Romanian deadlift", "Leg press"]),
        ("Shoulders & arms", ["Overhead press", "Lateral raise", "Hammer curl"]),
        ("Full body", ["Deadlift", "Dumbbell thrusters", "Face pulls"]),
    ],
    "maintain": [
        ("Full body A", ["Back squat", "Bench press", "Barbell row"]),
        ("Full body B", ["Deadlift", "Overhead press", "Pull-ups"]),
        ("Full body + core", ["Lunges", "Dumbbell press", "Plank"]),
    ],
    "recomp": [
        ("Upper body strength", ["Bench press", "Barbell row", "Overhead press"]),
        ("Lower body strength", ["Back squat", "Romanian deadlift", "Calf raise"]),
        ("Conditioning", ["Kettlebell swings", "Rowing intervals", "Plank"]),
        ("Full body hypertrophy", ["Dumbbell press", "Lat pulldown", "Lunges"]),
    ],
    "general_fitness": [
        ("Full body strength", ["Goblet squat", "Push-ups", "Dumbbell row"]),
        ("Cardio & mobility", ["Brisk walk", "Cycling", "Mobility work"]),
        ("Full body + core", ["Lunges", "Dumbbell press", "Plank"]),
    ],
    "endurance": [
        ("Tempo run", ["Warm-up jog", "Tempo intervals", "Cool-down"]),
        ("Strength support", ["Back squat", "Step-ups", "Core circuit"]),
        ("Long intervals", ["400m repeats", "Hill sprints", "Stretching"]),
        ("Long slow distance", ["Steady run", "Mobility work"]),
    ],
    "strength": [
        ("Squat focus", ["Back squat", "Romanian deadlift", "Plank"]),
        ("Bench focus", ["Bench press", "Barbell row", "Triceps pushdown"]),
        ("Deadlift focus", ["Deadlift", "Pull-ups", "Face pulls"]),
        ("Overhead focus", ["Overhead press", "Lat pulldown", "Barbell curl"]),
    ],
}

# Spread across the week with rest days in between where possible.
TRAINING_WEEKDAYS = {
    2: ["Monday", "Thursday"],
    3: ["Monday", "Wednesday", "Friday"],
    4: ["Monday", "Tuesday", "Thursday", "Saturday"],
    5: ["Monday", "Tuesday", "Wednesday", "Friday", "Saturday"],
    6: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"],
}

# Base sets and rep range for an intermediate lifter.
GOAL_VOLUME = {
    "lose_fat": (3, "12–15"),
    "lean_bulk": (4, "6–10"),
    "aggressive_bulk": (4, "6–10"),
    "maintain": (3, "10–12"),
    "recomp": (3, "8–12"),
    "general_fitness": (3, "10–12"),
    "endurance": (3, "15–20"),
    "strength": (4, "3–5"),
}
EXPERIENCE_SETS = {"beginner": -1, "intermediate": 0, "advanced": 1}
MIN_SETS, MAX_SETS = 2, 5

# Gym exercises and the bodyweight or resistance-band version used for home training.
HOME_ALTERNATIVES = {
    "Bench press": "Push-ups",
    "Dumbbell press": "Push-ups",
    "Incline dumbbell press": "Decline push-ups",
    "Overhead press": "Pike push-ups",
    "Triceps pushdown": "Bench dips",
    "Lat pulldown": "Resistance band pulldown",
    "Pull-ups": "Inverted table rows",
    "Barbell row": "Backpack rows",
    "Dumbbell row": "Backpack rows",
    "Barbell curl": "Resistance band curl",
    "Hammer curl": "Resistance band hammer curl",
    "Lateral raise": "Resistance band lateral raise",
    "Face pulls": "Resistance band face pulls",
    "Back squat": "Bodyweight squat",
    "Goblet squat": "Bodyweight squat",
    "Leg press": "Bulgarian split squat",
    "Romanian deadlift": "Single-leg RDL",
    "Deadlift": "Glute bridge",
    "Kettlebell swings": "Jump squats",
    "Dumbbell thrusters": "Burpees",
    "Bike sprints": "High-knee sprints",
    "Rowing intervals": "Mountain climbers",
    "Incline walk": "Brisk walk",
}

_SPINE = {
    "Deadlift",
    "Dumbbell thrusters",
    "Romanian deadlift",
    "Barbell row",
    "Back squat",
    "Kettlebell swings",
    "Single-leg RDL",
    "Backpack rows",
}
# Exercises removed for an injury to each body part (BRD 4.1.6 body parts).
INJURY_EXCLUSIONS: dict[str, set[str]] = {
    "knee": {
        "Dumbbell thrusters",
        "Back squat",
        "Goblet squat",
        "Bodyweight squat",
        "Leg press",
        "Lunges",
        "Bulgarian split squat",
        "Step-ups",
        "Jump squats",
        "Burpees",
        "Hill sprints",
        "High-knee sprints",
    },
    "lower_back": _SPINE,
    "upper_back": _SPINE | {"Pull-ups", "Inverted table rows"},
    "shoulder": {
        "Dumbbell thrusters",
        "Overhead press",
        "Pike push-ups",
        "Bench press",
        "Dumbbell press",
        "Incline dumbbell press",
        "Push-ups",
        "Decline push-ups",
        "Pull-ups",
        "Lateral raise",
        "Resistance band lateral raise",
        "Bench dips",
        "Burpees",
    },
    "elbow": {
        "Triceps pushdown",
        "Bench dips",
        "Barbell curl",
        "Hammer curl",
        "Resistance band curl",
        "Resistance band hammer curl",
    },
    "wrist": {
        "Dumbbell thrusters",
        "Push-ups",
        "Decline push-ups",
        "Pike push-ups",
        "Burpees",
        "Bench dips",
        "Mountain climbers",
        "Barbell curl",
    },
    "hip": {
        "Dumbbell thrusters",
        "Back squat",
        "Deadlift",
        "Romanian deadlift",
        "Single-leg RDL",
        "Lunges",
        "Bulgarian split squat",
        "Step-ups",
        "Kettlebell swings",
        "Hill sprints",
    },
    "ankle": {
        "Jump squats",
        "Burpees",
        "Hill sprints",
        "High-knee sprints",
        "400m repeats",
        "Tempo intervals",
        "Steady run",
        "Warm-up jog",
        "Lunges",
        "Calf raise",
    },
    "neck": {"Overhead press", "Pike push-ups", "Back squat", "Dumbbell thrusters"},
    "other": set(),
}

CONDITION_LABELS = {
    "hypertension": "high blood pressure",
    "diabetes": "diabetes",
    "heart_condition": "a heart condition",
    "pcos": "PCOS",
    "thyroid": "a thyroid condition",
    "asthma": "asthma",
    "pregnancy": "pregnancy",
    "other": "a medical condition",
}

# Safe mode (FR-7.5): gentler versions of high-intensity exercises for medical conditions.
LOW_INTENSITY_ALTERNATIVES = {
    "Kettlebell swings": "Glute bridge",
    "Dumbbell thrusters": "Dumbbell press",
    "Bike sprints": "Cycling",
    "Rowing intervals": "Incline walk",
    "Hill sprints": "Brisk walk",
    "400m repeats": "Brisk walk",
    "Tempo intervals": "Brisk walk",
    "High-knee sprints": "Brisk walk",
    "Mountain climbers": "Brisk walk",
    "Jump squats": "Bodyweight squat",
    "Burpees": "Bodyweight squat",
}
# Heavy, low-rep lifting is replaced by this range in safe mode.
SAFE_MODE_REPS = "10–12"
HEAVY_REPS = {"3–5", "6–10"}
# Used when injuries rule out every exercise in a session.
GENTLE_SESSION = ["Mobility work", "Stretching"]


def _named_parts(parts: list[str]) -> str:
    return ", ".join(p.replace("_", " ") for p in parts)


def medical_note(customer: Customer) -> str:
    """BRD 4.1.6: declared conditions trigger a medical disclaimer on every plan."""
    conditions = customer.medical_conditions or []
    if not conditions:
        return ""
    named = ", ".join(CONDITION_LABELS.get(c, c) for c in conditions)
    return (
        f" Medical conditions on file ({named}): this plan is general guidance, not medical "
        "advice. Check it with your doctor before starting."
    )


def injury_level(injury: dict) -> str:
    """How cautious to be about one injury, from its severity and recovery status (FR-7.2).

    - cleared: a recovered mild or moderate injury; nothing is excluded
    - exclude: leave out exercises that load the area
    - protect: severe or still painful; also lower the training volume
    """
    status, severity = injury.get("recovery_status"), injury.get("severity")
    if status == "recovered":
        return "cleared" if severity in ("mild", "moderate") else "exclude"
    if status == "active_pain" or severity == "severe":
        return "protect"
    return "exclude"


def _injured_parts(customer: Customer, *levels: str) -> list[str]:
    parts = [
        injury.get("body_part", "other")
        for injury in customer.injuries or []
        if injury_level(injury) in levels
    ]
    return list(dict.fromkeys(parts))


def injured_parts(customer: Customer) -> list[str]:
    """Body parts whose exercises are currently excluded."""
    return _injured_parts(customer, "exclude", "protect")


def excluded_exercises(customer: Customer) -> set[str]:
    """Every exercise the customer's current injuries rule out."""
    parts = _injured_parts(customer, "exclude", "protect")
    return set().union(*(INJURY_EXCLUSIONS.get(p, set()) for p in parts))


def generate_workout_plan(customer: Customer) -> dict:
    goal = customer.primary_goal if customer.primary_goal in GOAL_SESSIONS else "maintain"
    sessions = GOAL_SESSIONS[goal]
    days_per_week = customer.training_days_per_week or len(sessions)
    days_per_week = min(max(days_per_week, 2), 6)
    experience = customer.training_experience or "intermediate"
    location = customer.training_location or "gym"
    high_stress = customer.stress_level == "high"
    safe_mode = bool(customer.medical_conditions)

    parts = _injured_parts(customer, "exclude", "protect")
    protected = _injured_parts(customer, "protect")
    cleared = [p for p in _injured_parts(customer, "cleared") if p not in parts]
    excluded_pool = excluded_exercises(customer)

    base_sets, reps = GOAL_VOLUME[goal]
    experience_sets = EXPERIENCE_SETS.get(experience, 0)
    if safe_mode:
        # No extra volume for advanced lifters, and no heavy low-rep work.
        experience_sets = min(experience_sets, 0) - 1
        reps = SAFE_MODE_REPS if reps in HEAVY_REPS else reps
    sets = base_sets + experience_sets - (1 if high_stress else 0) - (1 if protected else 0)
    sets = min(max(sets, MIN_SETS), MAX_SETS)

    days = []
    excluded: set[str] = set()
    for index, weekday in enumerate(TRAINING_WEEKDAYS[days_per_week]):
        focus, exercises = sessions[index % len(sessions)]
        if location == "home":
            exercises = [HOME_ALTERNATIVES.get(e, e) for e in exercises]
        if safe_mode:
            exercises = [LOW_INTENSITY_ALTERNATIVES.get(e, e) for e in exercises]
        exercises = list(dict.fromkeys(exercises))
        safe = [e for e in exercises if e not in excluded_pool]
        removed = [e for e in exercises if e in excluded_pool]
        excluded.update(removed)
        days.append(
            {
                "day": weekday,
                "focus": focus,
                "exercises": [
                    {"name": e, "sets": sets, "reps": reps} for e in safe or GENTLE_SESSION
                ],
                "removed_for_safety": removed,
            }
        )

    notes = [
        f"{days_per_week} training days a week, {sets} sets per exercise "
        f"for your {experience} level."
    ]
    if high_stress:
        notes.append("One set removed from every exercise because stress is high.")
    if location == "home":
        notes.append("Home version: gym lifts are swapped for bodyweight and band exercises.")

    safety = []
    if safe_mode:
        safety.append(
            safety_event(
                "safe_mode_training",
                "adjusted",
                "Safe mode for a declared medical condition: fewer sets, no heavy low-rep "
                "lifting, and high-intensity exercises swapped for gentler ones.",
            )
        )
    if excluded:
        detail = (
            f"Exercises excluded due to injury history ({_named_parts(parts)}): "
            f"{', '.join(sorted(excluded))}."
        )
        notes.append(detail)
        safety.append(safety_event("injury_exclusion", "blocked", detail))
    elif parts and set(parts) != {"other"}:
        notes.append("No exercises in this plan load the injured areas on file.")
    else:
        notes.append("No exercises excluded — no relevant injury history on file.")
    if cleared:
        notes.append(
            f"Recovered injury ({_named_parts(cleared)}): exercises for it are included. "
            "Start light and build up."
        )
    if protected:
        safety.append(
            safety_event(
                "injury_protection",
                "adjusted",
                f"Severe or painful injury ({_named_parts(protected)}): one set removed from "
                "every exercise. Get a doctor or physiotherapist's clearance before training.",
            )
        )
    if "other" in parts:
        safety.append(
            safety_event(
                "unspecified_injury",
                "warned",
                "An injury marked 'other' is on file and can't be filtered automatically. "
                "The coach should review the exercise choice.",
            )
        )

    return {
        "goal": goal,
        "days_per_week": days_per_week,
        "experience": experience,
        "location": location,
        "days": days,
        "safety": safety,
        "notes": " ".join(notes) + medical_note(customer),
    }


# Finds the food tags to avoid from the customer's allergies and restrictions. A bare mention
# is enough ("milk", "dairy allergy"), because wrongly leaving a food out is the safer mistake.
ALLERGEN_PATTERNS = {
    "dairy": r"dairy|lactose|\bmilk\b|casein|whey|cheese|paneer|yogh?urt|curd|ghee|cream"
    r"|(?<!nut )butter",
    "peanut": r"peanut|groundnut",
    # Peanut and groundnut are the same food; either one also removes mixed nuts.
    "nuts": r"\bnuts?\b|peanut|groundnut|almond|cashew|walnut|pistachio|hazelnut|pecan|macadamia",
    "gluten": r"gluten|celiac|coeliac|wheat",
    "egg": r"\beggs?\b|eggless",
    "soy": r"\bsoy|tofu|tempeh|edamame",
    "fish": r"\bfish\b|seafood|salmon|tuna",
}
# Allergen-free, vegan foods that fill out a meal after unsafe foods are taken out of it.
STAPLES = [
    "Quinoa (cooked)",
    "Red lentils (cooked)",
    "Banana",
    "Chickpeas (cooked)",
    "Sweet potato",
]
# Portions are never scaled beyond this, to stay realistic.
MAX_PORTION_SCALE = 2.0

STYLE_ALLOWED_DIETS = {
    "vegan": {"vegan"},
    "vegetarian": {"vegan", "vegetarian"},
    "eggetarian": {"vegan", "vegetarian", "eggetarian"},
    "non_vegetarian": {"vegan", "vegetarian", "eggetarian", "non_vegetarian"},
}


def _tags_in(text: str) -> set[str]:
    return {
        tag
        for tag, pattern in ALLERGEN_PATTERNS.items()
        if re.search(pattern, text, re.IGNORECASE)
    }


def avoided_tags_for(customer: Customer) -> set[str]:
    return set().union(*(_tags_in(p) for p in customer.dietary_preferences or []))


def unrecognised_restrictions(customer: Customer) -> list[str]:
    """Restrictions no allergen rule covers, checking each part of "peanut and sesame"."""
    parts = [
        part.strip()
        for entry in customer.dietary_preferences or []
        for part in re.split(r"[,;/&+]|\band\b", entry, flags=re.IGNORECASE)
    ]
    return [part for part in parts if part and not _tags_in(part)]


def meal_options_for(
    session: str, style: str, avoided: set[str], target_calories: float
) -> list[dict]:
    """Options that fit the diet and contain nothing the customer must avoid."""

    def is_safe(food: str) -> bool:
        return not FOODS[food]["tags"] & avoided

    by_style = [o for o in MEAL_OPTIONS[session] if o["diet"] in STYLE_ALLOWED_DIETS[style]]
    safe = [o for o in by_style if all(is_safe(i) for i in o["items"])]
    if safe:
        return safe

    # Nothing fits as written, so take out the unsafe foods and top the meal up with staples
    # until a realistic portion can reach the calories it should provide.
    adapted = []
    for option in by_style:
        items = [i for i in option["items"] if is_safe(i)]
        for staple in STAPLES:
            if sum(FOODS[i]["cal"] for i in items) * 1.5 >= target_calories:
                break
            if staple not in items:
                items.append(staple)
        adapted.append({**option, "name": f"{option['name']} (adapted)", "items": items})
    return adapted


def _empty_totals() -> dict:
    return {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0}


def _add(totals: dict, other: dict) -> None:
    for key in totals:
        totals[key] += other[key]


def _rounded(totals: dict) -> dict:
    return {
        "calories": round(totals["calories"]),
        "protein_g": round(totals["protein_g"]),
        "carbs_g": round(totals["carbs_g"]),
        "fat_g": round(totals["fat_g"]),
    }


def _build_session(session: str, option: dict, target_calories: float) -> dict:
    base = sum(FOODS[item]["cal"] for item in option["items"])
    # Keep portions realistic rather than matching the target exactly.
    scale = min(MAX_PORTION_SCALE, max(0.5, target_calories / base)) if base else 1.0

    items = []
    totals = _empty_totals()
    for item in option["items"]:
        food = FOODS[item]
        macros = {
            "calories": food["cal"] * scale,
            "protein_g": food["p"] * scale,
            "carbs_g": food["c"] * scale,
            "fat_g": food["f"] * scale,
        }
        _add(totals, macros)
        quantity = food["qty"] * scale
        items.append(
            {
                "name": item,
                "quantity": f"{quantity:.0f} {food['unit']}"
                if quantity >= 10
                else f"{quantity:.1f} {food['unit']}",
                **_rounded(macros),
            }
        )

    return {"name": session, "option": option["name"], "items": items, "totals": _rounded(totals)}


def generate_diet_plan(
    customer: Customer, meal_options: dict[str, list[dict]] | None = None
) -> dict:
    """Builds the 7-day plan. meal_options replaces the catalog meals (used for AI drafts)."""
    targets = calculate_targets(
        weight_kg=customer.weight_kg or 70,
        height_cm=customer.height_cm or 170,
        age=customer.age or 30,
        gender=customer.gender or "male",
        activity_level=customer.activity_level or "moderate",
        goal=customer.primary_goal or "maintain",
        adjustment=customer.calorie_adjustment or 0,
        conditions=customer.medical_conditions or (),
    )
    safety = targets.pop("safety")
    style = customer.diet_type or "non_vegetarian"

    avoided_tags = avoided_tags_for(customer)
    if avoided_tags:
        safety.append(
            safety_event(
                "allergen_filter",
                "blocked",
                f"Foods containing {', '.join(sorted(avoided_tags))} are left out of every meal.",
            )
        )
    unrecognised = unrecognised_restrictions(customer)
    if unrecognised:
        safety.append(
            safety_event(
                "unchecked_restriction",
                "warned",
                f"These restrictions can't be checked automatically: {', '.join(unrecognised)}. "
                "The coach should review the meals."[:400],
            )
        )

    calories = targets["target_calories"]
    options_by_session = meal_options or {
        session: meal_options_for(
            session, style, avoided_tags, calories * SESSION_CALORIE_SHARE[session]
        )
        for session in SESSIONS
    }

    days = []
    week_totals = _empty_totals()
    for day_index, weekday in enumerate(WEEKDAYS):
        sessions = []
        day_totals = _empty_totals()
        for session_index, session in enumerate(SESSIONS):
            choices = options_by_session[session]
            option = choices[(day_index + session_index) % len(choices)]
            built = _build_session(session, option, calories * SESSION_CALORIE_SHARE[session])
            sessions.append(built)
            _add(day_totals, built["totals"])

        _add(week_totals, day_totals)
        days.append({"day": weekday, "sessions": sessions, "totals": _rounded(day_totals)})

    lowest = min(day["totals"]["calories"] for day in days)
    if lowest < targets["calorie_floor"]:
        safety.append(
            safety_event(
                "menu_below_floor",
                "warned",
                f"Some days only reach {lowest} kcal, under the {targets['calorie_floor']} kcal "
                "safety floor. The coach should add food to them.",
            )
        )

    avoided = ", ".join(sorted(avoided_tags))
    return {
        "style": style.replace("_", " "),
        "targets": targets,
        "days": days,
        "weekly_totals": _rounded(week_totals),
        "daily_average": _rounded({k: v / 7 for k, v in week_totals.items()}),
        "safety": safety,
        "notes": f"7-day {style.replace('_', ' ')} plan at roughly {calories} kcal per day"
        + (f", avoiding: {avoided}." if avoided else ".")
        + medical_note(customer),
    }


def unsafe_exercises(content: dict, customer: Customer) -> list[str]:
    """Exercises in an existing plan that the customer's current injuries rule out."""
    excluded = excluded_exercises(customer)
    names = (e["name"] for day in content.get("days", []) for e in day.get("exercises", []))
    return [name for name in dict.fromkeys(names) if name in excluded]


def unsafe_foods(content: dict, customer: Customer) -> list[str]:
    """Catalog foods in an existing plan that the customer's restrictions rule out."""
    avoided = avoided_tags_for(customer)
    names = (
        item["name"]
        for day in content.get("days", [])
        for session in day.get("sessions", [])
        for item in session.get("items", [])
    )
    return [n for n in dict.fromkeys(names) if n in FOODS and FOODS[n]["tags"] & avoided]


def find_meal(content: dict, day: str, session: str) -> dict | None:
    for plan_day in content.get("days", []):
        if plan_day["day"] == day:
            return next((s for s in plan_day["sessions"] if s["name"] == session), None)
    return None


def _food_key(name: str) -> str:
    return name.strip().lower()


def meal_diff(current_items: list[dict], wanted: list[str]) -> tuple[list[dict], list[str], list[str]]:
    """Splits a requested food list into kept items (with nutrition), added names and removed names."""
    current = {_food_key(item["name"]): item for item in current_items}
    wanted_keys = {_food_key(name) for name in wanted}

    kept: list[dict] = []
    added: list[str] = []
    seen: set[str] = set()
    for name in wanted:
        key = _food_key(name)
        if key in seen:
            continue
        seen.add(key)
        if key in current:
            kept.append(current[key])
        else:
            added.append(name)
    removed = [item["name"] for item in current_items if _food_key(item["name"]) not in wanted_keys]
    return kept, added, removed


def _recalculate(content: dict) -> None:
    week_totals = _empty_totals()
    for plan_day in content["days"]:
        day_totals = _empty_totals()
        for session in plan_day["sessions"]:
            _add(day_totals, session["totals"])
        plan_day["totals"] = _rounded(day_totals)
        _add(week_totals, day_totals)

    content["weekly_totals"] = _rounded(week_totals)
    content["daily_average"] = _rounded(
        {k: v / max(1, len(content["days"])) for k, v in week_totals.items()}
    )


def apply_meal_changes(content: dict, meals: list[dict], option: str = "Your choice") -> dict:
    """Returns a copy of a diet plan with the given meals replaced and every total recalculated."""
    updated = copy.deepcopy(content)
    for meal in meals:
        session = find_meal(updated, meal["day"], meal["session"])
        if session is None:
            raise ValueError(f"{meal['day']} {meal['session']} is not in this plan")
        totals = _empty_totals()
        for item in meal["items"]:
            _add(totals, item)
        session["items"] = [{**item, **_rounded(item)} for item in meal["items"]]
        session["option"] = option
        session["totals"] = _rounded(totals)

    _recalculate(updated)
    return updated


def remove_meal(content: dict, day: str, session: str) -> dict:
    """Returns a copy of a diet plan without the given meal, with totals recalculated."""
    if find_meal(content, day, session) is None:
        raise ValueError(f"{day} {session} is not in this plan")
    updated = copy.deepcopy(content)
    for plan_day in updated["days"]:
        if plan_day["day"] == day:
            plan_day["sessions"] = [s for s in plan_day["sessions"] if s["name"] != session]
    _recalculate(updated)
    return updated
