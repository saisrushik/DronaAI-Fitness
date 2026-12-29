"""Phone calls to a coach about a customer who needs attention.

When a customer reports an injury, asks about a dangerous practice or describes a possible
emergency, the request this raises is also phoned to the coach by a voice agent
(`app/ai/voice_calls.py`). The agent says what happened and what the assistant already told
the customer, and asks for a reply. A reply the coach confirms on the call becomes the
coach's answer on the request, exactly as if they had typed it.

A coach is phoned only if they gave a number and agreed to calls, and inside the calling
hours. A request is phoned about once, and once more if the first call was not answered
(`call_again`). Each call, and each call that was not placed, is one `CoachCall` row. What
was said on a call is not stored.

Sarvam posts the result when a call is over (`record_result`). If that never arrives, for
example because this API was asleep or being deployed just then, the result is asked for
the next time the coach or the customer opens their requests (`catch_up`).
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import voice_calls
from app.ai.chat.days import INDIA
from app.ai.params import params
from app.ai.tracing import sarvam_call
from app.ai.voice_calls import ENDED, CallPlacer, CallResult
from app.db.models import Coach, CoachCall, Customer, CustomerRequest, Notification, User
from app.services import customer_requests as requests
from app.services.customer_requests import MAX_NOTICE

logger = logging.getLogger(__name__)

# What the agent says the call is about, after "I am calling about <customer>:".
_CONCERNS = {
    "chat_injury": "They told the app's chat assistant that they are hurt or in pain.",
    "logged_injury": "They logged an injury in the app.",
    "dangerous_practice": "They asked the app's chat assistant about a practice that can be dangerous.",
    "emergency": "They sent the app's chat assistant a message that may describe a medical emergency.",
}
_NO_NUMBER = "No call: add your phone number and agree to calls on your profile."
_LIMIT_REACHED = "No call: the day's limit of calls was reached."
_ALREADY_ANSWERED = "The request had already been answered in the app."
_NO_LONGER_THEIRS = "The customer is no longer with this coach, so the reply was not sent."
_COACH_NOTE_CHARS = 500  # customer_requests.coach_note holds this many characters
# A result normally arrives by itself within this long of the call being placed. After it,
# Sarvam is asked. A call older than the second is left as it is.
_RESULT_DUE = timedelta(minutes=2)
_NO_LONGER_ASKED = timedelta(days=1)
# How a call ends when nobody picked up. These are tried once more.
_UNANSWERED = ("no_answer", "busy")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _within_hours(now: datetime) -> bool:
    hours = params.calls.hours
    return hours.start <= now.astimezone(INDIA).strftime("%H:%M") < hours.end


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _cut(text: str, limit: int) -> str:
    """The text in one line, cut at a word if it is longer than the limit."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


# --- Placing a call ---


async def _placed_today(db: AsyncSession, coach_id: uuid.UUID) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(CoachCall)
        .where(
            CoachCall.coach_id == coach_id,
            CoachCall.status != "not_placed",
            CoachCall.created_at >= _now() - timedelta(days=1),
        )
    )
    return count or 0


def _why_not(coach: Coach, placed_today: int) -> str:
    """Why this coach cannot be phoned now, in words for them. Empty when they can."""
    if not coach.phone_number or coach.calls_agreed_at is None:
        return _NO_NUMBER
    if not _within_hours(_now()):
        hours = params.calls.hours
        return f"No call: it was outside calling hours ({hours.start} to {hours.end}, India time)."
    return _LIMIT_REACHED if placed_today >= params.calls.max_per_coach_per_day else ""


def _what_the_agent_is_told(
    request: CustomerRequest, coach_user: User, customer_user: User, reason: str
) -> dict[str, str]:
    limit = params.calls.max_spoken_chars
    return {
        "coach_name": coach_user.first_name,
        "customer_name": customer_user.full_name,
        "concern": _CONCERNS[reason],
        "details": _cut(request.description, limit),
        # Empty when the assistant told the customer nothing, or its answer was not shown.
        "ai_answer": _cut(request.ai_answer or "", limit),
    }


