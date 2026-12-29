"""What the assistant's tools return: facts from the database, as short plain text.

Allowlist, like `app.ai.context`: a value reaches an AI provider only if it is written out
here. No email, phone, date of birth, share code, IDs or free-text notes. Body measurements
are sent as derived values (the health metrics, weight change), never as the measurements
themselves.
"""

import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.context import build_context
from app.db.models import (
    BodyMeasurement,
    Coach,
    Customer,
    CustomerRequest,
    MedicalDocument,
    ProgressLog,
    User,
    WorkoutDietPlan,
)
from app.services.customer_requests import LABELS
from app.services.food_catalog import WEEKDAYS
from app.services.metrics import metrics_for

NO_COACH = "This customer has no coach at the moment."
REQUESTS_SHOWN = 15
_CLOSED = {
    "approved": "approved by the coach",
    "rejected": "declined by the coach",
    "resolved": "answered by the coach",
}
_EXPLANATIONS = (
    ("Overview", "rationale"),
    ("Warm-up", "warm_up"),
    ("Cool-down", "cool_down"),
    ("Progression", "progression"),
)
# What holds for every session, so it is given with one day of the plan as well.
_FOR_EACH_SESSION = ("warm_up", "cool_down")


def profile_text(customer: Customer) -> str:
    """The profile as the plan writer sees it, plus the daily targets the app worked out."""
    facts: dict = build_context(customer).model_dump()
    if customer.weight_kg and customer.height_cm and customer.age is not None:
        metrics = metrics_for(customer)
        facts["daily_targets"] = {
            "calories": metrics["target_calories"],
            **metrics["macros"],
            "maintenance_calories": metrics["tdee"],
            "expected_weekly_weight_change_kg": metrics["calorie_breakdown"]["expected_weekly_change_kg"],
        }
    else:
        facts["daily_targets"] = "not available: the profile is incomplete"
    return json.dumps(facts, indent=1)


def health_metrics_text(customer: Customer) -> str:
    """The results of the app's calculators, as on the My Stats page. The measurements they
    were worked out from are left out."""
    metrics = metrics_for(customer)
    if metrics is None:
        return (
            "The health metrics are not available: the profile is not complete. They need "
            "height, weight, date of birth and gender, entered on the Profile page."
        )
    bmi, calories, body_fat = metrics["bmi"], metrics["calorie_breakdown"], metrics["body_fat"]
    scale = bmi["primary"]
    low, high = metrics["healthy_weight"][scale]
    facts = {
        "bmi": {
            "value": bmi["value"],
            "category": bmi[scale],
            "scale": "Asian cut-offs" if scale == "asian" else "WHO cut-offs",
        },
        "bmr_kcal_a_day": metrics["bmr"],
        "maintenance_calories_tdee": metrics["tdee"],
        "daily_calorie_target": {
            "target": calories["target"],
            "change_for_the_goal": calories["goal_delta"],
            "coach_adjustment": calories["coach_adjustment"],
            "safety_floor": calories["floor"],
            "expected_weekly_weight_change_kg": calories["expected_weekly_change_kg"],
        },
        "daily_macros": metrics["macros"],
        "body_fat": (
            {"percent": body_fat["value"], "category": body_fat["category"]}
            if body_fat
            else "not available: needs waist and neck measurements (and hip for women)"
        ),
        "lean_body_mass_kg": metrics["lean_body_mass"],
        "ideal_weight_kg": metrics["ideal_weight"],
        "healthy_weight_range_kg": f"{low} to {high}",
        "heart_rate": {
            "max_bpm": metrics["heart_rate"]["max"],
            "zones_bpm": {
                zone["name"]: f"{zone['low']} to {zone['high']}" for zone in metrics["heart_rate"]["zones"]
            },
        },
        "safety_notes": [event["detail"] for event in metrics["safety"]],
    }
    return json.dumps(facts, indent=1)


async def latest_plan(
    db: AsyncSession, customer_id: object, plan_type: str, status: str = "sent"
) -> WorkoutDietPlan | None:
    return await db.scalar(
        select(WorkoutDietPlan)
        .where(
            WorkoutDietPlan.customer_id == customer_id,
            WorkoutDietPlan.plan_type == plan_type,
            WorkoutDietPlan.status == status,
        )
        .order_by(WorkoutDietPlan.newest_first())
        .limit(1)
    )


def _explanations(content: dict, keys: tuple[str, ...] | None = None) -> list[str]:
    return [
        f"{label}: {content[key]}"
        for label, key in _EXPLANATIONS
        if content.get(key) and (keys is None or key in keys)
    ]


