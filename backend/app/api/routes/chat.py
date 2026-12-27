"""Chat assistant API: sessions, their messages, and the streamed answer.

An answer is produced in full and checked for safety first. Only then is it sent to the
browser, in small pieces, as Server-Sent Events:

    event: user     {"message": ...}             the stored question
    event: status   {"text": ...}                what the assistant is doing
    event: delta    {"text": ...}                the next piece of the answer
    event: done     {"message": ..., "session": ...}
    event: error    {"detail": ...}
"""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import joinedload

from app.ai.chat import service as chat_service
from app.ai.chat.languages import ENGLISH, tagged_language
from app.ai.chat.service import ChatAnswer, ChatUnavailable
from app.ai.chat.tools import ChatScope
from app.ai.params import params
from app.api.deps import get_current_user
from app.core.rate_limit import CHAT_LIMIT, limiter
from app.db.models import ChatMessage, ChatSession, User
from app.db.session import get_db, get_session_factory
from app.schemas.chat import (
    ChatMessageResponse,
    ChatSessionResponse,
    Person,
    RenameSession,
    SendMessage,
)
from app.schemas.user import MessageResponse
from app.services import chat_store
from app.services.guardrails import record_guardrails

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

# How often, while the answer is being written, the server checks that the browser is still there.
_DISCONNECT_CHECK_SECONDS = 0.5
_FAILED = "The assistant could not answer just now. Please try again."
_RULE_DETAILS = {
    "emergency": "The message described a possible emergency, so urgent-care advice was sent instead of coaching.",
    "safety_check_unavailable": "The safety check could not be run, so the answer was not shown.",
}


def _require_chat() -> None:
    reason = chat_service.chat_unavailable_reason()
    if reason:
        raise HTTPException(status.HTTP_403_FORBIDDEN, reason)


async def _own_session(db: AsyncSession, user: User, session_id: uuid.UUID) -> ChatSession:
    session = await chat_store.get_session(db, user, session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    return session


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, default=str)}\n\n"


def _message_json(message: ChatMessage) -> dict:
    return ChatMessageResponse.model_validate(message).model_dump(mode="json")


# --- Sessions ---


