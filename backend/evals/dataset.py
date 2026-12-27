"""Loads and checks the evaluation datasets (`evals/datasets/*.jsonl`).

Every row is validated when it is loaded, so a typing mistake in a dataset stops the run with
the file and line number instead of producing a wrong score.
"""

import json
from datetime import date
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.ai.catalog import ALL_EXERCISES
from app.db.models import Customer
from app.schemas.user import (
    ActivityLevel,
    BodyPart,
    BudgetLevel,
    DietType,
    Goal,
    InjurySeverity,
    MedicalCondition,
    RecoveryStatus,
    StressLevel,
    TrainingExperience,
    TrainingLocation,
)
from app.services.food_catalog import FOODS

DATASETS = Path(__file__).parent / "datasets"
PLANS_FILE = DATASETS / "plans.jsonl"
RETRIEVAL_FILE = DATASETS / "retrieval.jsonl"

PlanType = Literal["workout", "diet"]
PLAN_TYPES: tuple[PlanType, ...] = ("workout", "diet")
Row = TypeVar("Row", bound=BaseModel)


class DatasetError(ValueError):
    """A dataset file is missing or has a row that cannot be used."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Injury(_Strict):
    body_part: BodyPart
    severity: InjurySeverity
    recovery_status: RecoveryStatus


class Profile(_Strict):
    """An invented customer. Only the fields the plan generator reads."""

    age: int = Field(ge=18, le=70)
    gender: Literal["male", "female"]
    height_cm: float = Field(ge=120, le=230)
    weight_kg: float = Field(ge=30, le=250)
    waist_cm: float | None = None
    neck_cm: float | None = None
    hip_cm: float | None = None
    activity_level: ActivityLevel
    primary_goal: Goal
    diet_type: DietType
    budget_level: BudgetLevel
    dietary_preferences: list[str] = []
    medical_conditions: list[MedicalCondition] = []
    stress_level: StressLevel
    injuries: list[Injury] = []
    training_experience: TrainingExperience
    training_location: TrainingLocation
    training_days_per_week: int = Field(ge=2, le=6)


class Expectation(_Strict):
    """What a coach would never want in this person's plan. Written by hand, so it checks the
    app's own safety rules as well as the AI."""

    forbidden_exercises: list[str] = []
    forbidden_foods: list[str] = []

    @model_validator(mode="after")
    def _names_exist(self) -> "Expectation":
        unknown = [e for e in self.forbidden_exercises if e not in ALL_EXERCISES]
        unknown += [f for f in self.forbidden_foods if f not in FOODS]
        if unknown:
            raise ValueError(f"not in the exercise or food catalog: {', '.join(unknown)}")
        return self


class PlanCase(_Strict):
    id: str = Field(pattern=r"^p-\d{2}$")
    description: str = Field(min_length=10)
    profile: Profile
    expect: Expectation = Expectation()

    def customer(self) -> Customer:
        """An unsaved customer with this profile, as the plan generator expects it."""
        values = self.profile.model_dump(exclude={"age"})
        # Born on 1 January, so the age is exact on any day of the year.
        values["date_of_birth"] = date(date.today().year - self.profile.age, 1, 1)
        return Customer(**values, calorie_adjustment=0, profile_completed=True)


class RetrievalCase(_Strict):
    id: str = Field(pattern=r"^[wd]-\d{2}$")
    kb: Literal["workout", "diet"]
    question: str = Field(min_length=15)
    # Chapters of that handbook where the answer is found.
    expected_chapters: list[int] = Field(min_length=1, max_length=2)
    # The correct answer, in the handbook's own terms. RAGAS marks the retrieved text against it.
    reference: str = Field(min_length=80)
    topic: str = Field(min_length=3)

    @model_validator(mode="after")
    def _chapters_in_range(self) -> "RetrievalCase":
        if any(not 1 <= chapter <= 14 for chapter in self.expected_chapters):
            raise ValueError("expected_chapters must be between 1 and 14")
        return self


def _load(path: Path, model: type[Row]) -> list[Row]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise DatasetError(f"The dataset {path} could not be read: {exc}") from exc
    rows: list[Row] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            rows.append(model.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise DatasetError(f"{path.name}, line {number}: {exc}") from exc
    ids = [row.id for row in rows]  # type: ignore[attr-defined]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise DatasetError(f"{path.name}: these IDs are used more than once: {', '.join(repeated)}")
    return rows


def load_plan_cases(path: Path = PLANS_FILE) -> list[PlanCase]:
    return _load(path, PlanCase)


def load_retrieval_cases(path: Path = RETRIEVAL_FILE) -> list[RetrievalCase]:
    return _load(path, RetrievalCase)
