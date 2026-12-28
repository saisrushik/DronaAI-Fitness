"""The tools the assistant can call, built for one user and one message.

Nothing about the user is put in the prompt except their first name. The assistant has to
ask for what it needs, and each tool can read only what that user may see:

- a customer's tools read that customer and nobody else, and take no person as an argument;
- a plan can be asked for whole, or for one day ("tomorrow", "Friday"). Which weekday that
  is, is worked out here from the user's date, not by the model;
- a customer can read their own health metrics and log a measurement they give
  (health_tools.py), and read their own medical history (medical_tools.py);
- a customer with a coach can also send the coach a request and follow it, and a coach can
  read, answer and decline their own customers' requests (request_tools.py);
- a coach's customer tools take one argument, the customer, and accept only the short names
  of the coach's own customers that the coach has selected in this conversation. Anything
  else the model writes there is refused before a query is made.
"""

from typing import Literal

from pydantic import BaseModel, Field, create_model, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.chat import alerts, lookups
from app.ai.chat.days import DAY_CHOICES, as_day_choice, weekday_asked_for
from app.ai.chat.health_tools import health_tools
from app.ai.chat.medical_tools import customer_medical_history_text, medical_tools
from app.ai.chat.request_tools import coach_request_tools, customer_request_tools
from app.ai.chat.scope import ChatScope, ChatTool, make_tool
from app.ai.graphs.workflow import Retriever
from app.ai.params import params
from app.db.models import Coach, Customer


class _HandbookSearch(BaseModel):
    handbook: Literal["workout", "diet"] = Field(description="workout: training. diet: food and nutrition.")
    query: str = Field(description="What to look for, in a few words", min_length=3, max_length=200)


class _InjuryReport(BaseModel):
    description: str = Field(
        description="What happened, in one sentence: the body part, the exercise and when",
        min_length=5,
        max_length=400,
    )


class _PlanDay(BaseModel):
    day: Literal[DAY_CHOICES] | None = Field(  # type: ignore[valid-type]
        default=None,
        description=(
            "Give it when the question is about one day: today, tomorrow, yesterday or a "
            "weekday. Only that day of the plan is returned. Leave it out for the whole week."
        ),
    )

    @field_validator("day", mode="before")
    @classmethod
    def _as_written(cls, value: object) -> object:
        return as_day_choice(value) if isinstance(value, str) else value


def _weekday(scope: ChatScope, day: str | None) -> str | None:
    return weekday_asked_for(day, scope.today) if day else None


def _handbook_tool(retriever: Retriever) -> ChatTool:
    async def search_handbook(handbook: str, query: str) -> str:
        found = await retriever.retrieve(handbook, [query])
        if not found:
            return "The handbook has nothing on that."
        limit = params.retrieval.max_chunk_chars
        return "\n\n".join(f"[{d.metadata.get('heading', '')}]\n{d.page_content[:limit]}" for d in found)

    return make_tool(
        "search_handbook",
        "Search the coach-approved handbooks for guidance on training (workout) or nutrition (diet).",
        "Searching the handbook",
        search_handbook,
        _HandbookSearch,
    )


# --- A customer's own tools ---


