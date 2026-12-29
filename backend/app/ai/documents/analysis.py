"""Turns the text of a medical document into the analysis the app keeps.

The text is read by one provider only (see `documents.analysis_providers` in params.yaml).
What comes back has no place for a name or a number that identifies the person; names are
taken out once more before it is stored.

Each document is a run in LangSmith, `medical_document`, with the reading
(`sarvam_document_ai`) and the analysis (`sarvam_document_analysis`) inside it. A trace
shows sizes, counts and how long each step took. The file, its name, the text read from
it and what the analysis says are never copied there.
"""

import re
from functools import lru_cache

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langsmith import tracing_context
from pydantic import BaseModel, Field, model_validator

from app.ai import prompts
from app.ai.config import ai_settings
from app.ai.documents.reader import DocumentError, DocumentReader, ReadDocument, SarvamDocumentReader
from app.ai.documents.redact import redact
from app.ai.gateway.errors import AllProvidersFailed
from app.ai.gateway.providers import build_providers
from app.ai.gateway.router import LLMGateway
from app.ai.params import params
from app.ai.tracing import sarvam_call
from app.services.plan_generator import CONDITION_LABELS, INJURY_EXCLUSIONS

# Less text than this is a blank page, a photo of something else, or a failed scan.
MIN_TEXT_CHARS = 40
FLAGS = ("normal", "high", "low", "abnormal", "not_stated")
_MAX_ITEMS = {
    "findings": 40,
    "conditions": 10,
    "medicines": 15,
    "doctor_advice": 10,
    "exercise_precautions": 6,
    "diet_precautions": 6,
}
_SWITCHED_OFF = "Document analysis is switched off."
# The app's own lists. Anything else the model writes in these two fields is dropped.
BODY_AREAS = tuple(area for area in INJURY_EXCLUSIONS if area != "other")
CONDITION_CODES = tuple(code for code in CONDITION_LABELS if code != "other")

_NUMBER = r"\d+(?:\.\d+)?"
_NUMBERS = re.compile(_NUMBER)
_BETWEEN = re.compile(rf"^\D*({_NUMBER})\s*(?:-|\u2013|to)\s*({_NUMBER})\D*$", re.IGNORECASE)
_UPPER_LIMIT = re.compile(rf"^\s*(?:below|less than|under|up to|upto|<=?)\s*({_NUMBER})\D*$", re.IGNORECASE)
_LOWER_LIMIT = re.compile(rf"^\s*(?:above|more than|over|greater than|>=?)\s*({_NUMBER})\D*$", re.IGNORECASE)
# A value this many times outside the range is in another unit (2.6 lakh against 150000),
# so the two cannot be compared.
_OTHER_UNIT = 20


class Finding(BaseModel):
    name: str = Field(description="The test or the structure examined, as written")
    value: str = Field(description="The result as written, or what was found")
    # Asked for on its own: left to the value, the unit is often dropped.
    unit: str = Field(default="", description="The unit of the result as written, such as mg/dL. Empty if none")
    reference_range: str = Field(default="", description="The normal range as printed, or empty")
    flag: str = Field(default="not_stated", description="normal, high, low, abnormal or not_stated")

    @property
    def shown(self) -> str:
        """The result with its unit, once."""
        value, unit = self.value.strip(), self.unit.strip()
        return f"{value} {unit}" if unit and unit.lower() not in value.lower() else value


class ReportAnalysis(BaseModel):
    """What the app keeps of a medical document. Every field is asked for, because a model
    tends to leave out a field it is allowed to leave out."""

    is_medical_document: bool = Field(description="False for anything that is not a medical document")
    document_type: str = Field(description='A few words, such as "blood test report". Empty if not medical')
    report_date: str = Field(description="The date of the report or test as written, or empty")
    summary: str = Field(description="Two to four plain sentences on what the document is and says")
    findings: list[Finding] = Field(description="One entry for each test result or imaging finding")
    conditions: list[str] = Field(description="Diagnoses or conditions the document itself states")
    medicines: list[str] = Field(description="Each medicine with its dose and instructions as written")
    doctor_advice: list[str] = Field(description="Advice or instructions written on the document")
    exercise_precautions: list[str] = Field(description="What a coach should keep in mind for training")
    diet_precautions: list[str] = Field(description="What a coach should keep in mind for eating")
    protect_areas: list[str] = Field(
        description=f"Body areas the document says to protect, only from: {', '.join(BODY_AREAS)}"
    )
    condition_codes: list[str] = Field(
        description=f"Conditions the document states, only from: {', '.join(CONDITION_CODES)}"
    )

    @model_validator(mode="after")
    def _has_a_summary(self) -> "ReportAnalysis":
        # Raised as a format error, so the gateway asks the model to correct its answer.
        if self.is_medical_document and not self.summary.strip():
            raise ValueError("summary is empty: write two to four sentences about the document")
        return self


