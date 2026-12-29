"""Requests a customer raises with their coach, and what the coach does with them.

Used by the Requests API and by the chat assistant's tools, so both follow the same rules.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.db.models import Coach, Customer, CustomerRequest, Notification, User, WorkoutDietPlan
from app.services.plan_generator import find_meal, meal_diff

MAX_NOTICE = 600  # notifications.message holds this many characters

LABELS = {
    "meal": "meal request",
    "workout": "workout change request",
    "diet": "diet change request",
    "injury": "injury report",
    "query": "question",
    "safety": "safety concern",
}
# Requests about a customer's health or safety. The coach is told with a health alert, and
# they need an answer: they cannot be declined.
NEED_AN_ANSWER = ("query", "injury", "safety")
CREATED = {
    "meal": "sent a meal request",
    "workout": "requested a workout change",
    "diet": "requested a diet change",
    "injury": "reported an injury",
    "query": "asked a question",
    "safety": "raised a safety concern",
}
RESOLVED = {"approved": "approved", "rejected": "declined", "resolved": "responded to"}

LOADS = (
    joinedload(CustomerRequest.customer).joinedload(Customer.user),
    joinedload(CustomerRequest.plan),
    selectinload(CustomerRequest.calls),
)


class RequestError(Exception):
    """A request cannot be made or changed. The message is written for the person; the
    status code is what the API answers with."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


# --- Raising a request ---


def require_coach(customer: Customer) -> uuid.UUID:
    if customer.coach_id is None:
        raise RequestError("You need a coach before you can send requests")
    return customer.coach_id


def plain_request(customer: Customer, request_type: str, description: str) -> CustomerRequest:
    """A workout change, a diet change, an injury report or a question."""
    return CustomerRequest(
        customer_id=customer.id,
        coach_id=require_coach(customer),
        request_type=request_type,
        status="pending",
        description=description,
        coach_note="",
    )


async def meal_request(
    db: AsyncSession,
    customer: Customer,
    plan: WorkoutDietPlan | None,
    meals: list[dict],
    description: str,
) -> CustomerRequest:
    """A request to change meals of the customer's diet plan. Each meal is
    {"day", "session", "items": [food names]}. The customer names foods only; the coach sets
    portions and nutrition when approving."""
    if plan is None or plan.customer_id != customer.id or plan.status != "sent":
        raise RequestError("Plan not found", 404)
    if plan.plan_type != "diet":
        raise RequestError("Only diet plans can be edited")
    if plan.approved_at is None:
        raise RequestError("Accept the plan before editing it")
    coach_id = require_coach(customer)

    changed = []
    for meal in meals:
        session = find_meal(plan.content, meal["day"], meal["session"])
        if session is None:
            raise RequestError(f"{meal['day']} {meal['session']} is not in this plan")
        _, added, removed = meal_diff(session["items"], meal["items"])
        if added or removed:
            changed.append({**meal, "added": added, "removed": removed})
    if not changed:
        raise RequestError("None of these meals were changed")

    waiting = await db.scalar(
        select(CustomerRequest.id).where(
            CustomerRequest.plan_id == plan.id, CustomerRequest.status == "pending"
        )
    )
    if waiting is not None:
        raise RequestError("You already have a meal request waiting for your coach", 409)

    return CustomerRequest(
        customer_id=customer.id,
        coach_id=coach_id,
        plan_id=plan.id,
        request_type="meal",
        status="pending",
        requested_meals=changed,
        description=description.strip(),
        coach_note="",
    )


async def raise_request(
    db: AsyncSession,
    user: User,
    customer: Customer,
    request: CustomerRequest,
    coach_notice: str | None = None,
    customer_notice: str | None = None,
    urgent: bool = False,
) -> None:
    """Saves the request and notifies the coach and the customer. The caller commits.

    `coach_notice` and `customer_notice` replace the usual one-line notifications.
    `urgent` marks the coach's notification as one to act on at once.
    """
    db.add(request)
    await db.flush()

    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    notice = coach_notice or f"{user.full_name} {CREATED[request.request_type]}"
    about_health = request.request_type in ("injury", "safety")
    db.add_all(
        [
            Notification(
                user_id=coach_user_id,
                request_id=request.id,
                customer_id=customer.id,
                kind="health_urgent" if urgent else "health" if about_health else "general",
                message=notice[:MAX_NOTICE],
            ),
            Notification(
                user_id=user.id,
                request_id=request.id,
                message=customer_notice or f"Your {LABELS[request.request_type]} was sent to your coach",
            ),
        ]
    )


# --- Finding requests ---


async def load_request(db: AsyncSession, request_id: uuid.UUID) -> CustomerRequest | None:
    return await db.scalar(
        select(CustomerRequest)
        .where(CustomerRequest.id == request_id)
        .options(*LOADS)
        .execution_options(populate_existing=True)
    )


async def requests_of(
    db: AsyncSession, user: User, limit: int | None = None, only_pending: bool = False
) -> list[CustomerRequest]:
    """A coach's customers' requests, or a customer's own. Newest first."""
    query = select(CustomerRequest).options(*LOADS).order_by(CustomerRequest.created_at.desc())
    if only_pending:
        query = query.where(CustomerRequest.status == "pending")
    if user.coach is not None:
        query = query.where(CustomerRequest.coach_id == user.coach.id)
    elif user.customer is not None:
        query = query.where(CustomerRequest.customer_id == user.customer.id)
    else:
        return []
    if limit is not None:
        query = query.limit(limit)
    return list((await db.scalars(query)).all())


# --- The coach's side ---


async def pending_for_coach(db: AsyncSession, coach: Coach, request_id: uuid.UUID) -> CustomerRequest:
    """A request this coach may still respond to."""
    request = await load_request(db, request_id)
    # The customer may have moved to another coach since asking.
    if request is None or request.coach_id != coach.id or request.customer.coach_id != coach.id:
        raise RequestError("Request not found", 404)
    if request.status != "pending":
        raise RequestError("This request was already reviewed", 409)
    return request


def close_request(
    db: AsyncSession, request: CustomerRequest, coach_user: User, new_status: str, note: str
) -> None:
    """Records the coach's decision and tells the customer. The caller commits."""
    request.status = new_status
    request.coach_note = note.strip()
    request.resolved_at = datetime.now(timezone.utc)
    db.add(
        Notification(
            user_id=request.customer.user_id,
            request_id=request.id,
            message=f"{coach_user.full_name} {RESOLVED[new_status]} your {LABELS[request.request_type]}",
        )
    )


def answer_request(
    db: AsyncSession, request: CustomerRequest, coach_user: User, note: str, by_phone: bool = False
) -> None:
    """The coach's own answer to a workout change, a diet change, an injury report, a
    safety concern or a question. `by_phone`: the coach gave it to the voice agent on a
    call, and it was written down from what they said."""
    if request.request_type == "meal":
        raise RequestError("Meal requests need nutrition values to be approved")
    if not note.strip():
        raise RequestError("Add a response for your customer")
    close_request(db, request, coach_user, "resolved", note)
    request.answered_by_phone = by_phone


def decline_request(db: AsyncSession, request: CustomerRequest, coach_user: User, note: str) -> None:
    if request.request_type in NEED_AN_ANSWER:
        raise RequestError("Questions, injury reports and safety concerns need a response, not a decline")
    close_request(db, request, coach_user, "rejected", note)