async def call_coach(db: AsyncSession, request_id: uuid.UUID, reason: str) -> CoachCall | None:
    """Has the voice agent phone the coach about this request. The request must be saved.

    None when calls are switched off, not set up, or not wanted for this reason, and when
    the request was already phoned about. Otherwise the row that records the call, or why
    it was not placed. Never raises: a call that fails must not lose the request.
    """
    placer = voice_calls.get_call_placer() if params.calls.enabled else None
    if placer is None or reason not in params.calls.call_for:
        return None
    # Read as they are in this session: reloading them here would undo what the caller,
    # in the middle of a chat turn, has loaded on the customer and the user.
    request = await db.get(CustomerRequest, request_id)
    if request is None or request.coach_id is None or await _calls_about(db, request_id):
        return None
    return await _phone(db, placer, request, reason, first=True)


async def call_again(db: AsyncSession, call_id: uuid.UUID) -> CoachCall | None:
    """Phones the coach a second time about a request whose first call was not answered.

    None when it is no longer wanted: the request was answered in the app meanwhile or left
    this coach, it was already tried twice, or the coach cannot be phoned now (the calling
    hours have ended, the day's limit is reached, they turned calls off). Never raises.
    """
    placer = voice_calls.get_call_placer() if params.calls.enabled else None
    first = await db.get(CoachCall, call_id)
    if placer is None or first is None or first.status not in _UNANSWERED:
        return None
    request = await db.get(CustomerRequest, first.request_id)
    if request is None or request.status != "pending" or request.coach_id != first.coach_id:
        return None
    if await _calls_about(db, request.id) != 1:
        return None
    return await _phone(db, placer, request, first.reason, first=False)


async def _calls_about(db: AsyncSession, request_id: uuid.UUID) -> int:
    count = await db.scalar(select(func.count()).select_from(CoachCall).where(CoachCall.request_id == request_id))
    return count or 0


async def _phone(
    db: AsyncSession, placer: CallPlacer, request: CustomerRequest, reason: str, first: bool
) -> CoachCall | None:
    """Places one call about the request and records it. When the coach cannot be phoned
    now, the reason is recorded for a first call; a second one is simply not made."""
    coach = await db.get(Coach, request.coach_id)
    coach_user = await db.get(User, coach.user_id)
    customer_user = await db.scalar(
        select(User).join(Customer, Customer.user_id == User.id).where(Customer.id == request.customer_id)
    )

    call = CoachCall(
        request_id=request.id, customer_id=request.customer_id, coach_id=coach.id, reason=reason, status="placed"
    )
    call.note = _why_not(coach, await _placed_today(db, coach.id))
    if call.note and not first:
        return None
    if call.note:
        call.status = "not_placed"
        db.add(call)
        await db.commit()
        return call

    # The result of the call must carry this secret, so that nobody else can post a reply
    # in the coach's name. Only its fingerprint is stored.
    token = secrets.token_urlsafe(32)
    call.token_hash = _fingerprint(token)
    number, told = coach.phone_number, _what_the_agent_is_told(request, coach_user, customer_user, reason)
    db.add(call)
    await db.commit()
    try:
        call.attempt_id = await voice_calls.place_call(placer, number, told, {"call_id": str(call.id), "token": token})
    except voice_calls.CallError as problem:
        call.status, call.note, call.ended_at = "failed", str(problem)[:200], _now()
    except Exception:  # noqa: BLE001 - the request stands whatever happens to the call
        logger.exception("Placing a call to a coach failed")
        call.status, call.note, call.ended_at = "failed", "The call could not be placed.", _now()
    await db.commit()
    return call


# --- When the call is over ---


async def call_awaiting_result(
    db: AsyncSession, call_id: uuid.UUID, token: str, attempt_id: str
) -> CoachCall | None:
    """The call this result belongs to, if the result carries the call's secret and names
    the attempt Sarvam was asked for. None for anything else."""
    call = await db.get(CoachCall, call_id)
    if call is None or not call.token_hash or not call.attempt_id:
        return None
    if not hmac.compare_digest(call.token_hash, _fingerprint(token)):
        return None
    return call if hmac.compare_digest(call.attempt_id, attempt_id) else None


def _said_yes(variables: dict, name: str) -> bool:
    return str(variables.get(name) or "").strip().lower() == "yes"


def _confirmed_reply(variables: dict) -> str:
    """The reply the coach gave and agreed to send, after it was read back to them. Empty
    when there is none: a reply that was not confirmed is not passed on."""
    if not (_said_yes(variables, "spoke_to_coach") and _said_yes(variables, "reply_confirmed")):
        return ""
    return _cut(str(variables.get("coach_reply") or ""), _COACH_NOTE_CHARS)


