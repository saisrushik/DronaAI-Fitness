"""The assistant's tools for a customer's body: reading their health metrics and logging a
measurement they give.

What reaches an AI provider: the results of the app's calculators (the My Stats page), and
the numbers the customer typed themselves. The measurements stored in the app are never
written out, here or anywhere else in the chat.
"""

from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app.ai.chat import lookups
from app.ai.chat.scope import ChatScope, ChatTool, make_tool
from app.db.models import Customer
from app.schemas.user import MeasurementCreate
from app.services import measurements

KG_PER_LB = 0.45359237
CM_PER_INCH = 2.54
_LABELS = {
    "weight_kg": "weight",
    "height_cm": "height",
    "waist_cm": "waist",
    "neck_cm": "neck",
    "hip_cm": "hip",
}
# A new value this far from the one on record, as a share of it, is read back to the customer
# before it is saved: a mistyped or misread number would change their calorie targets.
_BIG_CHANGE = {"weight_kg": 0.10, "height_cm": 0.03, "waist_cm": 0.15, "neck_cm": 0.15, "hip_cm": 0.15}


class _Measurements(BaseModel):
    weight: float | None = Field(default=None, gt=0, description="Body weight, in weight_unit")
    height: float | None = Field(default=None, gt=0, description="Height, in length_unit")
    waist: float | None = Field(default=None, gt=0, description="Waist, in length_unit")
    neck: float | None = Field(default=None, gt=0, description="Neck, in length_unit")
    hip: float | None = Field(default=None, gt=0, description="Hip, in length_unit")
    weight_unit: Literal["kg", "lb"] = Field(default="kg", description="The unit the customer used for weight")
    length_unit: Literal["cm", "in"] = Field(
        default="cm", description="The unit the customer used for height, waist, neck and hip"
    )
    confirmed: bool = Field(
        default=False,
        description="True only after the customer has confirmed a number this tool asked about",
    )


def _metric(value: float | None, factor: float) -> float | None:
    """The value in the app's unit (kg or cm), to one decimal. Done here, not by the model."""
    return None if value is None else round(value * factor, 1)


def _problems(error: ValidationError) -> str:
    found = []
    for problem in error.errors():
        field = _LABELS.get(str(problem["loc"][0]) if problem["loc"] else "", "")
        message = problem["msg"].removeprefix("Value error, ")
        found.append(f"{field}: {message}" if field else message)
    return "; ".join(found)


def _summary(values: dict[str, float | None]) -> str:
    return ", ".join(
        f"{_LABELS[field]} {value:g} {'kg' if field == 'weight_kg' else 'cm'}"
        for field, value in values.items()
        if value is not None
    )


def _far_from_record(customer: Customer, values: dict[str, float | None]) -> list[str]:
    """The measurements whose new value is a long way from the one on record."""
    far = []
    for field, value in values.items():
        current = getattr(customer, field)
        if value is not None and current and abs(value - current) / current > _BIG_CHANGE[field]:
            far.append(_LABELS[field])
    return far


def health_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    """For every customer, with or without a coach."""
    logged = False  # one log entry for one message

    async def health_metrics() -> str:
        return lookups.health_metrics_text(customer)

    async def log_measurements(
        weight: float | None = None,
        height: float | None = None,
        waist: float | None = None,
        neck: float | None = None,
        hip: float | None = None,
        weight_unit: str = "kg",
        length_unit: str = "cm",
        confirmed: bool = False,
    ) -> str:
        nonlocal logged
        if logged:
            return "Measurements were already logged while answering this message. Do not log again."
        length = CM_PER_INCH if length_unit == "in" else 1.0
        values = {
            "weight_kg": _metric(weight, KG_PER_LB if weight_unit == "lb" else 1.0),
            "height_cm": _metric(height, length),
            "waist_cm": _metric(waist, length),
            "neck_cm": _metric(neck, length),
            "hip_cm": _metric(hip, length),
        }
        try:
            MeasurementCreate(**values)
        except ValidationError as error:
            return f"Nothing was logged. {_problems(error)}. Ask the customer to check the number and the unit."
        far = _far_from_record(customer, values)
        if far and not confirmed:
            return (
                f"Nothing was logged yet. The {' and '.join(far)} given ({_summary(values)}) is a long "
                "way from the last value on record. Read the number and its unit back to the "
                "customer and ask if it is right. Only if they say yes, call this again with "
                "confirmed set to true."
            )
        await measurements.log_measurement(scope.db, scope.user, customer, values)
        logged = True
        summary = _summary(values)
        scope.changes.append(f"Your measurements were logged: {summary}.")
        return (
            f"Logged: {summary}. The health metrics and daily targets now use these values. Tell "
            "the customer what was logged."
        )

    return [
        make_tool(
            "get_my_health_metrics",
            "The customer's health metrics as the app works them out: BMI, BMR, maintenance "
            "calories, daily calorie and macro targets, body fat, lean body mass, ideal and "
            "healthy weight, and heart-rate zones.",
            "Reading your health metrics",
            health_metrics,
        ),
        make_tool(
            "log_measurements",
            "Record body measurements the customer gives: weight, height, waist, neck, hip. Only "
            "when they ask for a measurement to be recorded, with exactly the numbers and units "
            "they gave. Leave out what they did not give.",
            "Logging your measurements",
            log_measurements,
            _Measurements,
        ),
    ]