def _session_lines(session: dict) -> list[str]:
    exercises = "; ".join(
        f"{e['name']} {e['sets']} x {e['reps']}" + (f" ({e['note']})" if e.get("note") else "")
        for e in session.get("exercises", [])
    )
    lines = [f"{session['day']} ({session.get('focus', '')}): {exercises}"]
    if session.get("rationale"):
        lines.append(f"  Why: {session['rationale']}")
    return lines


def _workout_text(content: dict) -> str:
    lines = _explanations(content)
    for session in content.get("days", []):
        lines += _session_lines(session)
    if content.get("notes"):
        lines.append(f"Notes: {content['notes']}")
    return "\n".join(lines)


def _workout_day_text(content: dict, day: str) -> str:
    """One day of the workout plan: its session, or that it is a rest day."""
    sessions = content.get("days", [])
    session = next((s for s in sessions if s["day"] == day), None)
    if session is None:
        training = ", ".join(s["day"] for s in sessions)
        return f"{day} is a rest day: the plan has no session on it. Its training days are {training}."
    return "\n".join(
        [f"The session on {day} only:", *_session_lines(session), *_explanations(content, _FOR_EACH_SESSION)]
    )


def _target_line(content: dict) -> str:
    targets = content["targets"]
    return (
        f"Daily target: {targets['target_calories']} kcal, {targets['protein_g']} g protein, "
        f"{targets['carbs_g']} g carbohydrate, {targets['fat_g']} g fat."
    )


def _meal_lines(day: dict) -> list[str]:
    lines = [f"{day['day']}:"]
    for meal in day.get("sessions", []):
        foods = ", ".join(f"{item['name']} {item['quantity']}" for item in meal.get("items", []))
        name = f"{meal['name']} ({meal['option']})" if meal.get("option") else meal["name"]
        lines.append(f"  {name}: {foods} [{meal.get('totals', {}).get('calories', '?')} kcal]")
    return lines


def _diet_text(content: dict) -> str:
    average = content.get("daily_average", {})
    lines = [
        _target_line(content),
        f"The menu averages {average.get('calories', '?')} kcal and "
        f"{average.get('protein_g', '?')} g protein a day.",
    ]
    for label, key in (("Overview", "rationale"), ("Tips", "tips")):
        if content.get(key):
            lines.append(f"{label}: {content[key]}")
    for day in content.get("days", []):
        lines += _meal_lines(day)
    if content.get("notes"):
        lines.append(f"Notes: {content['notes']}")
    return "\n".join(lines)


def _diet_day_text(content: dict, day: str) -> str:
    """One day of the diet plan: its meals, under the daily target."""
    meals = next((d for d in content.get("days", []) if d["day"] == day), None)
    if meals is None:
        return f"{_target_line(content)}\nThe plan has no meals for {day}."
    return "\n".join([_target_line(content), "The meals of this one day only:", *_meal_lines(meals)])


def plan_text(plan: WorkoutDietPlan, day: str | None = None) -> str:
    """The plan in words: all of it, or one weekday of it."""
    content, workout = plan.content, plan.plan_type == "workout"
    if day is None:
        body = _workout_text(content) if workout else _diet_text(content)
    elif not any(entry.get("day") in WEEKDAYS for entry in content.get("days", [])):
        # A coach can rename the days of a plan ("Day 1"). It cannot be cut by weekday then.
        whole = _workout_text(content) if workout else _diet_text(content)
        body = f"This plan does not name its days by weekday, so all of it is given.\n{whole}"
    else:
        body = _workout_day_text(content, day) if workout else _diet_day_text(content, day)
    return f"{plan.title}\n{body}"


async def customer_plan_text(
    db: AsyncSession, customer: Customer, plan_type: str, day: str | None = None
) -> str:
    """The customer's own view: a plan's contents are released only once they accept it.
    With a weekday, only that day of the plan."""
    plan = await latest_plan(db, customer.id, plan_type)
    if plan is None:
        return f"No {plan_type} plan has been sent yet. The coach creates and sends it."
    if plan.approved_at is None:
        return (
            f"A {plan_type} plan is waiting to be accepted on the {plan_type} plan page. "
            "Its contents are shown after it is accepted."
        )
    return plan_text(plan, day)


async def coach_plan_text(
    db: AsyncSession, customer: Customer, plan_type: str, day: str | None = None
) -> str:
    """The coach's view of a customer's plan, with a note when a newer draft is waiting.
    With a weekday, only that day of the plan."""
    plan = await latest_plan(db, customer.id, plan_type)
    draft = await latest_plan(db, customer.id, plan_type, status="draft")
    parts = []
    if plan is None:
        parts.append(f"No {plan_type} plan has been sent to this customer yet.")
    else:
        accepted = "accepted by the customer" if plan.approved_at else "not yet accepted by the customer"
        parts.append(f"Current {plan_type} plan ({accepted}):\n{plan_text(plan, day)}")
    if draft is not None:
        parts.append(f"There is also a {plan_type} draft waiting for the coach to review and send.")
    return "\n\n".join(parts)


