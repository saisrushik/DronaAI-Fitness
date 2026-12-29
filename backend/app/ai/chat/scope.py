"""Who the assistant is answering, and the shape every tool has."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date

from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat.days import users_today
from app.ai.guardrails.rules import without_instructions
from app.db.models import CustomerRequest, MedicalDocument, User
from app.schemas.chat import Person


@dataclass(frozen=True)
class ChatScope:
    """Who is chatting, and what they have chosen in this conversation (already checked)."""

    db: AsyncSession
    user: User
    # The person selected right now with an @mention, shown as a chip above the message box.
    focus: Person | None = None
    # Everyone mentioned so far in this session. A follow-up may be about any of them.
    people: list[Person] = field(default_factory=list)
    # The language to answer in, as a code. None means English.
    language: str | None = None
    # The calendar date where the user is, so "today" and "tomorrow" can be answered.
    today: date = field(default_factory=users_today)
    # The customer's medical documents attached in this session that still exist, oldest
    # first, and the one attached to the message being answered.
    documents: list[MedicalDocument] = field(default_factory=list)
    attached: MedicalDocument | None = None
    # Injury requests raised with the coach while this message was being answered.
    alerts: list[CustomerRequest] = field(default_factory=list)
    # Questions sent to the coach while this message was being answered. The assistant's
    # answer is saved on them as the AI answer.
    questions: list[CustomerRequest] = field(default_factory=list)
    # What a tool changed in the app while this message was being answered, in words for
    # the user. Shown when the assistant's own answer is lost, so nothing is sent twice.
    changes: list[str] = field(default_factory=list)

    @property
    def role(self) -> str:
        return "coach" if self.user.coach is not None else "customer"


@dataclass(frozen=True)
class ChatTool:
    tool: StructuredTool
    status: str  # shown to the user while the tool runs


class NoInput(BaseModel):
    pass


def make_tool(
    name: str,
    description: str,
    status: str,
    run: Callable[..., Awaitable[str]],
    args: type[BaseModel] = NoInput,
) -> ChatTool:
    async def cleaned(**given: object) -> str:
        # What a tool returns can hold text written by someone else: a handbook chunk, a
        # customer's request, an uploaded document. A line in it that reads like an
        # instruction to the assistant is taken out before the model sees it.
        return without_instructions(await run(**given))

    return ChatTool(
        StructuredTool.from_function(coroutine=cleaned, name=name, description=description, args_schema=args),
        status,
    )