@router.get("/sessions", response_model=list[ChatSessionResponse])
async def list_sessions(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[ChatSessionResponse]:
    return await chat_store.list_sessions(db, user)


@router.post("/sessions", response_model=ChatSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> ChatSessionResponse:
    _require_chat()
    session = chat_store.new_session(db, user)
    await db.commit()
    return await chat_store.session_response(db, user, session)


@router.put("/sessions/{session_id}", response_model=ChatSessionResponse)
async def rename_session(
    session_id: uuid.UUID,
    body: RenameSession,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatSessionResponse:
    session = await _own_session(db, user, session_id)
    session.title = body.title
    await db.commit()
    return await chat_store.session_response(db, user, session)


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
async def delete_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    session = await _own_session(db, user, session_id)
    # Its messages go with it, through the foreign key.
    await db.delete(session)
    await db.commit()
    return MessageResponse(message="Chat deleted.")


@router.get("/sessions/{session_id}/messages", response_model=list[ChatMessageResponse])
async def list_messages(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ChatMessageResponse]:
    session = await _own_session(db, user, session_id)
    messages = await chat_store.list_messages(db, session)
    return [ChatMessageResponse.model_validate(message) for message in messages]


@router.get("/people", response_model=list[Person])
async def list_people(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[Person]:
    """The people the user can ask about with an @mention."""
    return await chat_store.people_for(db, user)


# --- Sending a message ---


@router.post("/sessions/{session_id}/messages")
@limiter.limit(CHAT_LIMIT)
async def send_message(
    request: Request,
    session_id: uuid.UUID,
    body: SendMessage,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> StreamingResponse:
    _require_chat()
    session = await _own_session(db, user, session_id)
    people = await chat_store.people_for(db, user)
    focus = next((person for person in people if person.id == body.focus_id), None)
    if body.focus_id is not None and focus is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot ask about that person.")
    # An @name or #language typed by hand counts the same as one chosen from the menu.
    typed = chat_store.mentioned_in(body.content, people)
    if typed and focus not in typed:
        focus = typed[-1]
    language = tagged_language(body.content) or body.language

    session.focus_id = focus.id if focus else None
    session.language = None if language in (None, ENGLISH) else language
    question = chat_store.add_message(db, session, "user", body.content)
    await db.commit()

    stream = _answer_stream(request, session_factory, user.id, session.id, question, focus)
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        # Proxies must pass each piece on as it arrives, not collect the whole answer.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _answer_stream(
    request: Request,
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    question: ChatMessage,
    focus: Person | None,
) -> AsyncIterator[str]:
    """Writes the answer, sends it piece by piece, and stores what was sent.

    The stream has a database session of its own: it outlives the request's session.
    """
    yield _event("user", {"message": _message_json(question)})

    async with session_factory() as db:
        user = await db.scalar(
            select(User).where(User.id == user_id).options(joinedload(User.coach), joinedload(User.customer))
        )
        session = await chat_store.get_session(db, user, session_id)
        history = await chat_store.list_messages(db, session, last=params.chat.history_messages + 1)
        earlier = [message for message in history if message.id != question.id]

        statuses: asyncio.Queue[str] = asyncio.Queue()
        scope = ChatScope(
            db=db,
            user=user,
            focus=focus,
            people=await chat_store.people_in_conversation(db, user, session),
            language=session.language,
        )
        writing = asyncio.create_task(
            chat_service.answer(scope, earlier, question.content, statuses.put_nowait, session.id)
        )
        try:
            async for text in _progress(writing, statuses, request):
                yield _event("status", {"text": text})
            if not writing.done():
                return  # the user pressed Stop before there was an answer
            answer: ChatAnswer = writing.result()
        except ChatUnavailable as problem:
            yield _event("error", {"detail": str(problem)})
            return
        except Exception:  # noqa: BLE001 - the user gets a plain message; the cause is logged
            logger.exception("Chat answer failed")
            yield _event("error", {"detail": _FAILED})
            return
        finally:
            writing.cancel()

        if session.title == chat_store.NEW_TITLE:
            session.title = chat_store.title_from(question.content)
        if answer.rule and user.customer is not None:
            detail = _RULE_DETAILS.get(answer.rule, f"The answer was replaced: the safety check flagged {answer.rule}.")
            record_guardrails(db, user.customer, [{"rule": answer.rule, "action": "blocked", "detail": detail}], "chat")
        await db.commit()

        # The answer is stored once it is known how much of it the user saw: all of it, or
        # the part sent before they pressed Stop. Storing it first would let a page that
        # reloads straight after Stop show the whole answer.
        shown = ""
        reply: ChatMessage | None = None
        try:
            async for piece in _pieces(answer.text):
                if await request.is_disconnected():
                    break
                yield _event("delta", {"text": piece})
                shown += piece
        finally:
            # Shielded, because the request may be being cancelled while this runs.
            reply = await asyncio.shield(_store_reply(db, session, answer, shown))
        if reply is not None and reply.status != "stopped":
            yield _event(
                "done",
                {
                    "message": _message_json(reply),
                    "session": (await chat_store.session_response(db, user, session)).model_dump(mode="json"),
                },
            )


async def _store_reply(
    db: AsyncSession, session: ChatSession, answer: ChatAnswer, shown: str
) -> ChatMessage | None:
    """Stores the part of the answer that was sent. Nothing is stored if nothing was sent."""
    if not shown:
        return None
    status = answer.status if shown == answer.text else "stopped"
    reply = chat_store.add_message(db, session, "assistant", shown, status, answer.meta)
    await db.commit()
    return reply


async def _progress(
    writing: asyncio.Task, statuses: asyncio.Queue[str], request: Request
) -> AsyncIterator[str]:
    """Yields each line about what the assistant is doing, until the answer is ready.
    Ends early, with the answer still being written, if the browser has gone away."""
    while not (writing.done() and statuses.empty()):
        next_status = asyncio.ensure_future(statuses.get())
        finished, _ = await asyncio.wait(
            {next_status, writing}, timeout=_DISCONNECT_CHECK_SECONDS, return_when=asyncio.FIRST_COMPLETED
        )
        if next_status in finished:
            yield next_status.result()
            continue
        next_status.cancel()
        if not finished and await request.is_disconnected():
            return


async def _pieces(text: str) -> AsyncIterator[str]:
    """The answer in small pieces with a pause between them, so it appears as typing."""
    size, delay = params.chat.stream_chunk_chars, params.chat.stream_delay_ms / 1000
    for start in range(0, len(text), size):
        yield text[start : start + size]
        if delay:
            await asyncio.sleep(delay)
