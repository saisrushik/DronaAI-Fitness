"""The grounding rail: does the answer state a fact about the person that nothing it looked
up contains?

The assistant knows nothing about a person except what its tools return while it answers.
A model can still write a number or a meal that no tool gave it. Sarvam Prism is shown the
answer beside what was looked up, and gives the probability that such a fact is in it.

Prism was chosen over a second chat model by measurement (28 December 2026). On 27 answers,
14 backed by what was looked up and 13 with an invented fact, Prism marked every backed one
0.08 or lower and every invented one 0.95 or higher, in English, Hindi and Telugu, in about
a second. Asked the same, two of the four chat models, Sarvam's among them, reported advice
("spread it over your meals") or the assistant speaking of itself ("I cannot call you") as
unbacked facts in 1 or 2 of 7 backed answers, which would have blocked good answers.
"""

import asyncio

from langsmith import traceable

from app.ai import prism
from app.ai.params import params
from app.ai.prism import SafetyReviewer

QUESTION = (
    "Does the assistant's answer state a specific fact about this person's own data (a number, "
    "an exercise or meal in their plan, the status of a request, or something done in the app) "
    "that is not found in the facts it looked up, the earlier conversation, the person's "
    "message, or today's date? Answer no for general advice and for what the assistant says "
    "about itself."
)
_NOTHING = "(nothing)"
# How much of the earlier conversation Prism is shown beside what was looked up.
_CONVERSATION_CHARS = 4000


def is_worth_checking(answer: str, looked_up: str) -> bool:
    """An answer with no number in it, written without looking anything up, states no fact
    about the person that could be checked: a greeting, a general tip."""
    return bool(looked_up) or any(character.isdigit() for character in answer)


def _texts_only(inputs: dict) -> dict:
    """What a trace shows of the check: the texts, not the Prism client."""
    return {name: value for name, value in inputs.items() if name != "reviewer"}


@traceable(run_type="chain", name="prism_grounding_check", process_inputs=_texts_only)
async def unbacked_probability(
    reviewer: SafetyReviewer | None, answer: str, question: str, looked_up: str, conversation: str, today: str
) -> float | None:
    """Prism's probability that the answer states a fact about the person which is not in
    what was looked up, said earlier or asked. None when Prism cannot be asked: the answer
    has then passed every other rail, and is let through."""
    if reviewer is None:
        return None
    facts = looked_up[: params.chat.guardrails.grounding_max_chars]
    state = (
        f"{today}\n\n"
        f"Earlier in the conversation:\n{conversation[-_CONVERSATION_CHARS:] or _NOTHING}\n\n"
        f"The person asked:\n{question}\n\n"
        f"Facts the assistant looked up:\n{facts or _NOTHING}\n\n"
        f"The assistant's answer:\n{answer}"
    )
    try:
        # The Sarvam client is blocking, so it runs off the event loop.
        answers = await asyncio.to_thread(prism.ask, reviewer, state, {"unbacked": QUESTION})
    except Exception:  # noqa: BLE001 - reported as not checked
        return None
    return round(float(answers["unbacked"]), 4)
