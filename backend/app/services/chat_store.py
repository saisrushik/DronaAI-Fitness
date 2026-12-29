"""Chat conversations in the database: sessions, their messages, and who may be mentioned.

Every read and write is limited to the signed-in user's own sessions.
"""

import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat.languages import ENGLISH, LANGUAGES
from app.db.models import ChatMessage, ChatSession, Coach, Customer, MedicalDocument, User
from app.schemas.chat import TITLE_MAX_CHARS, Attachment, ChatMessageResponse, ChatSessionResponse, Person

NEW_TITLE = "New chat"
COACH_HANDLE = "coach"
# "@alex" in a message, but not the @ inside an email address.
_MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9]+)")


# --- People who can be mentioned ---


def _handle(name: str, taken: set[str]) -> str:
    """A short name to type after @. Two customers called Alex become alex and alex2."""
    base = re.sub(r"[^a-z0-9]", "", name.lower()) or "customer"
    handle, number = base, 1
    while handle in taken:
        number += 1
        handle = f"{base}{number}"
    taken.add(handle)
    return handle


async def people_for(db: AsyncSession, user: User) -> list[Person]:
    """A coach may ask about each of their customers. A customer may ask about their coach."""
    if user.coach is not None:
        rows = await db.execute(
            select(Customer.id, User.first_name, User.last_name)
            .join(User, User.id == Customer.user_id)
            .where(Customer.coach_id == user.coach.id)
            .order_by(User.first_name, User.last_name, Customer.id)
        )
        taken: set[str] = set()
        return [
            Person(id=customer_id, name=f"{first} {last}".strip(), handle=_handle(first, taken), kind="customer")
            for customer_id, first, last in rows.all()
        ]
    if user.customer is not None and user.customer.coach_id is not None:
        coach_user = await db.scalar(
            select(User).join(Coach, Coach.user_id == User.id).where(Coach.id == user.customer.coach_id)
        )
        if coach_user is not None:
            return [Person(id=user.customer.coach_id, name=coach_user.full_name, handle=COACH_HANDLE, kind="coach")]
    return []


async def person_in_focus(db: AsyncSession, user: User, focus_id: uuid.UUID | None) -> Person | None:
    """The person with this ID, if the user may ask about them. Anyone else is None."""
    if focus_id is None:
        return None
    return next((person for person in await people_for(db, user) if person.id == focus_id), None)


def mentioned_in(text: str, people: list[Person]) -> list[Person]:
    """The people whose @handle is written in the text, in the order they first appear."""
    by_handle = {person.handle: person for person in people}
    found: dict[uuid.UUID, Person] = {}
    for handle in _MENTION.findall(text):
        person = by_handle.get(handle.lower())
        if person is not None:
            found.setdefault(person.id, person)
    return list(found.values())


async def people_in_conversation(db: AsyncSession, user: User, session: ChatSession) -> list[Person]:
    """Everyone the user has mentioned in this session and may still ask about. A follow-up
    such as "and his diet plan?" is about one of them even when it names nobody."""
    people = await people_for(db, user)
    if not people:
        return []
    asked = await db.scalars(
        select(ChatMessage.content)
        .where(ChatMessage.session_id == session.id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at, ChatMessage.id)
    )
    mentioned = mentioned_in("\n".join(asked.all()), people)
    selected = next((p for p in people if p.id == session.focus_id), None)
    if selected is not None and selected not in mentioned:
        mentioned.append(selected)
    return mentioned


# --- Sessions ---


def _session_response(session: ChatSession, people: list[Person]) -> ChatSessionResponse:
    return ChatSessionResponse(
        id=session.id,
        title=session.title,
        focus=next((person for person in people if person.id == session.focus_id), None),
        language=session.language,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


async def session_response(db: AsyncSession, user: User, session: ChatSession) -> ChatSessionResponse:
    return _session_response(session, await people_for(db, user))


async def list_sessions(db: AsyncSession, user: User) -> list[ChatSessionResponse]:
    sessions = await db.scalars(
        select(ChatSession).where(ChatSession.user_id == user.id).order_by(ChatSession.updated_at.desc())
    )
    people = await people_for(db, user)
    return [_session_response(session, people) for session in sessions.all()]


async def get_session(db: AsyncSession, user: User, session_id: uuid.UUID) -> ChatSession | None:
    """The session, only if it belongs to this user."""
    return await db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id)
    )


def new_session(db: AsyncSession, user: User) -> ChatSession:
    session = ChatSession(user_id=user.id, title=NEW_TITLE)
    db.add(session)
    return session


def title_from(question: str) -> str:
    """A session title made from its first question, cut at a word."""
    text = " ".join(question.split())
    if len(text) <= TITLE_MAX_CHARS:
        return text
    return text[: TITLE_MAX_CHARS - 1].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


# --- Messages ---


