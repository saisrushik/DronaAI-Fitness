"""Chat assistant API: sessions, their messages, and the streamed answer.

An answer is produced in full and checked for safety first. Only then is it sent to the
browser, in small pieces, as Server-Sent Events:

    event: user     {"message": ...}             the stored question (not when an answer is written again)
    event: status   {"text": ...}                what the assistant is doing
    event: delta    {"text": ...}                the next piece of the answer
    event: done     {"message": ..., "session": ...}
    event: error    {"detail": ...}
"""

import asyncio
import base64
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import joinedload

from app.ai import speech
from app.ai import translate as translation
from app.ai.chat import service as chat_service
from app.ai.chat.days import users_today
from app.ai.chat.languages import ENGLISH, LANGUAGES, tagged_language
from app.ai.chat.service import ChatAnswer, ChatUnavailable
from app.ai.chat.scope import ChatScope
from app.ai.config import ai_settings
from app.ai.guardrails.rules import mask_personal_data
from app.ai.params import params
from app.api.deps import get_current_user
from app.api.uploads import read_body
from app.core.rate_limit import CHAT_LIMIT, SPEECH_LIMIT, TRANSLATE_LIMIT, limiter
from app.db.models import ChatMessage, ChatSession, User
from app.db.session import get_db, get_session_factory
from app.schemas.chat import (
    MESSAGE_MAX_CHARS,
    ChatMessageResponse,
    ChatSessionResponse,
    Person,
    RegenerateAnswer,
    RenameSession,
    SendMessage,
    SpeakMessage,
    SpokenPart,
    Transcript,
    TranslateMessage,
    TranslationResponse,
)
from app.schemas.user import MessageResponse
from app.services import chat_store, medical_history
from app.services.guardrails import record_guardrails

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

