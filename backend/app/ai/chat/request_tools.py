"""The assistant's tools for requests: a customer sends and follows them, a coach reads,
answers and declines them.

They follow the rules of the Requests page (app/services/customer_requests.py). Every
change is saved at once and noted on the scope, so the person is told about it even when
the rest of the answer is lost.

Injuries are not sent from here: `report_injury` in tools.py alerts the coach by itself.
Meal requests are approved on the Requests page only, where the coach sets the portions.
"""

from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat import lookups
from app.ai.chat.scope import ChatScope, ChatTool, make_tool
from app.db.models import Coach, Customer, CustomerRequest
from app.schemas.user import MAX_ITEMS_PER_MEAL, FoodName
from app.services import customer_requests as requests
from app.services.customer_requests import RequestError
from app.services.food_catalog import SESSIONS, WEEKDAYS
from app.services.plan_generator import find_meal

# The most requests one customer's chats may send in a day. Injury alerts have their own limit.
REQUESTS_PER_DAY = 10
_KINDS = {"workout_change": "workout", "diet_change": "diet", "question": "query"}
_MEALS_ON_THE_PAGE = (
    "A meal request cannot be approved from the chat: the coach sets the portions and "
    "nutrition on the Requests page. It can be declined here."
)


class _NewRequest(BaseModel):
    kind: Literal["workout_change", "diet_change", "question"] = Field(
        description="workout_change: they want their training changed. "
        "diet_change: they want their diet changed as a whole (a swap in one meal is "
        "request_meal_change). question: anything else they want their coach to answer."
    )
    description: str = Field(
        description="What the customer asks, complete enough to be understood without this conversation",
        min_length=5,
        max_length=1000,
    )


class _MealChange(BaseModel):
    day: Literal[tuple(WEEKDAYS)]  # type: ignore[valid-type]
    meal: Literal[tuple(SESSIONS)]  # type: ignore[valid-type]
    add: list[FoodName] = Field(
        default_factory=list, description="Foods to add to that meal. Names only, no portions.", max_length=12
    )
    remove: list[FoodName] = Field(
        default_factory=list,
        description="Foods to take out of that meal, named as they are in the diet plan",
        max_length=12,
    )
    note: str = Field(default="", description="The customer's reason, if they gave one", max_length=1000)


class _RequestList(BaseModel):
    show: Literal["open", "all"] = Field(
        default="open", description="open: still waiting for the coach. all: the closed ones too."
    )


class _Answer(BaseModel):
    reference: str = Field(
        description="The request's reference from list_requests, such as 3fa85f64", min_length=6, max_length=40
    )
    answer: str = Field(
        description="The coach's answer to the customer: the coach's own words, or a draft the "
        "coach approved in this conversation. Never an answer of your own.",
        min_length=2,
        max_length=500,
    )


class _Decline(BaseModel):
    reference: str = Field(
        description="The request's reference from list_requests, such as 3fa85f64", min_length=6, max_length=40
    )
    reason: str = Field(
        default="", description="The coach's reason, in the coach's words. Empty if they gave none.", max_length=500
    )


# --- A customer's requests ---


async def _sent_today(db: AsyncSession, customer: Customer) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(CustomerRequest)
        .where(
            CustomerRequest.customer_id == customer.id,
            # Not what the assistant raised by itself: injury reports and safety concerns.
            CustomerRequest.request_type.notin_(("injury", "safety")),
            CustomerRequest.created_at >= datetime.now(timezone.utc) - timedelta(days=1),
        )
    )
    return count or 0


async def _send(scope: ChatScope, customer: Customer, request: CustomerRequest) -> str:
    """Saves a request and notifies the coach. Returns the request's reference."""
    if await _sent_today(scope.db, customer) >= REQUESTS_PER_DAY:
        raise RequestError(
            "No more requests can be sent from the chat today. The Requests page can still be used."
        )
    await requests.raise_request(scope.db, scope.user, customer, request)
    await scope.db.commit()
    reference = lookups.request_reference(request)
    label = requests.LABELS[request.request_type]
    scope.changes.append(f"Your {label} was sent to your coach (request {reference}).")
    return reference


def _key(food: str) -> str:
    return food.strip().lower()


def _changed_meal(current: list[str], add: list[str], remove: list[str]) -> list[str]:
    """The meal's foods after the change."""
    in_meal = {_key(name) for name in current}
    unknown = [food for food in remove if _key(food) not in in_meal]
    if unknown:
        raise RequestError(f"{', '.join(unknown)} is not in that meal. It has: {', '.join(current)}.")
    removed = {_key(food) for food in remove}
    kept = [name for name in current if _key(name) not in removed]
    added = [food for food in dict.fromkeys(add) if _key(food) not in in_meal or _key(food) in removed]
    wanted = [*kept, *added]
    if not wanted:
        raise RequestError("A meal cannot be left empty. Ask what they want to eat instead.")
    if len(wanted) > MAX_ITEMS_PER_MEAL:
        raise RequestError(f"A meal can have at most {MAX_ITEMS_PER_MEAL} foods.")
    return wanted


