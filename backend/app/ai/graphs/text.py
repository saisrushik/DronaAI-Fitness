"""Small text helpers shared by the plan builders."""

import re
from collections.abc import Iterable

AI_NOTE = "Drafted with AI assistance and reviewed by your coach."

# The model is given a body fat estimate and waist-to-height ratio so it can choose well.
# It must not repeat them, or a judgement drawn from them, to the customer.
_BODY_COMMENT = re.compile(
    r"\b(?:obes\w*|overweight|underweight|bmi|waistline|waist[- ]to[- ]height"
    r"|waist (?:size|measurement|circumference)"
    r"|body[- ]fat (?:percent\w*|category|level|estimate)"
    r"|(?:athletic|lean|slim|heavy|heavier|large|larger) (?:build|frame|physique)"
    r"|your (?:current|high\w*|low\w*|elevated) (?:body fat|body composition)"
    r"|your (?:build|physique)(?![- ]up))\b",
    re.IGNORECASE,
)


def clip(text: str, limit: int) -> str:
    """Trims model text to a sensible length for storage and display."""
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def body_comment_errors(texts: Iterable[tuple[str, str]]) -> list[str]:
    """One problem for each (label, text) pair whose text comments on the person's body."""
    errors = []
    for label, text in texts:
        found = _BODY_COMMENT.search(text or "")
        if found:
            errors.append(
                f"{label} comments on the person's body ('{found.group(0)}'). Explain the plan "
                "without mentioning their body, weight category or measurements."
            )
    return errors

# What the prompt shows when the customer has uploaded no medical documents.
NO_MEDICAL_HISTORY = "None on file."
# The most handbook searches made for one plan.
MAX_QUERIES = 6
