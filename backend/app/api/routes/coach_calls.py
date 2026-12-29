"""Where Sarvam Voice Agents reports the result of a phone call to a coach.

Nobody is signed in on this request: Sarvam's server sends it. What proves that it is
genuine is the secret that was given to Sarvam with the call, which the result carries back,
together with the name Sarvam gave the call. Anything else gets "not found".
"""

import asyncio
import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.params import params
from app.ai.voice_calls import CallResult
from app.core.rate_limit import CALL_RESULT_LIMIT, limiter
from app.db.session import get_db, get_session_factory
from app.services import coach_calls

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/coach-calls", tags=["coach calls"])


class _Reference(BaseModel):
    """What this app gave Sarvam with the call, to get back with the result."""

    call_id: uuid.UUID
    token: str = Field(min_length=20, max_length=200)


class _Webhook(BaseModel):
    model_config = ConfigDict(extra="ignore")

    metadata: _Reference


class CallResultPayload(BaseModel):
    """The part of Sarvam's "instant outbound call" result that is used."""

    model_config = ConfigDict(extra="ignore")

    attempt_id: str = Field(min_length=1, max_length=120)
    status: str = Field(max_length=40)
    duration: float | None = None
    failure_reason: str | None = None
    # What the agent was told, and what it took down from the conversation.
    final_agent_variables: dict | None = None
    webhook_config: _Webhook


async def _phone_again_later(session_factory: async_sessionmaker[AsyncSession], call_id: uuid.UUID) -> None:
    """The second call for one the coach did not pick up, after the wait. It runs once the
    result has been answered, in a session of its own: the request's has been closed by then."""
    await asyncio.sleep(params.calls.retry_after_seconds)
    try:
        async with session_factory() as db:
            await coach_calls.call_again(db, call_id)
    except Exception:  # noqa: BLE001 - nobody is waiting for this, so it is only logged
        logger.exception("The second call to a coach could not be made")


@router.post("/result")
@limiter.limit(CALL_RESULT_LIMIT)
async def call_result(
    request: Request,
    payload: CallResultPayload,
    later: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> dict[str, str]:
    reference = payload.webhook_config.metadata
    call = await coach_calls.call_awaiting_result(db, reference.call_id, reference.token, payload.attempt_id)
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    result = CallResult(
        attempt_id=payload.attempt_id,
        status=payload.status,
        duration=payload.duration,
        failure_reason=payload.failure_reason,
        variables=payload.final_agent_variables or {},
    )
    if await coach_calls.record_result(db, call, result):
        later.add_task(_phone_again_later, session_factory, call.id)
    return {"status": "ok"}
