"""What the LLM must return. Kept free of length and range limits so every provider's
structured-output mode accepts the schema; the limits are checked in code instead."""

from typing import Literal

from pydantic import BaseModel, Field

MealSession = Literal["Breakfast", "Lunch", "Snack", "Dinner"]


class ExercisePick(BaseModel):
    name: str = Field(description="Exact exercise name from the allowed list")
    note: str = Field(description="One short coaching cue for this person")


class WorkoutDay(BaseModel):
    focus: str = Field(description="Short session name, for example 'Lower body strength'")
    exercises: list[ExercisePick] = Field(description="3 to 6 exercises from the allowed list")
    rationale: str = Field(description="One or two sentences: why this session suits the person")


class WorkoutDraft(BaseModel):
    overview: str = Field(description="Two to four sentences explaining the plan as a whole")
    days: list[WorkoutDay] = Field(description="One entry per training day, in weekly order")
    warm_up: str = Field(description="A short warm-up routine for these sessions")
    cool_down: str = Field(description="A short cool-down routine")
    progression: str = Field(description="How to progress over the next four weeks")


class MealPick(BaseModel):
    name: str = Field(description="Short meal name")
    items: list[str] = Field(description="2 to 5 exact food names from the allowed list")
    rationale: str = Field(description="One sentence: why this meal suits the person")


class SessionPicks(BaseModel):
    session: MealSession
    options: list[MealPick] = Field(description="2 to 4 different meals for this time of day")


class DietDraft(BaseModel):
    overview: str = Field(description="Two to four sentences explaining the plan as a whole")
    sessions: list[SessionPicks] = Field(description="Exactly one entry per meal session")
    tips: str = Field(description="Two or three practical tips for following the plan")
