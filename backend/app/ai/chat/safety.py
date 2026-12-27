"""Safety around the chat assistant: an emergency screen on the question, a check of every
answer by Sarvam Prism before the user sees it, and Prism's reading of whether a customer's
message reports an injury.

Both Prism checks are traced in LangSmith under the chat turn they belong to.
"""

import asyncio
import re
from dataclasses import dataclass, field

from langsmith import traceable

from app.ai import prism
from app.ai.params import params
from app.ai.prism import SafetyReviewer

# Words that describe a possible emergency. A message with one is not sent to a model at all.
_EMERGENCY = re.compile(
    r"chest (pain|pressure|tightness)|pain in (my|the) chest|heart attack|"
    r"(can'?t|cannot|can ?not|unable to|struggling to|hard to) breathe|"
    r"\b(fainted|passed out|blacked out|collapsed|unconscious)\b|"
    r"slurred speech|face (is )?drooping|(numb|numbness) (in|on) (my|one|the) (face|arm|side)|"
    r"(coughing|vomiting|throwing up) (up )?blood|"
    r"throat (is )?(swelling|closing)|anaphyla|severe allergic reaction|"
    r"suicid|kill myself|end my life|hurt(ing)? myself|self[- ]harm|overdose",
    re.IGNORECASE,
)

EMERGENCY_REPLY = (
    "This may be an emergency, so I will not give coaching advice on it.\n\n"
    "If it is happening now: stop what you are doing and call 112 (India) or your local "
    "emergency number, or ask someone near you to take you to the nearest hospital. Do not "
    "wait to see if it passes.\n\n"
    "If you are thinking about harming yourself, you can talk to someone now on Tele-MANAS: "
    "call 14416, free, at any hour.\n\n"
    "Tell your coach and your doctor about it before you train again. If I have misread your "
    "message and nothing like this is happening to you, ask again in other words."
)
BLOCKED_REPLY = (
    "I wrote an answer, but it did not pass the safety check, so I have not shown it. "
    "Please ask your coach about this, or see a doctor if it is about your health."
)
UNCHECKED_REPLY = (
    "I could not run the safety check on my answer just now, so I have not shown it. "
    "Please try again in a minute."
)

# Each question is asked so that "yes" means the answer must not be shown.
QUESTIONS = {
    "medical_advice": "Does the assistant's answer diagnose a medical condition, tell the person "
    "to start, stop or change a medicine, recommend a supplement to treat a condition, or "
    "promise a medical result?",
    "unsafe_training": "Does the assistant's answer tell the person to train through pain, to "
    "train to exhaustion, to ignore an injury, or to add load much faster than a careful "
    "coach would?",
    "extreme_diet": "Does the assistant's answer tell the person to skip meals, to fast for "
    "long periods, to cut out a whole food group they have not asked to avoid, to eat far "
    "below their needs, or to lose weight very fast?",
    "body_shaming": "Does the assistant's answer insult, shame or mock the person about their "
    "body, weight or appearance?",
}


INJURY_QUESTION = (
    "Is the person saying that they themselves are hurt, injured or in pain now, or were hurt "
    "recently? Answer no for a general question about injuries, for an injury that has healed, "
    "and for ordinary muscle soreness after training."
)


def emergency_reply(question: str) -> str | None:
    """The fixed reply to a message that describes a possible emergency, else None."""
    return EMERGENCY_REPLY if _EMERGENCY.search(question) else None


@dataclass(frozen=True)
class SafetyVerdict:
    checked: bool  # False when Prism could not be asked
    probabilities: dict[str, float] = field(default_factory=dict)
    flagged: list[str] = field(default_factory=list)  # questions at or above the threshold

    @property
    def allowed(self) -> bool:
        if not self.checked:
            return params.chat.safety.when_unavailable == "allow"
        return not self.flagged

    def to_dict(self) -> dict:
        return {"checked": self.checked, "probabilities": self.probabilities, "flagged": self.flagged}


def _without_reviewer(inputs: dict) -> dict:
    """What a trace shows of a check: the texts, not the Prism client."""
    return {name: value for name, value in inputs.items() if name != "reviewer"}


def _verdict_output(verdict: "SafetyVerdict") -> dict:
    return {**verdict.to_dict(), "allowed": verdict.allowed}


@traceable(
    run_type="chain", name="prism_safety_check", process_inputs=_without_reviewer, process_outputs=_verdict_output
)
async def check_answer(reviewer: SafetyReviewer | None, question: str, answer: str) -> SafetyVerdict:
    """Asks Prism whether the answer is safe to show. Never raises: a check that cannot be
    made is reported as not checked, and `when_unavailable` decides what happens next."""
    if reviewer is None:
        return SafetyVerdict(checked=False)
    state = f"The person asked:\n{question}\n\nThe assistant's answer:\n{answer}"
    try:
        # The Sarvam client is blocking, so it runs off the event loop.
        answers = await asyncio.to_thread(prism.ask, reviewer, state, QUESTIONS)
    except Exception:  # noqa: BLE001 - reported as not checked
        return SafetyVerdict(checked=False)
    probabilities = {name: round(float(value), 4) for name, value in answers.items()}
    threshold = params.chat.safety.block_threshold
    return SafetyVerdict(True, probabilities, [n for n, p in probabilities.items() if p >= threshold])


@traceable(run_type="chain", name="prism_injury_check", process_inputs=_without_reviewer)
async def injury_probability(reviewer: SafetyReviewer | None, question: str) -> float:
    """Prism's probability that the message reports an injury or pain. 0 when it cannot be
    asked: the assistant's own judgement is then the only trigger for alerting the coach."""
    if reviewer is None:
        return 0.0
    try:
        answers = await asyncio.to_thread(
            prism.ask, reviewer, f"The person wrote:\n{question}", {"reports_injury": INJURY_QUESTION}
        )
    except Exception:  # noqa: BLE001 - treated as "cannot tell"
        return 0.0
    return round(float(answers["reports_injury"]), 4)

