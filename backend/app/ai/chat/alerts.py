"""Alerts the chat assistant sends to a customer's coach without being asked.

- An injury or pain the customer reports becomes an injury request on the coach's Requests
  page, with the assistant's answer attached. It stays open until the coach responds.
- A message that describes a possible emergency, and a question about a dangerous practice
  (a guardrail stopped it), each become a "safety concern" request, with what the customer
  was told attached. It also stays open until the coach responds.

The coach is phoned about each of these as well, if they agreed to calls
(`app/services/coach_calls.py`).
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.params import params
from app.db.models import Customer, CustomerRequest, User
from app.services.customer_requests import raise_request

# The most alerts of each kind one customer's chats may send their coach in a day.
ALERTS_PER_DAY = 3
ACKNOWLEDGEMENT = "An alert about this has been sent to your coach."
_DESCRIPTION_CHARS = 1000  # customer_requests.description holds this many characters
# For each kind of safety concern: how the request's description opens (the coach and the
# customer both read it, so it speaks of neither), what the coach's notification says after
# the customer's name, and what the customer's says.
_CONCERNS = {
    "emergency": (
        "A chat message that may describe a medical emergency",
        "sent the chat assistant a message that may describe a medical emergency. "
        "They were told to call 112. Please check on them.",
        "Your coach was alerted about your message. If you are in danger, call 112 now.",
    ),
    "dangerous_practice": (
        "A chat question about a practice that can be dangerous",
        "asked the chat assistant about a risky practice: drugs taken to lose fat or build muscle, "
        "or an extreme way of losing weight. The assistant did not advise on it. Please talk to them.",
        "Your coach was told about your question, so that they can help you.",
    ),
}
# An emergency message may be about self-harm, so its words are never passed on.
_NOT_QUOTED = "The message itself is not shown here."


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


async def _concerns_raised_today(db: AsyncSession, customer: Customer, opening: str) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(CustomerRequest)
        .where(
            CustomerRequest.customer_id == customer.id,
            CustomerRequest.request_type == "safety",
            CustomerRequest.description.startswith(opening, autoescape=True),
            CustomerRequest.created_at >= _a_day_ago(),
        )
    )
    return count or 0


async def report_safety_concern(
    db: AsyncSession, user: User, customer: Customer, kind: str, words: str, reply: str
) -> CustomerRequest | None:
    """Raises a safety concern with the coach: `kind` is "emergency" or "dangerous_practice".
    `words` is the customer's message, and `reply` is what they were told, which the coach
    reads as the AI answer. None when the customer has no coach, or the coach has already
    had the day's alerts of this kind. Saved at once.

    A question about a dangerous practice is quoted if `alert_coach_with_words` is on. An
    emergency never is.
    """
    opening, coach_notice, customer_notice = _CONCERNS[kind]
    if customer.coach_id is None or await _concerns_raised_today(db, customer, opening) >= ALERTS_PER_DAY:
        return None
    if kind == "dangerous_practice" and params.chat.guardrails.alert_coach_with_words:
        description = f'{opening}: "{" ".join(words.split())}"'
    else:
        description = f"{opening}. {_NOT_QUOTED}"
    request = CustomerRequest(
        customer_id=customer.id,
        coach_id=customer.coach_id,
        request_type="safety",
        status="pending",
        description=description[:_DESCRIPTION_CHARS],
        coach_note="",
        ai_answer=reply,
    )
    await raise_request(
        db,
        user,
        customer,
        request,
        coach_notice=f"{user.full_name} {coach_notice}",
        customer_notice=customer_notice,
        urgent=kind == "emergency",
    )
    await db.commit()
    return request