def flag_from_range(value: str, reference_range: str) -> str | None:
    """Whether a result is high, low or normal, worked out from the range printed beside it.
    None when that cannot be done safely: no single number, a range in words, another unit."""
    numbers = _NUMBERS.findall(value.replace(",", ""))
    if len(numbers) != 1:
        return None
    number = float(numbers[0])
    printed = reference_range.replace(",", "").strip()
    low = high = None
    if match := _BETWEEN.match(printed):
        low, high = float(match[1]), float(match[2])
    elif match := _UPPER_LIMIT.match(printed):
        high = float(match[1])
    elif match := _LOWER_LIMIT.match(printed):
        low = float(match[1])
    else:
        return None
    bounds = [bound for bound in (low, high) if bound]
    if not bounds or number > max(bounds) * _OTHER_UNIT or number < min(bounds) / _OTHER_UNIT:
        return None
    if low is not None and high is not None:
        return "low" if number < low else "high" if number > high else "normal"
    if high is not None:
        # "below 5.7": 5.7 itself is not below it. "up to 45": 45 is still inside.
        inclusive = printed.lower().startswith(("up to", "upto", "<="))
        return "normal" if number < high or (inclusive and number == high) else "high"
    inclusive = printed.startswith(">=")
    return "normal" if number > low or (inclusive and number == low) else "low"


def _flag(finding: Finding) -> str:
    """The flag that is stored: the one worked out from the printed range where there is
    one, otherwise the model's own, if it is one of the known flags."""
    worked_out = flag_from_range(finding.value, finding.reference_range)
    if worked_out:
        return worked_out
    given = finding.flag.strip().lower().replace(" ", "_")
    return given if given in FLAGS else "not_stated"


def wrong_flags(analysis: ReportAnalysis) -> list[str]:
    """The findings whose flag from the model disagrees with the printed range, as lines
    that can be shown to the model."""
    lines = []
    for finding in analysis.findings:
        right = flag_from_range(finding.value, finding.reference_range)
        given = finding.flag.strip().lower()
        # "abnormal" for a result that is high or low is loose, not wrong; no flag at all
        # is filled in when the record is stored. Neither is worth asking again for.
        agrees = given == right or (given == "abnormal" and right != "normal")
        if right and given in ("normal", "high", "low", "abnormal") and not agrees:
            lines.append(f"- {finding.name}: {finding.shown} against {finding.reference_range} is {right}")
    return lines


def unavailable_reason() -> str | None:
    """Why documents cannot be analysed right now, or None if they can."""
    if not ai_settings.AI_ENABLED or get_reader() is None or not get_gateway().provider_names:
        return _SWITCHED_OFF
    return None


@lru_cache
def get_reader() -> DocumentReader | None:
    """None when there is no Sarvam key."""
    key = ai_settings.key_for("sarvam")
    if not key:
        return None
    settings = params.documents
    return SarvamDocumentReader(
        key,
        language=settings.language,
        timeout_seconds=settings.read_timeout_seconds,
        poll_seconds=settings.poll_seconds,
    )


@lru_cache
def get_gateway() -> LLMGateway:
    """A gateway of its own, with only the providers that may read a document's text."""
    allowed = params.documents.analysis_providers
    providers = [provider for provider in build_providers(ai_settings) if provider.name in allowed]
    return LLMGateway(providers, secrets=ai_settings.secret_values())


def _short(text: str, limit: int, names: tuple[str, ...]) -> str:
    return redact(" ".join(str(text).split()), names)[:limit].strip()


def _known(values: list[str], allowed: tuple[str, ...]) -> list[str]:
    """The values that are on the app's list, each once, in the order given."""
    tidy = [value.strip().lower().replace(" ", "_") for value in values]
    return [value for value in dict.fromkeys(tidy) if value in allowed]


def clean(analysis: ReportAnalysis, names: tuple[str, ...] = ()) -> dict:
    """The analysis as it is stored: lengths held to what the pages show, flags to the known
    ones, and the person's name taken out of every text once more."""
    stored: dict = {
        "document_type": _short(analysis.document_type, 80, names) or "medical document",
        "report_date": _short(analysis.report_date, 40, names),
        "summary": _short(analysis.summary, 900, names),
        "findings": [
            {
                "name": _short(finding.name, 100, names),
                "value": _short(finding.shown, 200, names),
                "reference_range": _short(finding.reference_range, 80, names),
                "flag": _flag(finding),
            }
            for finding in analysis.findings[: _MAX_ITEMS["findings"]]
            if finding.name.strip()
        ],
    }
    for field in ("conditions", "medicines", "doctor_advice", "exercise_precautions", "diet_precautions"):
        lines = [_short(line, 240, names) for line in getattr(analysis, field)[: _MAX_ITEMS[field]]]
        stored[field] = [line for line in lines if line]
    stored["protect_areas"] = _known(analysis.protect_areas, BODY_AREAS)
    stored["condition_codes"] = _known(analysis.condition_codes, CONDITION_CODES)
    return stored