def _average(values: list[float]) -> str:
    return f"{sum(values) / len(values):.1f}" if values else "not logged"


async def _check_in_lines(db: AsyncSession, customer: Customer, days: int) -> list[str]:
    since = date.today() - timedelta(days=days)
    logs = list(
        (
            await db.scalars(
                select(ProgressLog)
                .where(ProgressLog.customer_id == customer.id, ProgressLog.log_date >= since)
                .order_by(ProgressLog.log_date)
            )
        ).all()
    )
    lines = [f"Last {days} days: {len(logs)} daily check-ins."]
    if not logs:
        return lines
    workouts = [log.workout for log in logs if log.workout]
    meals = [meal.get("status") for log in logs for meal in (log.meals or [])]
    return [
        *lines,
        f"Workouts logged: {len(workouts)}, of which completed: "
        f"{sum(bool(w.get('completed')) for w in workouts)}.",
        f"Meals logged: {len(meals)} (followed the plan {meals.count('followed')}, "
        f"ate something else {meals.count('other')}, skipped {meals.count('skipped')}).",
        f"Averages out of 5: mood {_average([log.mood for log in logs if log.mood])}, "
        f"energy {_average([log.energy for log in logs if log.energy])}, "
        f"soreness {_average([log.soreness for log in logs if log.soreness])}.",
        f"Average sleep: {_average([log.sleep_hours for log in logs if log.sleep_hours])} hours.",
    ]


async def _weight_line(db: AsyncSession, customer: Customer, days: int) -> str:
    """The change in weight, not the weight itself."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    weights = (
        await db.execute(
            select(BodyMeasurement.recorded_at, BodyMeasurement.weight_kg)
            .where(
                BodyMeasurement.customer_id == customer.id,
                BodyMeasurement.weight_kg.is_not(None),
                BodyMeasurement.recorded_at >= since,
            )
            .order_by(BodyMeasurement.recorded_at)
        )
    ).all()
    if len(weights) < 2:
        return "Weight: fewer than two weigh-ins in this period, so no change can be worked out."
    change = weights[-1].weight_kg - weights[0].weight_kg
    span = max((weights[-1].recorded_at - weights[0].recorded_at).days, 1)
    return f"Weight: {change:+.1f} kg over {span} days ({len(weights)} weigh-ins)."


async def progress_text(db: AsyncSession, customer: Customer, days: int) -> str:
    """Check-ins and weight change over the last `days` days. Free-text notes are left out."""
    lines = await _check_in_lines(db, customer, days)
    return "\n".join([*lines, await _weight_line(db, customer, days)])


def _or_not_given(value: object) -> object:
    return value if value not in (None, "") else "not given"


async def coach_text(db: AsyncSession, coach_id: object) -> str:
    """What a customer may know about their coach. No contact details, no other customers."""
    row = (
        await db.execute(select(Coach, User).join(User, User.id == Coach.user_id).where(Coach.id == coach_id))
    ).first()
    if row is None:
        return NO_COACH
    coach, user = row
    facts = {
        "name": user.full_name,
        "specialization": _or_not_given(coach.specialization),
        "years_of_experience": _or_not_given(coach.years_experience),
        "about": _or_not_given(coach.bio),
    }
    return json.dumps(facts, indent=1)


async def own_coach_profile_text(db: AsyncSession, coach: Coach) -> str:
    customers = await db.scalar(
        select(func.count()).select_from(Customer).where(Customer.coach_id == coach.id)
    )
    facts = {
        "specialization": _or_not_given(coach.specialization),
        "years_of_experience": _or_not_given(coach.years_experience),
        "about": _or_not_given(coach.bio),
        "customers": customers or 0,
    }
    return json.dumps(facts, indent=1)


async def customers_text(db: AsyncSession, coach: Coach) -> str:
    """The coach's roster: names and goals only."""
    rows = (
        await db.execute(
            select(User.first_name, User.last_name, Customer.primary_goal, Customer.profile_completed)
            .join(User, User.id == Customer.user_id)
            .where(Customer.coach_id == coach.id)
            .order_by(User.first_name, User.last_name)
        )
    ).all()
    if not rows:
        return "This coach has no customers yet."
    return "\n".join(
        f"- {first} {last}".rstrip()
        + f": goal {(goal or 'not set').replace('_', ' ')}"
        + ("" if completed else ", profile not completed")
        for first, last, goal, completed in rows
    )


def request_reference(request: CustomerRequest) -> str:
    """A short name for a request, so it can be pointed at in a conversation."""
    return request.id.hex[:8]