def _own_data_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    db = scope.db

    async def profile() -> str:
        return lookups.profile_text(customer)

    async def workout_plan(day: str | None = None) -> str:
        return await lookups.customer_plan_text(db, customer, "workout", _weekday(scope, day))

    async def diet_plan(day: str | None = None) -> str:
        return await lookups.customer_plan_text(db, customer, "diet", _weekday(scope, day))

    async def progress() -> str:
        return await lookups.progress_text(db, customer, params.chat.progress_days)

    return [
        make_tool(
            "get_my_profile",
            "The customer's own goal, level, diet type, allergies, injuries, medical conditions "
            "and daily calorie and macro targets.",
            "Reading the profile",
            profile,
        ),
        make_tool(
            "get_my_workout_plan",
            "The customer's own current workout plan: every training day with its exercises, sets "
            "and reps. With a day, only that day's session, or that it is a rest day.",
            "Reading the workout plan",
            workout_plan,
            _PlanDay,
        ),
        make_tool(
            "get_my_diet_plan",
            "The customer's own current diet plan: the targets and every day's meals with portions. "
            "With a day, only that day's meals.",
            "Reading the diet plan",
            diet_plan,
            _PlanDay,
        ),
        make_tool(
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

    return make_tool(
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
    tools = [
        *_own_data_tools(scope, customer),
        *health_tools(scope, customer),
        *medical_tools(scope, customer),
    ]
    if customer.coach_id is None:
        return tools

    async def my_coach() -> str:
        return await lookups.coach_text(scope.db, customer.coach_id)

    return [
        *tools,
        make_tool(
            "get_my_coach",
            "The customer's coach: name, specialization, experience and what they wrote about themselves.",
            "Looking up your coach",
            my_coach,
        ),
        _injury_tool(scope, customer),
        *customer_request_tools(scope, customer),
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


def _selected_customer_tools(scope: ChatScope, customers: dict[str, Customer]) -> list[ChatTool]:
    """Profile, plans, progress and medical history of the customers the coach selected. The
    argument is which of them, and only their short names are accepted. A plan can also be
    asked for one day."""
    db = scope.db
    names = tuple(customers)
    which = (Literal[names], Field(description=f"Which customer: one of {', '.join(names)}"))  # type: ignore[valid-type]
    choice = create_model("CustomerChoice", customer=which)
    plan_choice = create_model("CustomerPlanChoice", __base__=_PlanDay, customer=which)

    async def profile(customer: str) -> str:
        return lookups.profile_text(customers[customer])

    async def workout_plan(customer: str, day: str | None = None) -> str:
        return await lookups.coach_plan_text(db, customers[customer], "workout", _weekday(scope, day))

    async def diet_plan(customer: str, day: str | None = None) -> str:
        return await lookups.coach_plan_text(db, customers[customer], "diet", _weekday(scope, day))

    async def progress(customer: str) -> str:
        return await lookups.progress_text(db, customers[customer], params.chat.progress_days)

    async def medical(customer: str) -> str:
        return await customer_medical_history_text(scope, customers[customer])

    return [
        make_tool(
            "get_customer_profile",
            "A selected customer's goal, level, diet type, allergies, injuries, medical conditions "
            "and daily calorie and macro targets.",
            "Reading the profile",
            profile,
            choice,
        ),
        make_tool(
            "get_customer_workout_plan",
            "A selected customer's current workout plan: every training day with its exercises, sets "
            "and reps. With a day, only that day's session, or that it is a rest day.",
            "Reading the workout plan",
            workout_plan,
            plan_choice,
        ),
        make_tool(
            "get_customer_diet_plan",
            "A selected customer's current diet plan: the targets and every day's meals with portions. "
            "With a day, only that day's meals.",
            "Reading the diet plan",
            diet_plan,
            plan_choice,
        ),
        make_tool(
            "get_customer_progress",
            "A selected customer's recent check-ins (workouts, meals, mood, energy, sleep) and weight change.",
            "Reading recent progress",
            progress,
            choice,
        ),
        make_tool(
            "get_customer_medical_history",
            "A selected customer's medical history: the app's analysis of the medical documents "
            "they uploaded, with the findings, the conditions the documents state, medicines and "
            "advice as written, and precautions for training and eating.",
            "Reading the medical history",
            medical,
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
        make_tool(
            "get_my_coach_profile",
            "The coach's own profile: specialization, experience, bio and number of customers.",
            "Reading your profile",
            my_profile,
        ),
        make_tool(
            "list_my_customers",
            "The coach's customers: names and goals. No other details.",
            "Looking at your customers",
            my_customers,
        ),
    ]
    tools += coach_request_tools(scope, coach)
    customers = await _selected_customers(scope, coach)
    return [*tools, *_selected_customer_tools(scope, customers)] if customers else tools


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
