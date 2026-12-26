"""Builds the only customer data that is ever sent to an AI provider.

Allowlist, not blocklist: a field leaves the app only if it is listed here. No name, email,
date of birth, share code, IDs or free text (injury notes, the raw allergies box).
"""

from pydantic import BaseModel

from app.db.models import Customer
from app.services.calculator import calculate_bmi, calculate_body_fat, classify_body_fat
from app.services.plan_generator import CONDITION_LABELS, avoided_tags_for, injury_level

_BODY_PARTS = {
    "knee", "lower_back", "upper_back", "shoulder", "elbow", "wrist", "hip", "ankle", "neck",
    "other",
}
_SEVERITIES = {"mild", "moderate", "severe", "chronic"}
_STATUSES = {"recovered", "recovering", "active_pain"}
_HANDLING = {
    "cleared": "recovered; nothing is excluded, start light",
    "exclude": "exercises that load this area are excluded",
    "protect": "exercises that load this area are excluded and volume is reduced",
}


class InjuryContext(BaseModel):
    body_part: str
    severity: str
    status: str
    handling: str


class PlanContext(BaseModel):
    age_band: str
    gender: str
    bmi: float | None
    # Worked out from the waist, neck and hip measurements, which are not sent themselves.
    body_fat_percent: float | None
    body_fat_category: str | None
    waist_to_height_ratio: float | None
    goal: str
    activity_level: str
    stress_level: str
    experience: str
    training_location: str
    training_days_per_week: int
    diet_type: str
    budget_level: str
    allergen_groups: list[str]
    injuries: list[InjuryContext]
    medical_conditions: list[str]
    safe_mode: bool


def _age_band(age: int | None) -> str:
    if age is None:
        return "unknown"
    if age < 18:
        return "under 18"
    if age >= 70:
        return "70 or over"
    low = 18 if age < 25 else age // 5 * 5
    high = 24 if age < 25 else low + 4
    return f"{low}-{high}"


def _known(value: str | None, allowed: set[str], default: str) -> str:
    return value if value in allowed else default


def build_context(customer: Customer) -> PlanContext:
    bmi = (
        calculate_bmi(customer.weight_kg, customer.height_cm)
        if customer.weight_kg and customer.height_cm
        else None
    )
    gender = _known(customer.gender, {"male", "female"}, "other")
    body_fat = (
        calculate_body_fat(
            gender, customer.height_cm, customer.waist_cm, customer.neck_cm, customer.hip_cm
        )
        if customer.height_cm
        else None
    )
    waist_to_height = (
        round(customer.waist_cm / customer.height_cm, 2)
        if customer.waist_cm and customer.height_cm
        else None
    )
    injuries = [
        InjuryContext(
            body_part=_known(injury.get("body_part"), _BODY_PARTS, "other"),
            severity=_known(injury.get("severity"), _SEVERITIES, "moderate"),
            status=_known(injury.get("recovery_status"), _STATUSES, "recovering"),
            handling=_HANDLING[injury_level(injury)],
        )
        for injury in customer.injuries or []
    ]
    # Anything outside the fixed list is sent only as "other", never as typed.
    conditions = sorted({c if c in CONDITION_LABELS else "other" for c in customer.medical_conditions or []})
    return PlanContext(
        age_band=_age_band(customer.age),
        gender=gender,
        bmi=bmi,
        body_fat_percent=body_fat,
        body_fat_category=classify_body_fat(gender, body_fat).lower() if body_fat else None,
        waist_to_height_ratio=waist_to_height,
        goal=customer.primary_goal or "maintain",
        activity_level=customer.activity_level or "moderate",
        stress_level=customer.stress_level or "medium",
        experience=customer.training_experience or "intermediate",
        training_location=customer.training_location or "gym",
        training_days_per_week=min(max(customer.training_days_per_week or 3, 2), 6),
        diet_type=customer.diet_type or "non_vegetarian",
        budget_level=customer.budget_level or "medium",
        allergen_groups=sorted(avoided_tags_for(customer)),
        injuries=injuries,
        medical_conditions=conditions,
        safe_mode=bool(conditions),
    )