def _request_status(request: CustomerRequest) -> str:
    if request.status != "pending":
        return _CLOSED[request.status]
    return "AI answered, waiting for the coach" if request.ai_answer else "waiting for the coach"


def _request_lines(request: CustomerRequest, for_coach: bool) -> list[str]:
    sender = f" from {request.customer.user.full_name}" if for_coach else ""
    lines = [
        f"Request {request_reference(request)}: {LABELS[request.request_type]}{sender}, "
        f"raised {request.created_at:%d %B %Y}, {_request_status(request)}."
    ]
    if request.description:
        lines.append(f"  Asked: {request.description}")
    for meal in request.requested_meals or []:
        lines.append(f"  Wants {meal['day']} {meal['session']} to be: {', '.join(meal['items'])}")
    # The two kinds of answer are always named, so nobody mistakes one for the other.
    if request.ai_answer:
        lines.append(f"  AI answer: {request.ai_answer}")
    if request.coach_note:
        by_phone = " (given on a phone call)" if request.answered_by_phone else ""
        lines.append(f"  Coach answer{by_phone}: {request.coach_note}")
    return lines


def requests_text(requests: list[CustomerRequest], for_coach: bool) -> str:
    """Requests as text, newest first: what was asked, where it stands, and each answer."""
    if not requests:
        return "There are no requests."
    shown = requests[:REQUESTS_SHOWN]
    lines = [line for request in shown for line in _request_lines(request, for_coach)]
    if len(requests) > len(shown):
        lines.append(f"({len(requests) - len(shown)} older requests are not shown.)")
    return "\n".join(lines)


# --- Medical history ---

_FLAG_WORDS = {"high": "high", "low": "low", "abnormal": "abnormal", "normal": "normal"}
_SOFTWARE_NOTE = (
    "This analysis was made by software from the uploaded file. It can misread a document, "
    "and it is not a diagnosis."
)


def document_reference(document: MedicalDocument) -> str:
    """A short name for a medical document, so it can be pointed at in a conversation."""
    return document.id.hex[:8]


def _document_head(document: MedicalDocument) -> str:
    record = document.analysis
    dated = f", dated {record['report_date']}" if record.get("report_date") else ""
    return (
        f"Document {document_reference(document)}: {record['document_type']}{dated} "
        f"(file {document.file_name}, added {document.created_at:%d %B %Y})."
    )


def _listed(label: str, items: list[str]) -> list[str]:
    return [f"  {label}: {'; '.join(items)}"] if items else []


def _protected(record: dict) -> list[str]:
    areas = [area.replace("_", " ") for area in record.get("protect_areas", [])]
    return _listed("Body areas new workout plans leave out exercises for", areas)


def _precaution_lines(record: dict) -> list[str]:
    return [
        *_listed("Conditions the document states", record.get("conditions", [])),
        *_listed("Training precautions", record.get("exercise_precautions", [])),
        *_listed("Eating precautions", record.get("diet_precautions", [])),
        *_protected(record),
    ]


def medical_history_text(documents: list[MedicalDocument]) -> str:
    """Every document in short: what it is, its summary, and the precautions."""
    if not documents:
        return (
            "No medical document has been uploaded. One can be added with the paperclip in "
            "the chat, or on the Profile page under Medical documents."
        )
    lines: list[str] = []
    for document in documents:
        record = document.analysis
        lines += [_document_head(document), f"  Summary: {record['summary']}", *_precaution_lines(record)]
    return "\n".join([*lines, _SOFTWARE_NOTE])


def _finding_line(finding: dict) -> str:
    line = f"    {finding['name']}: {finding.get('value') or 'not given'}"
    if finding.get("reference_range"):
        line += f" (reference range {finding['reference_range']})"
    flag = _FLAG_WORDS.get(finding.get("flag", ""))
    return f"{line} [{flag}]" if flag else line


def medical_document_text(document: MedicalDocument) -> str:
    """One document in full: every finding, and what is written on it."""
    record = document.analysis
    lines = [_document_head(document), f"  Summary: {record['summary']}"]
    if record.get("findings"):
        lines += ["  Findings:", *(_finding_line(finding) for finding in record["findings"])]
    lines += _listed("Conditions the document states", record.get("conditions", []))
    lines += _listed("Medicines as written on it", record.get("medicines", []))
    lines += _listed("Doctor's advice as written on it", record.get("doctor_advice", []))
    lines += _listed("Training precautions", record.get("exercise_precautions", []))
    lines += _listed("Eating precautions", record.get("diet_precautions", []))
    lines += _protected(record)
    return "\n".join([*lines, f"  {_SOFTWARE_NOTE}"])