async def list_messages(db: AsyncSession, session: ChatSession, last: int | None = None) -> list[ChatMessage]:
    """The messages of a session, oldest first. `last` keeps only the most recent ones."""
    query = select(ChatMessage).where(ChatMessage.session_id == session.id)
    if last is None:
        messages = await db.scalars(query.order_by(ChatMessage.created_at, ChatMessage.id))
        return list(messages.all())
    newest = await db.scalars(query.order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(last))
    return list(reversed(newest.all()))


def add_message(
    db: AsyncSession,
    session: ChatSession,
    role: str,
    content: str,
    status: str = "complete",
    meta: dict | None = None,
) -> ChatMessage:
    """Adds a message and moves the session to the top of the list. The caller commits."""
    now = datetime.now(timezone.utc)
    latest = session.updated_at
    if latest is not None:
        # SQLite gives back times without a zone; they were stored as UTC.
        latest = latest if latest.tzinfo else latest.replace(tzinfo=timezone.utc)
        # A clock can give the same instant twice. Messages are read back in time order, so
        # each one must be later than the one before it.
        now = max(now, latest + timedelta(microseconds=1))
    message = ChatMessage(
        session_id=session.id, role=role, content=content, status=status, meta=meta, created_at=now
    )
    db.add(message)
    session.updated_at = now
    return message


async def own_message(db: AsyncSession, user: User, message_id: uuid.UUID) -> ChatMessage | None:
    """The message, only if it is in one of this user's sessions."""
    return await db.scalar(
        select(ChatMessage)
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .where(ChatMessage.id == message_id, ChatSession.user_id == user.id)
    )


# --- Writing an answer again ---

# Tools that send or record something in the app. An answer written with one of them is not
# written again: the request would be sent, or the measurement logged, a second time.
CHANGING_TOOLS = frozenset(
    {"send_request", "request_meal_change", "report_injury", "log_measurements", "answer_request", "decline_request"}
)


# The replies that no model writes: to a possible emergency, and to a message a guardrail
# stopped. They are the same every time, and in the user's language when it was translated.
FIXED_REPLY_RULES = frozenset({"emergency", "prompt_injection", "dangerous_practice", "off_topic"})


def why_not_again(answer: ChatMessage) -> str | None:
    """Why this answer cannot be written again, in words for the user. None when it can."""
    meta = answer.meta or {}
    if meta.get("rule") in FIXED_REPLY_RULES:
        return "This reply is the same every time, so it is not written again."
    if meta.get("coach_alert") or CHANGING_TOOLS.intersection(meta.get("tools", [])):
        return (
            "This answer sent or recorded something in the app, so it is not written again. "
            "What it did is still in place."
        )
    return None


def rewrite_answer(session: ChatSession, answer: ChatMessage, content: str, status: str, meta: dict) -> None:
    """Puts a newly written answer in the place of the old one. What was kept with the old
    text (its translations) goes with it. The caller commits."""
    answer.content, answer.status, answer.meta = content, status, meta
    session.updated_at = datetime.now(timezone.utc)


# --- What a message carries besides its text ---

_CODE_BY_NAME = {name: code for code, name in LANGUAGES.items()}


def attachment_of(message: ChatMessage) -> Attachment | None:
    """The medical document sent with a message, if there was one. It may since have been
    deleted from the medical history; the message still says that it was attached."""
    document = (message.meta or {}).get("document")
    return Attachment(id=uuid.UUID(document["id"]), name=document["name"]) if document else None


def language_of(message: ChatMessage) -> str:
    """The code of the language an answer is written in. A reply that stands in for a
    blocked answer is in English whatever the session's language."""
    meta = message.meta or {}
    if message.status == "blocked":
        return ENGLISH
    if meta.get("rule") in FIXED_REPLY_RULES:
        return meta.get("language_code") or ENGLISH
    return meta.get("language_code") or _CODE_BY_NAME.get(meta.get("language", ""), ENGLISH)


def message_response(message: ChatMessage) -> ChatMessageResponse:
    is_answer = message.role == "assistant"
    return ChatMessageResponse(
        id=message.id,
        role=message.role,
        content=message.content,
        status=message.status,
        attachment=attachment_of(message),
        language=language_of(message) if is_answer else None,
        created_at=message.created_at,
    )


async def documents_in_conversation(
    db: AsyncSession, user: User, session: ChatSession
) -> list[MedicalDocument]:
    """The customer's medical documents attached in this session that still exist, oldest
    first. A follow-up such as "what does it say about my sugar?" is about one of them."""
    if user.customer is None:
        return []
    metas = await db.scalars(
        select(ChatMessage.meta)
        .where(
            ChatMessage.session_id == session.id,
            ChatMessage.role == "user",
            ChatMessage.meta.is_not(None),
        )
        .order_by(ChatMessage.created_at, ChatMessage.id)
    )
    ids = list(dict.fromkeys(uuid.UUID(meta["document"]["id"]) for meta in metas.all() if meta.get("document")))
    if not ids:
        return []
    found = await db.scalars(
        select(MedicalDocument).where(
            MedicalDocument.id.in_(ids), MedicalDocument.customer_id == user.customer.id
        )
    )
    by_id = {document.id: document for document in found.all()}
    return [by_id[document_id] for document_id in ids if document_id in by_id]
