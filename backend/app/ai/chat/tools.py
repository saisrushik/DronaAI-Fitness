"""The tools the assistant can call, built for one user and one message.

Nothing about the user is put in the prompt except their first name. The assistant has to
ask for what it needs, and each tool can read only what that user may see:

- a customer's tools read that customer and nobody else, and take no person as an argument;
- a coach's customer tools take one argument, the customer, and accept only the short names
  of the coach's own customers that the coach has selected in this conversation. Anything
  else the model writes there is refused before a query is made.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, create_model
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat import alerts, lookups
from app.ai.graphs.workflow import Retriever
from app.ai.params import params
from app.db.models import Coach, Customer, CustomerRequest, User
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
    # Injury requests raised with the coach while this message was being answered.
    alerts: list[CustomerRequest] = field(default_factory=list)

    @property
    def role(self) -> str:
        return "coach" if self.user.coach is not None else "customer"


@dataclass(frozen=True)
class ChatTool:
    tool: StructuredTool
    status: str  # shown to the user while the tool runs


class _NoInput(BaseModel):
    pass


class _HandbookSearch(BaseModel):
    handbook: Literal["workout", "diet"] = Field(description="workout: training. diet: food and nutrition.")
    query: str = Field(description="What to look for, in a few words", min_length=3, max_length=200)


class _InjuryReport(BaseModel):
    description: str = Field(
        description="What happened, in one sentence: the body part, the exercise and when",
        min_length=5,
        max_length=400,
    )


def _tool(
    name: str,
    description: str,
    status: str,
    run: Callable[..., Awaitable[str]],
    args: type[BaseModel] = _NoInput,
) -> ChatTool:
    return ChatTool(
        StructuredTool.from_function(coroutine=run, name=name, description=description, args_schema=args),
        status,
    )


def _handbook_tool(retriever: Retriever) -> ChatTool:
    async def search_handbook(handbook: str, query: str) -> str:
        found = await retriever.retrieve(handbook, [query])
        if not found:
            return "The handbook has nothing on that."
        limit = params.retrieval.max_chunk_chars
        return "\n\n".join(f"[{d.metadata.get('heading', '')}]\n{d.page_content[:limit]}" for d in found)

    return _tool(
        "search_handbook",
        "Search the coach-approved handbooks for guidance on training (workout) or nutrition (diet).",
        "Searching the handbook",
        search_handbook,
        _HandbookSearch,
    )


# --- A customer's own tools ---


def _own_data_tools(db: AsyncSession, customer: Customer) -> list[ChatTool]:
    async def profile() -> str:
        return lookups.profile_text(customer)

    async def workout_plan() -> str:
        return await lookups.customer_plan_text(db, customer, "workout")

    async def diet_plan() -> str:
        return await lookups.customer_plan_text(db, customer, "diet")

    async def progress() -> str:
        return await lookups.progress_text(db, customer, params.chat.progress_days)

    return [
        _tool(
            "get_my_profile",
            "The customer's own goal, level, diet type, allergies, injuries, medical conditions "
            "and daily calorie and macro targets.",
            "Reading the profile",
            profile,
        ),
        _tool(
            "get_my_workout_plan",
            "The customer's own current workout plan: every training day with its exercises, sets and reps.",
            "Reading the workout plan",
            workout_plan,
        ),
        _tool(
            "get_my_diet_plan",
            "The customer's own current diet plan: the targets and every day's meals with portions.",
            "Reading the diet plan",
            diet_plan,
        ),
        _tool(
            "get_my_progress",
            "The customer's own recent check-ins (workouts, meals, mood, energy, sleep) and weight change.",
            "Reading recent progress",
            progress,
        ),
    ]


def _injury_tool(scope: ChatScope, customer: Customer) -> ChatTool:
    async def report_injury(description: str) -> str:
        if scope.alerts:
            return "The coach has already been alerted about this."
        request = await alerts.report_injury(scope.db, scope.user, customer, description)
        if request is None:
            return (
                "The coach has already been alerted several times today, so no new alert was "
                "sent. Tell the customer to contact their coach directly."
            )
        scope.alerts.append(request)
        return (
            "An alert has been sent to the coach. Tell the customer that their coach has been "
            "alerted. Do not ask whether to send it."
        )

    return _tool(
        "report_injury",
        "Alert the coach that the customer is hurt. Call it at once, without asking, when the "
        "customer says they are injured or in pain now. Not for a general question about "
        "injuries, an injury already in the profile or already reported in this conversation, "
        "or ordinary muscle soreness.",
        "Alerting your coach",
        report_injury,
        _InjuryReport,
    )


async def _customer_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    tools = _own_data_tools(scope.db, customer)
    if customer.coach_id is None:
        return tools

    async def my_coach() -> str:
        return await lookups.coach_text(scope.db, customer.coach_id)

    return [
        *tools,
        _tool(
            "get_my_coach",
            "The customer's coach: name, specialization, experience and what they wrote about themselves.",
            "Looking up your coach",
            my_coach,
        ),
        _injury_tool(scope, customer),
    ]


# --- A coach's tools ---


async def _selected_customers(scope: ChatScope, coach: Coach) -> dict[str, Customer]:
    """The customers selected in this conversation, by the short name used after @.
    Asked for with the coach's ID as well, so one who has left the roster is not found."""
    handles = {person.id: person.handle for person in scope.people if person.kind == "customer"}
    if not handles:
        return {}
    rows = await scope.db.scalars(
        select(Customer).where(Customer.id.in_(handles), Customer.coach_id == coach.id)
    )
    return {handles[customer.id]: customer for customer in rows.all()}