def customer_request_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    """For a customer who has a coach."""
    db = scope.db
    sent: set[str] = set()  # one request of each kind for one message

    async def list_my_requests() -> str:
        return lookups.requests_text(await requests.requests_of(db, scope.user), for_coach=False)

    async def send_request(kind: str, description: str) -> str:
        if kind in sent:
            return "That was already sent while answering this message. Do not send it again."
        try:
            request = requests.plain_request(customer, _KINDS[kind], " ".join(description.split()))
            reference = await _send(scope, customer, request)
        except RequestError as error:
            return f"The request was not sent. {error}"
        sent.add(kind)
        if kind == "question":
            scope.questions.append(request)
            return (
                f"The question was sent to the coach (request {reference}). Tell the customer. "
                "Then answer the question yourself as well as you can: your answer is saved on "
                "the request as the AI answer, and the coach replies after it."
            )
        return (
            f"The {requests.LABELS[request.request_type]} was sent to the coach (request {reference}). "
            "Tell the customer. The coach decides; do not promise the change."
        )

    async def request_meal_change(
        day: str, meal: str, add: list[str] | None = None, remove: list[str] | None = None, note: str = ""
    ) -> str:
        if "meal" in sent:
            return "A meal request was already sent while answering this message."
        plan = await lookups.latest_plan(db, customer.id, "diet")
        if plan is None:
            return "No diet plan has been sent yet, so there is no meal to change."
        if plan.approved_at is None:
            return "The diet plan has to be accepted on the diet plan page before a meal can be changed."
        current = find_meal(plan.content, day, meal)
        if current is None:
            return f"{day} {meal} is not in the diet plan."
        try:
            foods = _changed_meal([item["name"] for item in current["items"]], add or [], remove or [])
            wanted = [{"day": day, "session": meal, "items": foods}]
            request = await requests.meal_request(db, customer, plan, wanted, note)
            reference = await _send(scope, customer, request)
        except RequestError as error:
            return f"The meal request was not sent. {error}"
        sent.add("meal")
        return (
            f"The meal request was sent to the coach (request {reference}): {day} {meal} would be "
            f"{', '.join(foods)}. Tell the customer. The coach sets the portions and approves or "
            "declines it; the plan does not change until then."
        )

    return [
        make_tool(
            "list_my_requests",
            "Everything the customer has asked their coach: meal requests, workout and diet change "
            "requests, injury reports, safety concerns and questions, with where each stands, the AI "
            "answer and the coach answer.",
            "Looking at your requests",
            list_my_requests,
        ),
        make_tool(
            "send_request",
            "Send the coach a request from the customer: a change to their training, a change to "
            "their diet as a whole, or a question. Only when the customer asks for it to be sent. "
            "Not for an injury (report_injury) and not for a swap in one meal (request_meal_change).",
            "Sending your request to your coach",
            send_request,
            _NewRequest,
        ),
        make_tool(
            "request_meal_change",
            "Ask the coach to change one meal of the customer's diet plan. Read the diet plan first. "
            "Give the day, the meal, and the foods to add and to take out.",
            "Sending your meal request to your coach",
            request_meal_change,
            _MealChange,
        ),
    ]


# --- A coach's side ---


async def _waiting(scope: ChatScope, coach: Coach, reference: str) -> CustomerRequest:
    """The coach's own open request with this reference. Looked for among this coach's
    requests only, so another coach's request cannot be named."""
    wanted = reference.strip().lstrip("#").replace("-", "").lower()
    found = await requests.requests_of(scope.db, scope.user) if len(wanted) >= 6 else []
    matches = [request for request in found if request.id.hex.startswith(wanted)]
    if not matches:
        raise RequestError("No request has that reference. Use list_requests to see the references.")
    if len(matches) > 1:
        raise RequestError("More than one request starts with that reference. Use the full one.")
    return await requests.pending_for_coach(scope.db, coach, matches[0].id)


def coach_request_tools(scope: ChatScope, coach: Coach) -> list[ChatTool]:
    db, user = scope.db, scope.user

    async def list_requests(show: str = "open") -> str:
        found = await requests.requests_of(db, user, only_pending=show == "open")
        # Not those of a customer who has since left this coach.
        current = [request for request in found if request.customer.coach_id == coach.id]
        if not current and show == "open":
            return "No requests are waiting for the coach."
        return lookups.requests_text(current, for_coach=True)

    async def answer_request(reference: str, answer: str) -> str:
        try:
            request = await _waiting(scope, coach, reference)
            if request.request_type == "meal":
                return _MEALS_ON_THE_PAGE
            requests.answer_request(db, request, user, answer)
        except RequestError as error:
            return f"The answer was not sent. {error}"
        await db.commit()
        name, label = request.customer.user.full_name, requests.LABELS[request.request_type]
        scope.changes.append(
            f"Your answer to {name}'s {label} was sent (request {lookups.request_reference(request)})."
        )
        return (
            f"The answer was sent to {name} and the request is closed. They see it as the coach "
            "answer. Tell the coach what was sent and to whom."
        )

    async def decline_request(reference: str, reason: str = "") -> str:
        try:
            request = await _waiting(scope, coach, reference)
            requests.decline_request(db, request, user, reason)
        except RequestError as error:
            return f"The request was not declined. {error}"
        await db.commit()
        name, label = request.customer.user.full_name, requests.LABELS[request.request_type]
        scope.changes.append(f"{name}'s {label} was declined (request {lookups.request_reference(request)}).")
        return f"{name}'s {label} was declined and they were told. Tell the coach."

    return [
        make_tool(
            "list_requests",
            "What the coach's customers have asked: meal requests, workout and diet change requests, "
            "injury reports, safety concerns and questions, with each one's reference, who sent it, "
            "where it stands, the AI answer and the coach answer.",
            "Looking at your requests",
            list_requests,
            _RequestList,
        ),
        make_tool(
            "answer_request",
            "Send the coach's answer to a customer's workout or diet change request, injury report, "
            "safety concern or question, and close it. Only when the coach tells you to, with the "
            "coach's own words.",
            "Sending your answer",
            answer_request,
            _Answer,
        ),
        make_tool(
            "decline_request",
            "Decline a customer's workout change request, diet change request or meal request. Only "
            "when the coach tells you to.",
            "Declining the request",
            decline_request,
            _Decline,
        ),
    ]