# How often, while the answer is being written, the server checks that the browser is still there.
_DISCONNECT_CHECK_SECONDS = 0.5
_FAILED = "The assistant could not answer just now. Please try again."
_RULE_DETAILS = {
    "emergency": "The message described a possible emergency, so urgent-care advice was sent instead of coaching.",
    "safety_check_unavailable": "The safety check could not be run, so the answer was not shown.",
    "prompt_injection": "The message tried to change the assistant's rules. It got a fixed reply and no model was asked.",
    "dangerous_practice": "The message asked about a dangerous practice. It got a fixed reply and no coaching.",
    "medicine_named": "The answer was replaced: it named a medicine.",
    "calorie_floor": "The answer was replaced: it suggested eating under the calorie safety floor.",
    "leak": "The answer was replaced: it repeated the assistant's instructions or gave contact details.",
    "ungrounded": "The answer was replaced: it stated facts that nothing it looked up contained.",
    "guardrail_failed": "A guardrail could not be run, so the answer was not shown.",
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
    return chat_store.message_response(message).model_dump(mode="json")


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
    return [chat_store.message_response(message) for message in messages]


@router.get("/people", response_model=list[Person])
async def list_people(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[Person]:
    """The people the user can ask about with an @mention."""
    return await chat_store.people_for(db, user)


# --- Translating an answer ---


@router.post("/messages/{message_id}/translate", response_model=TranslationResponse)
@limiter.limit(TRANSLATE_LIMIT)
async def translate_message(
    request: Request,
    message_id: uuid.UUID,
    body: TranslateMessage,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TranslationResponse:
    """An answer in another language, with Sarvam Translate. A translation is kept with the
    message, so asking for the same language again costs nothing."""
    message = await _own_answer(db, user, message_id)
    source = chat_store.language_of(message)
    if body.language == source:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"This answer is already in {LANGUAGES[source]}."
        )
    return TranslationResponse(language=body.language, text=await _translated(db, message, body.language))


async def _own_answer(db: AsyncSession, user: User, message_id: uuid.UUID) -> ChatMessage:
    message = await chat_store.own_message(db, user, message_id)
    if message is None or message.role != "assistant":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    return message


async def _translated(db: AsyncSession, message: ChatMessage, language: str) -> str:
    """The answer in another language: the translation kept with it, or a new one."""
    kept: dict[str, str] = (message.meta or {}).get("translations", {})
    if language in kept:
        return kept[language]
    translator = translation.get_translator() if ai_settings.AI_ENABLED else None
    if translator is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Translation is switched off.")
    source = chat_store.language_of(message)
    try:
        text = await translation.translate_text(translator, message.content, source, language)
    except translation.TranslationError as problem:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(problem)) from problem
    # A new dictionary, so the change to the JSON column is seen and saved.
    message.meta = {**(message.meta or {}), "translations": {**kept, language: text}}
    await db.commit()
    return text


# --- Voice ---


def max_audio_bytes() -> int:
    return params.speech.max_audio_mb * 1024 * 1024


@router.post("/transcribe", response_model=Transcript)
@limiter.limit(SPEECH_LIMIT)
async def transcribe(request: Request, user: User = Depends(get_current_user)) -> Transcript:
    """What was said in a voice recording, with Sarvam Saaras, and the language it was said
    in. Filler words ("um", a leading "So,") are taken out. The recording is the body of the
    request. It is not stored."""
    _require_chat()
    listener = speech.get_listener()
    if listener is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice input is switched off.")
    too_large = f"The recording is larger than {params.speech.max_audio_mb} MB."
    audio = await read_body(request, max_audio_bytes(), too_large)
    kind = speech.audio_kind(audio)
    if kind is None:
        raise HTTPException(415, "This recording is in a format that cannot be used.")
    try:
        heard = await speech.listen(listener, audio, kind)
    except speech.SpeechError as problem:
        raise HTTPException(problem.status_code, str(problem)) from problem
    text = speech.without_fillers(heard.text) if params.speech.remove_fillers else heard.text
    if not text:
        raise HTTPException(422, "No speech was heard. Please try again, a little closer to the microphone.")
    return Transcript(text=text[:MESSAGE_MAX_CHARS], language=heard.language)


@router.post("/messages/{message_id}/speech", response_model=SpokenPart)
@limiter.limit(SPEECH_LIMIT)
async def speak_message(
    request: Request,
    message_id: uuid.UUID,
    body: SpeakMessage,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SpokenPart:
    """One part of an answer read aloud, with Sarvam Bulbul, in the language the answer is
    shown in: its own, or one it was translated into. The page asks for the parts in turn
    and plays them one after another. The audio is MP3. It is not stored."""
    message = await _own_answer(db, user, message_id)
    if body.language not in speech.SPEAKABLE:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Read aloud is not available in {LANGUAGES[body.language]} yet."
        )
    speaker = speech.get_speaker() if ai_settings.AI_ENABLED else None
    if speaker is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Read aloud is switched off.")
    own = body.language == chat_store.language_of(message)
    text = message.content if own else await _translated(db, message, body.language)
    parts = speech.spoken_parts(text)
    if body.part >= len(parts):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "There is nothing more to read aloud.")
    try:
        audio = await speech.say(speaker, parts[body.part], body.language)
    except speech.SpeechError as problem:
        raise HTTPException(problem.status_code, str(problem)) from problem
    return SpokenPart(part=body.part, parts=len(parts), audio=base64.b64encode(audio).decode())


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
    # A phone, Aadhaar, PAN or card number or an email address typed into the chat is taken
    # out here, before the message is stored or goes anywhere else.
    content = mask_personal_data(body.content)[0] if params.chat.guardrails.mask_personal_data else body.content
    # An @name or #language typed by hand counts the same as one chosen from the menu.
    typed = chat_store.mentioned_in(content, people)
    if typed and focus not in typed:
        focus = typed[-1]
    language = tagged_language(content) or body.language

    # A medical document sent with the message must be the customer's own.
    attached = None
    if body.document_id is not None:
        if user.customer is not None:
            attached = await medical_history.own_document(db, user.customer, body.document_id)
        if attached is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "That document was not found. Upload it again.")

    session.focus_id = focus.id if focus else None
    session.language = None if language in (None, ENGLISH) else language
    meta = {"document": {"id": str(attached.id), "name": attached.file_name}} if attached else None
    question = chat_store.add_message(db, session, "user", content, meta=meta)
    await db.commit()

    stream = _answer_stream(
        request, session_factory, user.id, session.id, question, focus, body.document_id, users_today(body.today)
    )
    return _streamed(stream)