def _selected_customer_tools(db: AsyncSession, customers: dict[str, Customer]) -> list[ChatTool]:
    """Profile, plans and progress of the customers the coach selected. The only argument is
    which of them, and only their short names are accepted."""
    names = tuple(customers)
    choice = create_model(
        "CustomerChoice",
        customer=(Literal[names], Field(description=f"Which customer: one of {', '.join(names)}")),  # type: ignore[valid-type]
    )

    async def profile(customer: str) -> str:
        return lookups.profile_text(customers[customer])

    async def workout_plan(customer: str) -> str:
        return await lookups.coach_plan_text(db, customers[customer], "workout")

    async def diet_plan(customer: str) -> str:
        return await lookups.coach_plan_text(db, customers[customer], "diet")

    async def progress(customer: str) -> str:
        return await lookups.progress_text(db, customers[customer], params.chat.progress_days)

    return [
        _tool(
            "get_customer_profile",
            "A selected customer's goal, level, diet type, allergies, injuries, medical conditions "
            "and daily calorie and macro targets.",
            "Reading the profile",
            profile,
            choice,
        ),
        _tool(
            "get_customer_workout_plan",
            "A selected customer's current workout plan: every training day with its exercises, sets and reps.",
            "Reading the workout plan",
            workout_plan,
            choice,
        ),
        _tool(
            "get_customer_diet_plan",
            "A selected customer's current diet plan: the targets and every day's meals with portions.",
            "Reading the diet plan",
            diet_plan,
            choice,
        ),
        _tool(
            "get_customer_progress",
            "A selected customer's recent check-ins (workouts, meals, mood, energy, sleep) and weight change.",
            "Reading recent progress",
            progress,
            choice,
        ),
    ]


async def _coach_tools(scope: ChatScope, coach: Coach) -> list[ChatTool]:
    db = scope.db

    async def my_profile() -> str:
        return await lookups.own_coach_profile_text(db, coach)

    async def my_customers() -> str:
        return await lookups.customers_text(db, coach)

    tools = [
        _tool(
            "get_my_coach_profile",
            "The coach's own profile: specialization, experience, bio and number of customers.",
            "Reading your profile",
            my_profile,
        ),
        _tool(
            "list_my_customers",
            "The coach's customers: names and goals. No other details.",
            "Looking at your customers",
            my_customers,
        ),
    ]
    customers = await _selected_customers(scope, coach)
    return [*tools, *_selected_customer_tools(db, customers)] if customers else tools


async def tools_for(scope: ChatScope, retriever: Retriever | None) -> list[ChatTool]:
    """Every tool this user may use for this message."""
    user = scope.user
    if user.coach is not None:
        tools = await _coach_tools(scope, user.coach)
    elif user.customer is not None:
        tools = await _customer_tools(scope, user.customer)
    else:
        tools = []
    return [*tools, _handbook_tool(retriever)] if retriever is not None else tools
