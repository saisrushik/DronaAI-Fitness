"""Where Sarvam Voice Agents reports the result of a phone call to a coach.

Nobody is signed in on this request: Sarvam's server sends it. What proves that it is
genuine is the secret that was given to Sarvam with the call, which the result carries back,
together with the name Sarvam gave the call. Anything else gets "not found".
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import CALL_RESULT_LIMIT, limiter
from app.db.session import get_db
from app.services import coach_calls
from app.services.coach_calls import CallResult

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


@router.post("/result")
@limiter.limit(CALL_RESULT_LIMIT)
async def call_result(
    request: Request, payload: CallResultPayload, db: AsyncSession = Depends(get_db)
) -> dict[str, str]:
    reference = payload.webhook_config.metadata
    call = await coach_calls.call_awaiting_result(db, reference.call_id, reference.token, payload.attempt_id)
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    await coach_calls.record_result(
        db,
        call,
        CallResult(
            attempt_id=payload.attempt_id,
            status=payload.status,
            duration=payload.duration,
            failure_reason=payload.failure_reason,
            variables=payload.final_agent_variables or {},
        ),
    )
    return {"status": "ok"}
