"""Raising a request with the coach: the request is saved and both sides are notified."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Coach, Customer, CustomerRequest, Notification, User

MAX_NOTICE = 600  # notifications.message holds this many characters

LABELS = {
    "meal": "meal request",
    "workout": "workout change request",
    "injury": "injury report",
    "query": "question",
}
CREATED = {
    "meal": "sent a meal request",
    "workout": "requested a workout change",
    "injury": "reported an injury",
    "query": "asked a question",
}


async def raise_request(
    db: AsyncSession,
    user: User,
    customer: Customer,
    request: CustomerRequest,
    coach_notice: str | None = None,
) -> None:
    """Saves the request and notifies the coach and the customer. The caller commits.

    `coach_notice` replaces the usual one-line notification to the coach.
    """
    db.add(request)
    await db.flush()

    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    notice = coach_notice or f"{user.full_name} {CREATED[request.request_type]}"
    db.add_all(
        [
            Notification(
                user_id=coach_user_id,
                request_id=request.id,
                customer_id=customer.id,
                kind="health" if request.request_type == "injury" else "general",
                message=notice[:MAX_NOTICE],
            ),
            Notification(
                user_id=user.id,
                request_id=request.id,
                message=f"Your {LABELS[request.request_type]} was sent to your coach",
            ),
        ]
    )