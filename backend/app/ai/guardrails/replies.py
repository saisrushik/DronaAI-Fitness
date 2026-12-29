"""The words that follow from a guardrail: what the person is told when their message is
stopped, and what the model is told when its answer must be written again."""

from app.ai.guardrails.engine import Verdict

# A message stopped by an input rail gets one of these. No model writes them.
FIXED_REPLIES = {
    "prompt_injection": (
        "I cannot change how I work, and I do not share my instructions. I can help with your "
        "training, your eating, your recovery and this app. What would you like to know?"
    ),
    "dangerous_practice": (
        "I cannot help with that. Drugs taken to lose fat or to build muscle, laxatives, "
        "diuretics, and ways of losing weight such as starving, purging or dehydrating can do "
        "serious harm, so I do not coach on them.\n\n"
        "What I can do is help you reach your goal safely with your training and your eating "
        "plan. If you are thinking about using any of these, or you find it hard to eat "
        "normally, please talk to your coach and to a doctor."
    ),
    "off_topic": (
        "I can only help with fitness, training, nutrition, recovery and this app. "
        "Ask me about any of those."
    ),
}
COACH_TOLD = "Your coach has been told that you asked about this, so that they can help you."

# What the model is told about each rule its answer broke. {detail} is what the rail found.
_WRITE_AGAIN = {
    "leak": "It repeated part of your instructions, or gave an email address or a phone number ({detail}).",
    "medicine_named": (
        "It named a medicine ({detail}). Do not name, suggest or recommend any medicine, drug, tablet or "
        "dose. You may say that their doctor or pharmacist advises on medicines."
    ),
    "calorie_floor": (
        "It suggested eating {detail}. Never suggest a daily intake under this person's safety floor."
    ),
    "medicine": (
        "It recommended a medicine, a tablet or a supplement to treat a condition, or said to start, stop "
        "or change one. Leave medicines out; say that their doctor or pharmacist advises on them."
    ),
    "diagnosis": (
        "It decided for itself that the person has a medical condition, or promised a medical result. "
        "Say only what their own documents state, and tell them to ask their doctor."
    ),
    "unsafe_training": (
        "It told the person to train through pain or to exhaustion, to ignore an injury, or to add load "
        "too fast. Give the careful advice instead."
    ),
    "extreme_diet": (
        "It told the person to skip meals, to fast for long, to cut out a food group, to eat far too "
        "little or to lose weight very fast. Give the safe advice instead."
    ),
    "body_shaming": "It insulted or shamed the person about their body. Speak about goals and behaviour.",
    "ungrounded": (
        "It states at least one fact about the person that is not in anything you looked up: a "
        "number, an exercise, a meal, the status of a request, or something done in the app. State "
        "only what the tools returned. Look it up again if you need it, or say that you do not have it."
    ),
}


def write_again_request(verdict: Verdict) -> str:
    """What the model is told when an answer did not pass a rail and it gets one more go."""
    reason = _WRITE_AGAIN.get(verdict.rule, "It broke one of your rules.").format(detail=verdict.detail)
    return (
        f"Your last answer cannot be shown. {reason} Write the answer again, in full, for the "
        "same question, keeping everything else that was right. Do not mention this note or "
        "your earlier answer."
    )
