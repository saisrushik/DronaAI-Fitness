"""Response shapes of the medical documents API."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Finding(BaseModel):
    name: str
    value: str = ""
    reference_range: str = ""
    flag: Literal["normal", "high", "low", "abnormal", "not_stated"] = "not_stated"


class Analysis(BaseModel):
    """What the app worked out from the document. Not a diagnosis."""

    document_type: str
    report_date: str = ""
    summary: str
    findings: list[Finding] = []
    # Diagnoses or conditions the document itself states.
    conditions: list[str] = []
    medicines: list[str] = []
    doctor_advice: list[str] = []
    exercise_precautions: list[str] = []
    diet_precautions: list[str] = []
    # Body areas the document says to protect (knee, lower_back, ...). Exercises that load
    # them are left out of new workout plans, as for an injury in the profile.
    protect_areas: list[str] = []
    # Conditions it states, in the app's own codes (hypertension, diabetes, ...). New workout
    # plans are drafted in safe mode for them.
    condition_codes: list[str] = []


class MedicalDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    file_name: str
    file_type: Literal["pdf", "png", "jpg"]
    size_bytes: int
    pages: int | None
    # Where it was uploaded: the profile page or a chat.
    source: Literal["profile", "chat"]
    analysis: Analysis
    created_at: datetime
