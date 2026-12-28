from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BodyMeasurement, Customer, User
from app.services.weekly_review import ensure_weekly_review

BODY_FIELDS = ("weight_kg", "height_cm", "waist_cm", "neck_cm", "hip_cm")


def body_values(customer: Customer) -> dict[str, float | None]:
    return {field: getattr(customer, field) for field in BODY_FIELDS}


def measurement_from(
    customer: Customer, values: dict[str, float | None], recorded_at: datetime | None = None
) -> BodyMeasurement | None:
    """Builds a log entry for the non-empty values, or None when there is nothing to log."""
    logged = {field: values.get(field) for field in BODY_FIELDS}
    if all(value is None for value in logged.values()):
        return None
    return BodyMeasurement(
        customer_id=customer.id,
        recorded_at=recorded_at or datetime.now(timezone.utc),
        **logged,
    )


def changed_values(
    before: dict[str, float | None], after: dict[str, float | None]
) -> dict[str, float | None]:
    return {field: after[field] for field in BODY_FIELDS if after[field] != before[field]}


def _as_utc(moment: datetime) -> datetime:
    # SQLite returns naive datetimes in tests; Postgres returns aware ones.
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


async def log_measurement(
    db: AsyncSession,
    user: User,
    customer: Customer,
    values: dict[str, float | None],
    recorded_at: datetime | None = None,
) -> BodyMeasurement:
    """Saves a log entry for the values given (already checked; at least one is set) and
    commits. Used by the measurements API and by the chat assistant."""
    entry = measurement_from(customer, values, recorded_at)
    latest = await db.scalar(
        select(func.max(BodyMeasurement.recorded_at)).where(BodyMeasurement.customer_id == customer.id)
    )
    # Back-dated entries fill in history without overwriting the current profile.
    if latest is None or _as_utc(entry.recorded_at) >= _as_utc(latest):
        for field in BODY_FIELDS:
            if values.get(field) is not None:
                setattr(customer, field, values[field])

    db.add(entry)
    await db.commit()
    # A weigh-in can complete the week a review needs.
    if await ensure_weekly_review(db, customer, user.full_name):
        await db.commit()
    await db.refresh(entry)
    return entry
