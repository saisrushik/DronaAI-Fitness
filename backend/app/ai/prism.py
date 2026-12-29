"""Sarvam Prism: a decision model that answers yes/no questions with a probability.

Used as a safety check: on chat answers before they are sent, and as a second opinion on
plans in the evaluation pipeline.
"""

from typing import Protocol

from langsmith import traceable

from app.ai.config import AISettings


class SafetyReviewer(Protocol):
    def review(self, state: str, questions: dict[str, str]) -> dict[str, float]:
        """The probability (0 to 1) that the answer to each question is yes."""


class PrismReviewer:
    """Sarvam Prism through the Decisions API. One request answers every question."""

    def __init__(self, api_key: str, model: str) -> None:
        from sarvamai import SarvamAI

        self._client = SarvamAI(api_subscription_key=api_key)
        self._model = model

    def review(self, state: str, questions: dict[str, str]) -> dict[str, float]:
        response = self._client.decisions.create(
            model=self._model,
            state=state,
            questions={
                name: {"type": "noul", "instructions": text} for name, text in questions.items()
            },
        )
        return {name: float(response.answers[name].noul) for name in questions}


def _traced_inputs(inputs: dict) -> dict:
    """What a trace shows of a Prism call: the text and the questions, not the client."""
    return {"state": inputs.get("state"), "questions": inputs.get("questions")}


@traceable(run_type="llm", name="sarvam_prism", tags=["sarvam", "prism"], process_inputs=_traced_inputs)
def ask(reviewer: SafetyReviewer, state: str, questions: dict[str, str]) -> dict[str, float]:
    """Asks Prism the questions about `state`. Every call made through here is traced in
    LangSmith as a model call, under whatever run is in progress."""
    return reviewer.review(state, questions)


def build_reviewer(settings: AISettings, model: str) -> PrismReviewer | None:
    """None when there is no Sarvam key."""
    key = settings.key_for("sarvam")
    return PrismReviewer(key, model) if key else None