"""Ending the link between a coach and a customer, whoever initiates it."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Coach, Customer, CustomerRequest, Notification, WorkoutDietPlan
from app.services.health_alerts import health_alert


async def end_coaching(
    db: AsyncSession, customer: Customer, coach_id: uuid.UUID, note: str
) -> None:
    """Unlinks the customer and closes requests still waiting on that coach.

    The customer keeps their plans and history, and can share their code with a new coach.
    """
    customer.coach_id = None
    pending = await db.scalars(
        select(CustomerRequest).where(
            CustomerRequest.customer_id == customer.id,
            CustomerRequest.coach_id == coach_id,
            CustomerRequest.status == "pending",
        )
    )
    now = datetime.now(timezone.utc)
    for request in pending:
        request.status = "rejected"
        request.coach_note = note
        request.resolved_at = now

    # Unsent drafts were this coach's work in progress; no one else may send or see them.
    await db.execute(
        update(WorkoutDietPlan)
        .where(
            WorkoutDietPlan.customer_id == customer.id,
            WorkoutDietPlan.coach_id == coach_id,
            WorkoutDietPlan.status == "draft",
        )
        .values(status="discarded")
    )

    # The coach loses access to health data, so it can't stay readable in their old alerts.
    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == coach_id))
    await db.execute(
        update(Notification)
        .where(
            Notification.user_id == coach_user_id,
            Notification.customer_id == customer.id,
            Notification.kind != "general",
        )
        .values(kind="general", message="Health details removed because coaching ended.")
    )


async def record_profile_change(
    db: AsyncSession,
    customer: Customer,
    customer_name: str,
    *,
    first_time: bool,
    health_before: dict | None = None,
) -> None:
    """FR-1.8: lets the coach know the customer's plans may need regenerating.

    When injuries, allergies or medical conditions changed since `health_before`, the coach
    gets a health alert saying what changed instead of the general message.
    """
    if not first_time:
        customer.profile_updated_at = datetime.now(timezone.utc)
    if customer.coach_id is None:
        return

    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    alert = (
        await health_alert(db, customer, customer_name, health_before)
        if health_before is not None
        else None
    )
    messages = []
    if first_time:
        messages.append(
            ("general", f"{customer_name} completed their profile. You can now build their plans.")
        )
    elif alert is None:
        messages.append(
            (
                "general",
                f"{customer_name} updated their profile. Review their plans and regenerate "
                "them if needed.",
            )
        )
    if alert is not None:
        messages.append(alert)
    for kind, message in messages:
        db.add(
            Notification(
                user_id=coach_user_id, customer_id=customer.id, kind=kind, message=message
            )
        )