@router.post("/messages/{message_id}/regenerate")
@limiter.limit(CHAT_LIMIT)
async def regenerate_answer(
    request: Request,
    message_id: uuid.UUID,
    body: RegenerateAnswer,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> StreamingResponse:
    """Writes the latest answer of a chat again, for the same question, and streams it like
    a new answer. The new text takes the place of the old one: no message is added.

    Only the last answer of a chat, so the conversation after it still makes sense. Not an
    answer that sent or recorded something, which would then be done twice."""
    _require_chat()
    answer = await _own_answer(db, user, message_id)
    session = await _own_session(db, user, answer.session_id)
    latest = await chat_store.list_messages(db, session, last=2)
    if len(latest) < 2 or latest[1].id != answer.id or latest[0].role != "user":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only the latest answer can be written again.")
    reason = chat_store.why_not_again(answer)
    if reason:
        raise HTTPException(status.HTTP_409_CONFLICT, reason)
    question = latest[0]
    focus = await chat_store.person_in_focus(db, user, session.focus_id)
    attached = chat_store.attachment_of(question)
    stream = _answer_stream(
        request,
        session_factory,
        user.id,
        session.id,
        question,
        focus,
        attached.id if attached else None,
        users_today(body.today),
        replaces=answer.id,
    )
    return _streamed(stream)


def _streamed(stream: AsyncIterator[str]) -> StreamingResponse:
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
    attached_id: uuid.UUID | None = None,
    today: date | None = None,
    replaces: uuid.UUID | None = None,
) -> AsyncIterator[str]:
    """Writes the answer, sends it piece by piece, and stores what was sent.

    `replaces` is the earlier answer to the same question when it is being written again:
    the model is not shown it, and the new text is stored in its place.

    The stream has a database session of its own: it outlives the request's session.
    """
    if replaces is None:
        yield _event("user", {"message": _message_json(question)})

    async with session_factory() as db:
        user = await db.scalar(
            select(User).where(User.id == user_id).options(joinedload(User.coach), joinedload(User.customer))
        )
        session = await chat_store.get_session(db, user, session_id)
        history = await chat_store.list_messages(db, session, last=params.chat.history_messages + 2)
        earlier = [message for message in history if message.id not in (question.id, replaces)]
        earlier = earlier[-params.chat.history_messages :] if params.chat.history_messages else []

        statuses: asyncio.Queue[str] = asyncio.Queue()
        documents = await chat_store.documents_in_conversation(db, user, session)
        scope = ChatScope(
            db=db,
            user=user,
            focus=focus,
            people=await chat_store.people_in_conversation(db, user, session),
            language=session.language,
            today=today or users_today(),
            documents=documents,
            attached=next((document for document in documents if document.id == attached_id), None),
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
            reply = await asyncio.shield(_store_reply(db, session, answer, shown, replaces))
        if reply is not None and reply.status != "stopped":
            yield _event(
                "done",
                {
                    "message": _message_json(reply),
                    "session": (await chat_store.session_response(db, user, session)).model_dump(mode="json"),
                },
            )


async def _store_reply(
    db: AsyncSession, session: ChatSession, answer: ChatAnswer, shown: str, replaces: uuid.UUID | None = None
) -> ChatMessage | None:
    """Stores the part of the answer that was sent. Nothing is stored if nothing was sent:
    an answer that was being written again then stays as it was."""
    if not shown:
        return None
    status = answer.status if shown == answer.text else "stopped"
    earlier = await db.get(ChatMessage, replaces) if replaces else None
    if earlier is not None:
        chat_store.rewrite_answer(session, earlier, shown, status, answer.meta)
        reply = earlier
    else:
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
