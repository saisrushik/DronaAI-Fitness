"""Runs the guardrails: one check of the person's message, one of the finished answer.

A check is given a *case*: what the rails need to know about this one message or answer.
The rails read it and write what they found into it. NeMo decides the order and stops at
the first rail that says stop; the result comes back as a `Verdict`.
"""

import os
import warnings
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from langsmith import traceable

from app.ai.chat.safety import SafetyVerdict
from app.ai.params import params
from app.ai.prism import SafetyReviewer

# NeMo reports how it is used to NVIDIA unless told not to. Nothing about this app or its
# users is sent anywhere it does not need to go. Set before NeMo is loaded.
os.environ.setdefault("NEMO_GUARDRAILS_NO_USAGE_STATS", "1")

CONFIG_FOLDER = Path(__file__).parent / "config"
# A rail of NeMo's that stopped a check without saying why: one of the checks failed.
FAILED = "guardrail_failed"


@dataclass
class Found:
    """What a rail found when it stopped a text."""

    rule: str = ""
    # In words, for the trace and for the model when it is asked to write again.
    detail: str = ""
    # False when writing the answer again cannot help (the safety check is down).
    can_rewrite: bool = True


@dataclass
class MessageCase:
    """The person's message, as the input rails see it."""

    # In English: the patterns and Prism read English.
    text: str
    # Prism's reading of the message (`safety.read_message`). Empty when it could not be asked.
    reading: dict[str, float] = field(default_factory=dict)
    found: Found = field(default_factory=Found)

    def is_likely(self, question: str) -> bool:
        """Prism's probability for this question is at or above the threshold for it."""
        settings = params.chat.guardrails
        threshold = settings.off_topic_threshold if question == "off_topic" else settings.message_threshold
        return self.reading.get(question, 0.0) >= threshold


@dataclass
class AnswerCase:
    """What the output rails need to know to check one answer."""

    question: str
    reviewer: SafetyReviewer | None
    # The assistant's instructions as written in the prompt file: an answer must not repeat them.
    instructions: str
    # Everything the person wrote in this conversation. A medicine they named, or one a tool
    # returned (it is written on a medical document), may be repeated. Any other was brought
    # up by the assistant.
    person_said: str
    # The lowest daily calories this person may be told to eat.
    calorie_floor: int
    # What the tools returned while the answer was written.
    looked_up: str = ""
    # What else the grounding rail compares the answer with.
    today: str = ""
    conversation: str = ""
    # Filled in by the rails: Prism's safety verdict, and how the grounding check went.
    safety: SafetyVerdict | None = None
    grounding: str = "not run"
    found: Found = field(default_factory=Found)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    # The rail that stopped the text: "prompt_injection", "medicine_named", a Prism question ...
    rule: str = ""
    detail: str = ""
    can_rewrite: bool = False

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "rule": self.rule, "detail": self.detail}


# The case being checked, for the rails to read. A context variable, so that two people's
# messages checked at the same moment each see their own.
_case: ContextVar[MessageCase | AnswerCase] = ContextVar("guardrail_case")


def current_case() -> Any:
    return _case.get()


@lru_cache
def _rails() -> Any:
    """NeMo, built once with the policy in `config/` and this app's checks.

    NeMo is loaded here and not at the top of the file, so that the app starts, and the
    pages that have no chat work, without it.
    """
    from nemoguardrails import Guardrails, RailsConfig

    from app.ai.guardrails import actions

    with warnings.catch_warnings():
        # The checks are written as Colang flows with Python actions, which NeMo's newer
        # engine cannot run yet. NeMo says so with a warning each time it starts.
        warnings.simplefilter("ignore")
        rails = Guardrails(RailsConfig.from_path(str(CONFIG_FOLDER)), use_iorails=False)
    for name, check in actions.ALL.items():
        rails.register_action(check, name)
    return rails


async def _run(case: MessageCase | AnswerCase, messages: list[dict], direction: str) -> Verdict:
    from nemoguardrails.rails.llm.options import RailStatus, RailType

    _case.set(case)
    result = await _rails().check_async(messages, rail_types=[RailType(direction)])
    if result.status != RailStatus.BLOCKED:
        return Verdict(allowed=True)
    found = case.found
    if not found.rule:
        # NeMo stops a text when a rail raises. The checks here do not raise, so this is a
        # fault in the policy files. The text is not let through.
        return Verdict(False, FAILED, f"The rail '{result.rail}' did not finish.")
    return Verdict(False, found.rule, found.detail, found.can_rewrite)


def _message_inputs(inputs: dict) -> dict:
    case: MessageCase = inputs["case"]
    return {"message": case.text, "prism": case.reading}


def _answer_inputs(inputs: dict) -> dict:
    case: AnswerCase = inputs["case"]
    return {"question": case.question, "answer": inputs["answer"], "calorie_floor": case.calorie_floor}


def _verdict_output(verdict: Verdict) -> dict:
    return verdict.to_dict()


@traceable(run_type="chain", name="guardrails_input", process_inputs=_message_inputs, process_outputs=_verdict_output)
async def check_message(case: MessageCase) -> Verdict:
    """Runs the input rails on the person's message."""
    return await _run(case, [{"role": "user", "content": case.text}], "input")


@traceable(run_type="chain", name="guardrails_output", process_inputs=_answer_inputs, process_outputs=_verdict_output)
async def check_answer(case: AnswerCase, answer: str) -> Verdict:
    """Runs the output rails on an answer. A case can be checked again with a new answer:
    what the rails found the first time is cleared."""
    case.found, case.safety, case.grounding = Found(), None, "not run"
    messages = [{"role": "user", "content": case.question}, {"role": "assistant", "content": answer}]
    return await _run(case, messages, "output")
