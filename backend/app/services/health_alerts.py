"""In-app alerts that tell a coach when a customer's health details change."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Customer, WorkoutDietPlan
from app.services.plan_generator import unsafe_exercises, unsafe_foods

HEALTH_FIELDS = ("injuries", "dietary_preferences", "medical_conditions")
# notifications.message holds 600 characters.
MAX_MESSAGE = 600
MAX_NAMED = 4


def health_snapshot(customer: Customer) -> dict:
    """The fields alerts watch, taken before an update so the two can be compared."""
    return {field: list(getattr(customer, field) or []) for field in HEALTH_FIELDS}


def _words(value: str | None) -> str:
    return (value or "").replace("_", " ")


def _describe(injury: dict) -> str:
    text = f"{_words(injury.get('body_part'))} ({_words(injury.get('severity'))}, "
    text += f"{_words(injury.get('recovery_status'))})"
    notes = (injury.get("notes") or "").strip()
    return f"{text}: {notes}" if notes else text


def _is_urgent(injury: dict) -> bool:
    return injury.get("severity") == "severe" and injury.get("recovery_status") != "recovered"


def _injury_changes(before: list[dict], after: list[dict]) -> tuple[list[str], bool]:
    """Injuries have no id, so an edited one is matched to the old entry for the same body part."""
    old = list(before)
    new = []
    for injury in after:
        if injury in old:
            old.remove(injury)
        else:
            new.append(injury)

    changes, urgent = [], False
    for injury in new:
        previous = next((o for o in old if o.get("body_part") == injury.get("body_part")), None)
        if previous is None:
            changes.append(f"new injury: {_describe(injury)}")
            urgent = urgent or _is_urgent(injury)
            continue
        old.remove(previous)
        now_recovered = injury.get("recovery_status") == "recovered"
        if now_recovered and previous.get("recovery_status") != "recovered":
            changes.append(f"injury recovered: {_words(injury.get('body_part'))}")
        else:
            changes.append(f"injury updated: {_describe(injury)}")
        # Editing the notes of an injury that was already urgent isn't urgent again.
        urgent = urgent or (_is_urgent(injury) and not _is_urgent(previous))
    changes += [f"injury removed: {_words(o.get('body_part'))}" for o in old]
    return changes, urgent


def _list_changes(label: str, before: list[str], after: list[str]) -> list[str]:
    known, current = {b.casefold() for b in before}, {a.casefold() for a in after}
    added = [_words(a) for a in after if a.casefold() not in known]
    removed = [_words(b) for b in before if b.casefold() not in current]
    changes = [f"new {label}: {', '.join(added)}"] if added else []
    if removed:
        changes.append(f"{label} removed: {', '.join(removed)}")
    return changes


def health_changes(before: dict, after: dict) -> tuple[list[str], bool]:
    """What changed in plain words, and whether the coach should treat it as urgent."""
    changes, urgent = _injury_changes(before["injuries"], after["injuries"])
    conditions = _list_changes(
        "medical condition", before["medical_conditions"], after["medical_conditions"]
    )
    urgent = urgent or any(change.startswith("new") for change in conditions)
    changes += conditions
    changes += _list_changes(
        "allergy or restriction", before["dietary_preferences"], after["dietary_preferences"]
    )
    return changes, urgent


async def _plan_effects(db: AsyncSession, customer: Customer) -> list[str]:
    """Which foods or exercises in the newest plans the updated details rule out."""
    effects = []
    for plan_type, check in (("workout", unsafe_exercises), ("diet", unsafe_foods)):
        plan = await db.scalar(
            select(WorkoutDietPlan)
            .where(
                WorkoutDietPlan.customer_id == customer.id,
                WorkoutDietPlan.plan_type == plan_type,
                WorkoutDietPlan.status == "sent",
            )
            .order_by(WorkoutDietPlan.newest_first())
            .limit(1)
        )
        found = check(plan.content, customer) if plan is not None else []
        if found:
            named = ", ".join(found[:MAX_NAMED]) + (" and more" if len(found) > MAX_NAMED else "")
            effects.append(f"The current {plan_type} plan includes {named}.")
    return effects


async def health_alert(
    db: AsyncSession, customer: Customer, customer_name: str, before: dict
) -> tuple[str, str] | None:
    """(kind, message) for the coach, or None when no health detail really changed."""
    changes, urgent = health_changes(before, health_snapshot(customer))
    if not changes:
        return None

    effects = await _plan_effects(db, customer)
    tail = "".join(f" {effect}" for effect in effects)
    if effects:
        tail += " Regenerate to remove them."
    summary = f"{customer_name} updated their health details: {'; '.join(changes)}."
    # Shorten the list of changes rather than losing the effect on current plans.
    room = MAX_MESSAGE - len(tail)
    if len(summary) > room:
        summary = summary[: room - 1].rstrip() + "…"
    return ("health_urgent" if urgent else "health"), summary + tail