def _how_it_ended(inputs: dict) -> dict:
    """What a trace shows of a call's result: not who it was about, nor what was said."""
    call, result = inputs.get("call"), inputs.get("result")
    return {
        "reason": getattr(call, "reason", None),
        "status": getattr(result, "status", None),
        "seconds": getattr(result, "duration", None),
        "reply_confirmed": bool(_confirmed_reply(getattr(result, "variables", None) or {})),
    }


def _what_follows(again: bool) -> dict:
    return {"phone_again": again}


@sarvam_call(
    "sarvam_voice_agent_result",
    "voice_agents",
    run_type="tool",
    process_inputs=_how_it_ended,
    process_outputs=_what_follows,
)
async def record_result(db: AsyncSession, call: CoachCall, result: CallResult) -> bool:
    """Records how the call ended. A reply the coach confirmed is sent to the customer as
    the coach's answer. Sarvam may deliver a result twice: the second time changes nothing.

    True when the coach did not pick up and is to be phoned once more (`call_again`).
    """
    if call.ended_at is not None:
        return False
    call.status = result.status if result.status in ENDED else "failed"
    call.duration_seconds = result.duration
    call.ended_at = _now()
    again = False
    if call.status == "failed":
        call.note = _cut(result.failure_reason or "The call failed.", 200)
    elif call.status == "connected":
        await _pass_on_reply(db, call, result.variables)
    elif params.calls.retry_unanswered:
        again = await _calls_about(db, call.request_id) == 1
    await db.commit()
    return again


async def catch_up(db: AsyncSession, coach: Coach | None, customer: Customer | None) -> None:
    """Asks Sarvam how this coach's, or this customer's, calls ended when their result never
    arrived, and records it as if it had. Never raises: the requests are shown either way.

    Give it a session of its own. Recording a reply reloads the request and its customer,
    which would undo what the caller has loaded in theirs.
    """
    placer = voice_calls.get_call_placer() if params.calls.enabled else None
    whose = (
        CoachCall.coach_id == coach.id if coach else CoachCall.customer_id == customer.id if customer else None
    )
    if placer is None or whose is None:
        return
    now = _now()
    waiting = list(
        await db.scalars(
            select(CoachCall).where(
                whose,
                CoachCall.status == "placed",
                CoachCall.ended_at.is_(None),
                CoachCall.attempt_id.is_not(None),
                CoachCall.created_at < now - _RESULT_DUE,
                CoachCall.created_at > now - _NO_LONGER_ASKED,
            )
        )
    )
    if not waiting:
        return
    try:
        first = min(call.created_at for call in waiting) - timedelta(minutes=5)
        ended = {result.attempt_id: result for result in await voice_calls.ended_calls(placer, first)}
        for call in waiting:
            # The minute to wait has long passed, so an unanswered call is tried again at once.
            if call.attempt_id in ended and await record_result(db, call, ended[call.attempt_id]):
                await call_again(db, call.id)
    except Exception as problem:  # noqa: BLE001 - the page must still open
        logger.warning("Calls could not be caught up on: %s", type(problem).__name__)
        await db.rollback()


async def _pass_on_reply(db: AsyncSession, call: CoachCall, variables: dict) -> None:
    reply = _confirmed_reply(variables)
    if not reply:
        call.outcome = "no_reply" if _said_yes(variables, "spoke_to_coach") else "not_the_coach"
        return
    call.outcome = "answered"
    request = await requests.load_request(db, call.request_id)
    # The customer may have moved to another coach since the call was placed.
    if request.coach_id != call.coach_id or request.customer.coach_id != call.coach_id:
        call.note = _NO_LONGER_THEIRS
        return
    if request.status != "pending":
        call.note = _ALREADY_ANSWERED
        return
    coach_user = await db.scalar(select(User).join(Coach, Coach.user_id == User.id).where(Coach.id == call.coach_id))
    requests.answer_request(db, request, coach_user, reply, by_phone=True)
    # The coach sees what was written down from the call: it has been sent, and they can
    # follow it up in the app if it was taken down wrongly.
    sent = f'Sent to {request.customer.user.full_name} from your phone call: "{reply}"'
    db.add(
        Notification(
            user_id=coach_user.id, request_id=request.id, customer_id=request.customer_id, message=sent[:MAX_NOTICE]
        )
    )