async def _analysed(gateway: LLMGateway, messages: list[BaseMessage]) -> ReportAnalysis:
    """The model's record of the document. If it calls a result high or low against the
    printed range, it is told so and asked once more, so that its summary and precautions
    do not rest on the mistake. The stored flags come from the range either way."""
    budget = params.documents.analysis_budget_seconds
    analysis, _ = await gateway.generate(messages, ReportAnalysis, budget)
    wrong = wrong_flags(analysis)
    if not wrong:
        return analysis
    correction = (
        "Some flags in your record do not match the ranges printed on the document:\n"
        + "\n".join(wrong)
        + "\nFill in the whole record again with these corrected. Do not describe these results "
        "in any other way in the summary, the conditions or the precautions."
    )
    try:
        corrected, _ = await gateway.generate(
            [*messages, AIMessage(content=analysis.model_dump_json()), HumanMessage(content=correction)],
            ReportAnalysis,
            budget,
        )
    except AllProvidersFailed:
        return analysis  # the first record is kept; its flags are still put right when stored
    return corrected if corrected.is_medical_document else analysis


# --- What a trace shows: sizes and counts, never the document ---


def _the_file(inputs: dict) -> dict:
    return {"file_type": inputs.get("file_type"), "file_bytes": len(inputs.get("content") or b"")}


def _what_was_read(read: ReadDocument) -> dict:
    return {"pages": read.pages, "characters": len(read.text)}


def _size_of_the_text(inputs: dict) -> dict:
    return {"characters": sum(len(str(message.content)) for message in inputs.get("messages") or [])}


def _counts(analysis: ReportAnalysis) -> dict:
    return {
        "is_medical_document": analysis.is_medical_document,
        **{field: len(getattr(analysis, field)) for field in _MAX_ITEMS},
    }


def _pages_and_counts(result: tuple[dict, int]) -> dict:
    stored, pages = result
    return {"pages": pages, **{field: len(stored.get(field) or []) for field in _MAX_ITEMS}}


@sarvam_call(
    "sarvam_document_ai", "document_ai", run_type="tool", process_inputs=_the_file, process_outputs=_what_was_read
)
async def _read(reader: DocumentReader, name: str, content: bytes, file_type: str) -> ReadDocument:
    return await reader.read(name, content, file_type)


@sarvam_call(
    "sarvam_document_analysis",
    "llm",
    run_type="llm",
    metadata={"ls_provider": "sarvam"},
    process_inputs=_size_of_the_text,
    process_outputs=_counts,
)
async def _analysed_in_private(gateway: LLMGateway, messages: list[BaseMessage]) -> ReportAnalysis:
    # The model calls inside are not traced: the text of a medical report must not be
    # copied to the tracing service. This run stands for them.
    with tracing_context(enabled=False):
        return await _analysed(gateway, messages)


@sarvam_call(
    "medical_document", "document_ai", run_type="chain", process_inputs=_the_file, process_outputs=_pages_and_counts
)
async def read_and_analyse(
    name: str, content: bytes, file_type: str, names: tuple[str, ...] = ()
) -> tuple[dict, int]:
    """Reads the document and returns its analysis and the number of pages read.
    Raises DocumentError, with a message for the person, when it cannot be used."""
    reader, gateway = get_reader(), get_gateway()
    if reader is None or not gateway.provider_names:
        raise DocumentError(_SWITCHED_OFF, 503)

    read = await _read(reader, name, content, file_type)
    if len(read.text) < MIN_TEXT_CHARS:
        raise DocumentError(
            "No text could be read from this file. Upload a clear photo or scan of the report itself.", 422
        )
    text = redact(read.text, names)[: params.documents.max_text_chars]
    messages = prompts.render_version("medical_report", params.documents.prompt_version, document=text)
    try:
        analysis = await _analysed_in_private(gateway, messages)
    except AllProvidersFailed as exc:
        raise DocumentError(
            "The document was read, but it could not be analysed just now. Please try again in a few minutes.",
            503,
        ) from exc
    if not analysis.is_medical_document:
        raise DocumentError(
            "This does not look like a medical document. Upload a medical report, a scan report or a prescription.",
            422,
        )
    return clean(analysis, names), read.pages
