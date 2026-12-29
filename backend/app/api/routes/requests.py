"""Requests customers raise with their coach, and the coach's responses to them.

The rules live in `app.services.customer_requests`, which the chat assistant uses as well.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_current_coach, get_current_customer, get_current_user
from app.db.models import Coach, Customer, CustomerRequest, User, WorkoutDietPlan
from app.db.session import get_db, get_session_factory
from app.schemas.user import (
    CallSummary,
    CoachResponse,
    CustomerRequestCreate,
    CustomerRequestResponse,
    DietChangeApproval,
    MealRequestCreate,
)
from app.services import coach_calls
from app.services import customer_requests as requests
from app.services.customer_requests import RequestError
from app.services.plan_generator import apply_meal_changes, find_meal, meal_diff

router = APIRouter(prefix="/requests", tags=["requests"])


def _refused(error: RequestError) -> HTTPException:
    return HTTPException(error.status_code, str(error))


def _requested_meals(request: CustomerRequest) -> list[dict] | None:
    """While pending, diffs each meal against the current plan so the coach sees only changes."""
    if request.requested_meals is None or request.status != "pending" or request.plan is None:
        return request.requested_meals
    meals = []
    for meal in request.requested_meals:
        session = find_meal(request.plan.content, meal["day"], meal["session"])
        if session is None:
            meals.append({**meal, "kept": [], "added": meal["items"], "removed": []})
            continue
        kept, added, removed = meal_diff(session["items"], meal["items"])
        meals.append({**meal, "kept": [i["name"] for i in kept], "added": added, "removed": removed})
    return meals


def _call(request: CustomerRequest) -> CallSummary | None:
    """The latest phone call to the coach about this request."""
    if not request.calls:
        return None
    call = request.calls[-1]
    attempts = sum(earlier.status != "not_placed" for earlier in request.calls)
    return CallSummary(
        status=call.status, outcome=call.outcome, note=call.note, at=call.created_at, attempts=max(attempts, 1)
    )


def _response(request: CustomerRequest, for_coach: bool = False) -> CustomerRequestResponse:
    return CustomerRequestResponse(
        id=request.id,
        customer_id=request.customer_id,
        customer_name=request.customer.user.full_name,
        plan_id=request.plan_id,
        plan_title=request.plan.title if request.plan else None,
        request_type=request.request_type,
        status=request.status,
        description=request.description,
        requested_meals=_requested_meals(request),
        approved_meals=request.approved_meals,
        coach_note=request.coach_note,
        ai_answer=request.ai_answer,
        answered_by_phone=request.answered_by_phone,
        call=_call(request) if for_coach else None,
        created_at=request.created_at,
        resolved_at=request.resolved_at,
    )


async def _saved(db: AsyncSession, request: CustomerRequest, for_coach: bool = False) -> CustomerRequestResponse:
    await db.commit()
    return _response(await requests.load_request(db, request.id), for_coach)


@router.get("", response_model=list[CustomerRequestResponse])
async def list_requests(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> list[CustomerRequestResponse]:
    for_coach = user.coach is not None
    # A phone call whose result never arrived is asked after first, so that a reply the
    # coach gave on it is shown. In a session of its own: see `catch_up`.
    async with session_factory() as own:
        await coach_calls.catch_up(own, user.coach, user.customer)
    return [_response(request, for_coach) for request in await requests.requests_of(db, user)]


@router.post("", response_model=CustomerRequestResponse, status_code=201)
async def create_request(
    payload: CustomerRequestCreate,
    user: User = Depends(get_current_user),
    customer: Customer = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
) -> CustomerRequestResponse:
    try:
        request = requests.plain_request(customer, payload.request_type, payload.description)
    except RequestError as error:
        raise _refused(error) from error
    await requests.raise_request(db, user, customer, request)
    saved = await _saved(db, request)
    if request.request_type == "injury":
        # The coach is phoned about an injury as well, if they have agreed to calls.
        await coach_calls.call_coach(db, request.id, "logged_injury")
    return saved


@router.post("/meal", response_model=CustomerRequestResponse, status_code=201)
async def create_meal_request(
    payload: MealRequestCreate,
    user: User = Depends(get_current_user),
    customer: Customer = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
) -> CustomerRequestResponse:
    """Customers name foods only; the coach sets portions and nutrition when approving."""
    plan = await db.get(WorkoutDietPlan, payload.plan_id)
    meals = [meal.model_dump() for meal in payload.meals]
    try:
        request = await requests.meal_request(db, customer, plan, meals, payload.description)
    except RequestError as error:
        raise _refused(error) from error
    await requests.raise_request(db, user, customer, request)
    return await _saved(db, request)


async def _pending_for(db: AsyncSession, coach: Coach, request_id: uuid.UUID) -> CustomerRequest:
    try:
        return await requests.pending_for_coach(db, coach, request_id)
    except RequestError as error:
        raise _refused(error) from error


@router.post("/{request_id}/approve-meal", response_model=CustomerRequestResponse)
async def approve_meal_request(
    request_id: uuid.UUID,
    payload: DietChangeApproval,
    user: User = Depends(get_current_user),
    coach: Coach = Depends(get_current_coach),
    db: AsyncSession = Depends(get_db),
) -> CustomerRequestResponse:
    request = await _pending_for(db, coach, request_id)
    if request.request_type != "meal" or request.plan is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This is not a meal request")

    requested = {(m["day"], m["session"]): m for m in request.requested_meals or []}
    if set(requested) != {(m.day, m.session) for m in payload.meals}:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Provide nutrition for exactly the requested meals"
        )

    # Foods the customer kept stay as they are; the coach only sets values for new foods.
    final_meals = []
    for meal in payload.meals:
        session = find_meal(request.plan.content, meal.day, meal.session)
        if session is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"{meal.day} {meal.session} is no longer in this plan; decline the request",
            )
        kept, _, _ = meal_diff(session["items"], requested[(meal.day, meal.session)]["items"])
        items = kept + [item.model_dump() for item in meal.items]
        if not items:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"{meal.day} {meal.session} needs at least one food"
            )
        final_meals.append({"day": meal.day, "session": meal.session, "items": items})

    request.plan.content = apply_meal_changes(request.plan.content, final_meals)
    request.approved_meals = [meal.model_dump() for meal in payload.meals]
    requests.close_request(db, request, user, "approved", payload.note)
    return await _saved(db, request, for_coach=True)


@router.post("/{request_id}/resolve", response_model=CustomerRequestResponse)
async def resolve_request(
    request_id: uuid.UUID,
    payload: CoachResponse,
    user: User = Depends(get_current_user),
    coach: Coach = Depends(get_current_coach),
    db: AsyncSession = Depends(get_db),
) -> CustomerRequestResponse:
    request = await _pending_for(db, coach, request_id)
    try:
        requests.answer_request(db, request, user, payload.note)
    except RequestError as error:
        raise _refused(error) from error
    return await _saved(db, request, for_coach=True)


@router.post("/{request_id}/reject", response_model=CustomerRequestResponse)
async def reject_request(
    request_id: uuid.UUID,
    payload: CoachResponse,
    user: User = Depends(get_current_user),
    coach: Coach = Depends(get_current_coach),
    db: AsyncSession = Depends(get_db),
) -> CustomerRequestResponse:
    request = await _pending_for(db, coach, request_id)
    try:
        requests.decline_request(db, request, user, payload.note)
    except RequestError as error:
        raise _refused(error) from error
    return await _saved(db, request, for_coach=True)
