"""The tools the assistant can call, built for one user and one message.

Nothing about the user is put in the prompt except their first name. The assistant has to
ask for what it needs, and each tool is bound to data that user may see: a customer's tools
read only that customer; a coach's customer tools exist only while one of their own customers
is selected, and read only that customer. The model cannot widen this by what it writes,
because no tool takes a person as an argument.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat import lookups
from app.ai.graphs.workflow import Retriever
from app.ai.params import params
from app.db.models import Coach, Customer, Notification, User
from app.schemas.chat import Person

REPORTS_PER_DAY = 3
_REPORT_PREFIX = "asked the chat assistant to tell you"


@dataclass(frozen=True)
class ChatScope:
    """Who is chatting, and the person they selected with an @mention (already checked)."""

    db: AsyncSession
    user: User
    focus: Person | None = None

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


class _CoachReport(BaseModel):
    summary: str = Field(
        description="What the coach needs to know, in one or two sentences, in the customer's own terms",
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


def _customer_data_tools(
    db: AsyncSession, customer: Customer, whose: str, prefix: str, for_coach: bool
) -> list[ChatTool]:
    """Profile, plans and progress of one customer. `whose` words the descriptions."""
    plan = lookups.coach_plan_text if for_coach else lookups.customer_plan_text

    async def profile() -> str:
        return lookups.profile_text(customer)

    async def workout_plan() -> str:
        return await plan(db, customer, "workout")

    async def diet_plan() -> str:
        return await plan(db, customer, "diet")

    async def progress() -> str:
        return await lookups.progress_text(db, customer, params.chat.progress_days)

    return [
        _tool(
            f"{prefix}_profile",
            f"{whose} goal, level, diet type, allergies, injuries, medical conditions and "
            "daily calorie and macro targets.",
            "Reading the profile",
            profile,
        ),
        _tool(
            f"{prefix}_workout_plan",
            f"{whose} current workout plan: every training day with its exercises, sets and reps.",
            "Reading the workout plan",
            workout_plan,
        ),
        _tool(
            f"{prefix}_diet_plan",
            f"{whose} current diet plan: the targets and every day's meals with portions.",
            "Reading the diet plan",
            diet_plan,
        ),
        _tool(
            f"{prefix}_progress",
            f"{whose} recent check-ins (workouts, meals, mood, energy, sleep) and weight change.",
            "Reading recent progress",
            progress,
        ),
    ]


def _report_tool(db: AsyncSession, user: User, customer: Customer, coach_user_id: object) -> ChatTool:
    async def report_to_coach(summary: str) -> str:
        since = datetime.now(timezone.utc) - timedelta(days=1)
        sent = await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(
                Notification.customer_id == customer.id,
                Notification.created_at >= since,
                Notification.message.contains(_REPORT_PREFIX),
            )
        )
        if (sent or 0) >= REPORTS_PER_DAY:
            return "The coach has already been told several times today. Suggest speaking to the coach directly."
        message = f"{user.first_name} {_REPORT_PREFIX}: {' '.join(summary.split())}"
        db.add(
            Notification(user_id=coach_user_id, customer_id=customer.id, kind="health", message=message[:600])
        )
        # Saved at once: the coach must hear about it even if the rest of the answer is lost.
        await db.commit()
        return "The coach has been notified."

    return _tool(
        "report_to_coach",
        "Send the coach a notification about pain, an injury or a health worry. "
        "Use it only after the customer has said yes to telling their coach.",
        "Telling your coach",
        report_to_coach,
        _CoachReport,
    )


async def _customer_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    db = scope.db
    tools = _customer_data_tools(db, customer, "The customer's own", "get_my", for_coach=False)
    if customer.coach_id is None:
        return tools

    async def my_coach() -> str:
        return await lookups.coach_text(db, customer.coach_id)

    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    return [
        *tools,
        _tool(
            "get_my_coach",
            "The customer's coach: name, specialization, experience and what they wrote about themselves.",
            "Looking up your coach",
            my_coach,
        ),
        _report_tool(db, scope.user, customer, coach_user_id),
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
    if scope.focus is None:
        return tools
    # Asked for with the coach's ID as well, so a customer who has left the roster is not found.
    customer = await db.scalar(
        select(Customer).where(Customer.id == scope.focus.id, Customer.coach_id == coach.id)
    )
    if customer is None:
        return tools
    return [
        *tools,
        *_customer_data_tools(db, customer, f"{scope.focus.name}'s", "get_customer", for_coach=True),
    ]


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
