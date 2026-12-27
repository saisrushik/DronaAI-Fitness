"""Alerts the chat assistant sends to a customer's coach without being asked.

- An injury or pain the customer reports becomes an injury request on the coach's Requests
  page, with the assistant's answer attached. It stays open until the coach responds.
- A message that describes a possible emergency becomes an urgent notification.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Coach, Customer, CustomerRequest, Notification, User
from app.services.customer_requests import MAX_NOTICE, raise_request

# The most alerts of each kind one customer's chats may send their coach in a day.
ALERTS_PER_DAY = 3
ACKNOWLEDGEMENT = "An alert about this has been sent to your coach."
_EMERGENCY_NOTICE = (
    "sent the chat assistant a message that may describe a medical emergency. "
    "They were told to call 112. Please check on them."
)


def _a_day_ago() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=1)


async def injuries_reported_today(db: AsyncSession, customer: Customer) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(CustomerRequest)
        .where(
            CustomerRequest.customer_id == customer.id,
            CustomerRequest.request_type == "injury",
            CustomerRequest.created_at >= _a_day_ago(),
        )
    )
    return count or 0


async def report_injury(
    db: AsyncSession, user: User, customer: Customer, description: str
) -> CustomerRequest | None:
    """Raises an injury request with the coach. None when the customer has no coach, or the
    coach has already had the day's alerts. Saved at once, so the coach hears about it even
    if the rest of the answer is lost."""
    if customer.coach_id is None or await injuries_reported_today(db, customer) >= ALERTS_PER_DAY:
        return None
    description = " ".join(description.split())
    request = CustomerRequest(
        customer_id=customer.id,
        coach_id=customer.coach_id,
        request_type="injury",
        status="pending",
        description=description[:1000],
        coach_note="",
    )
    notice = f"{user.full_name} reported an injury to the chat assistant: {description}"
    await raise_request(db, user, customer, request, coach_notice=notice)
    await db.commit()
    return request


async def attach_answer(db: AsyncSession, request: CustomerRequest, answer: str) -> None:
    """Records what the assistant told the customer, for the coach to read."""
    request.ai_answer = answer
    await db.commit()


async def report_emergency(db: AsyncSession, user: User, customer: Customer) -> bool:
    """Sends the coach an urgent notification. The customer's words are not quoted: the
    message may be about self-harm. False when there is no coach or the day's alerts are used."""
    if customer.coach_id is None:
        return False
    sent = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.customer_id == customer.id,
            Notification.kind == "health_urgent",
            Notification.created_at >= _a_day_ago(),
            Notification.message.contains(_EMERGENCY_NOTICE[:40]),
        )
    )
    if (sent or 0) >= ALERTS_PER_DAY:
        return False
    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    message = f"{user.full_name} {_EMERGENCY_NOTICE}"
    db.add(
        Notification(
            user_id=coach_user_id, customer_id=customer.id, kind="health_urgent", message=message[:MAX_NOTICE]
        )
    )
    await db.commit()
    return True