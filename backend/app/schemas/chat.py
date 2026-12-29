"""Request and response shapes of the chat assistant API."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.ai.chat.languages import LANGUAGES

MESSAGE_MAX_CHARS = 2000
TITLE_MAX_CHARS = 80

PersonKind = Literal["customer", "coach"]


class Person(BaseModel):
    """Someone the user may ask about with an @mention."""

    id: uuid.UUID
    name: str
    # What follows the @ in the text box, for example "alex".
    handle: str
    kind: PersonKind


class ChatSessionResponse(BaseModel):
    id: uuid.UUID
    title: str
    focus: Person | None
    # The language answers are written in, as a code such as "hi-IN". None means English.
    language: str | None
    created_at: datetime
    updated_at: datetime


class Attachment(BaseModel):
    """A medical document sent with a message."""

    id: uuid.UUID
    name: str


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    status: Literal["complete", "stopped", "blocked"]
    attachment: Attachment | None = None
    # For an answer: the code of the language it is written in, such as "en-IN". It can be
    # translated into any other language.
    language: str | None = None
    created_at: datetime


class _Trimmed(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class RenameSession(_Trimmed):
    title: str = Field(min_length=1, max_length=TITLE_MAX_CHARS)


class SendMessage(_Trimmed):
    content: str = Field(min_length=1, max_length=MESSAGE_MAX_CHARS)
    # The person in focus: a customer's ID for a coach, the coach's ID for a customer.
    focus_id: uuid.UUID | None = None
    # The language to answer in, as a code. None means English.
    language: str | None = None
    # A medical document of the customer's own, uploaded just before, sent with the message.
    document_id: uuid.UUID | None = None
    # The calendar date where the user is, so "today" and "tomorrow" can be answered.
    today: date | None = None

    @field_validator("language")
    @classmethod
    def _known_language(cls, value: str | None) -> str | None:
        if value is not None and value not in LANGUAGES:
            raise ValueError("That language is not supported")
        return value


class RegenerateAnswer(BaseModel):
    # The calendar date where the user is, as with a new message.
    today: date | None = None


class TranslateMessage(BaseModel):
    # The language to translate the answer into, as a code.
    language: str

    @field_validator("language")
    @classmethod
    def _known_language(cls, value: str) -> str:
        if value not in LANGUAGES:
            raise ValueError("That language is not supported")
        return value


class TranslationResponse(BaseModel):
    language: str
    text: str


class SpeakMessage(BaseModel):
    # The language the answer is shown in: its own, or one it was translated into.
    language: str
    # An answer is read aloud in parts. This is the part asked for, from 0.
    part: int = Field(default=0, ge=0, le=200)

    @field_validator("language")
    @classmethod
    def _known_language(cls, value: str) -> str:
        if value not in LANGUAGES:
            raise ValueError("That language is not supported")
        return value


class SpokenPart(BaseModel):
    """One part of an answer read aloud."""

    part: int
    # How many parts the answer has in this language.
    parts: int
    # MP3, base64-encoded.
    audio: str


class Transcript(BaseModel):
    """What was said in a voice recording."""

    text: str
    # The code of the language that was spoken, to answer in. None when it could not be
    # told: the answer language then stays as it was.
    language: str | None
