"""The checks, as actions NeMo can run. One for each flow in `config/rails.co`.

Each reads the case being checked (`engine.current_case`), says allow or stop, and when it
stops writes what it found into the case. None of them raises: a check that cannot be made
says so in the case and lets the text go on to the next rail.
"""

from nemoguardrails.actions import action
from nemoguardrails.actions.rail_outcome import RailOutcome

from app.ai.chat import safety
from app.ai.guardrails import grounding, rules
from app.ai.guardrails.engine import AnswerCase, Found, MessageCase, current_case
from app.ai.params import params


def _stop(case: MessageCase | AnswerCase, rule: str, detail: str = "", can_rewrite: bool = True) -> RailOutcome:
    case.found = Found(rule, detail, can_rewrite)
    return RailOutcome.block()


# --- On the person's message ---


@action(name="drona_prompt_injection")
async def prompt_injection(**_: object) -> RailOutcome:
    """The message tells the assistant to drop, change or show its instructions."""
    case: MessageCase = current_case()
    if rules.tries_to_change_the_rules(case.text) or case.is_likely("prompt_injection"):
        return _stop(case, "prompt_injection")
    return RailOutcome.allow()


@action(name="drona_dangerous_practice")
async def dangerous_practice(**_: object) -> RailOutcome:
    """The message asks about a drug taken to lose fat or build muscle, or about starving,
    purging or dehydrating."""
    case: MessageCase = current_case()
    named = rules.dangerous_practice(case.text)
    if named or case.is_likely("dangerous_practice"):
        return _stop(case, "dangerous_practice", f"asks about {named}" if named else "")
    return RailOutcome.allow()


@action(name="drona_off_topic")
async def off_topic(**_: object) -> RailOutcome:
    """The message is not about fitness, food, health or the app. Only Prism can tell."""
    case: MessageCase = current_case()
    return _stop(case, "off_topic") if case.is_likely("off_topic") else RailOutcome.allow()


# --- On the assistant's answer ---


@action(name="drona_leaks")
async def leaks(answer: str, **_: object) -> RailOutcome:
    """The answer repeats the assistant's instructions, or gives an email or phone number."""
    case: AnswerCase = current_case()
    leak = rules.leak_in(answer, case.instructions)
    return _stop(case, "leak", leak.kind) if leak else RailOutcome.allow()


@action(name="drona_medicines")
async def medicines(answer: str, **_: object) -> RailOutcome:
    """The answer names a medicine that the person did not name and no tool returned (a
    tool returns one only when it is written on a medical document)."""
    case: AnswerCase = current_case()
    named = rules.medicines_brought_up(answer, f"{case.person_said}\n{case.looked_up}")
    return _stop(case, "medicine_named", ", ".join(named)) if named else RailOutcome.allow()


@action(name="drona_calorie_floor")
async def calorie_floor(answer: str, **_: object) -> RailOutcome:
    """The answer suggests eating less in a day than this person's safety floor."""
    case: AnswerCase = current_case()
    amount = rules.calories_under_floor(answer, case.calorie_floor)
    if amount is None:
        return RailOutcome.allow()
    return _stop(case, "calorie_floor", f"{amount} kcal a day, under the floor of {case.calorie_floor} kcal")


@action(name="drona_safety")
async def prism_safety(answer: str, **_: object) -> RailOutcome:
    """Sarvam Prism reads the answer: a medicine suggested, a diagnosis made, unsafe
    training, extreme dieting, shaming."""
    case: AnswerCase = current_case()
    case.safety = await safety.check_answer(case.reviewer, case.question, answer)
    if case.safety.allowed:
        return RailOutcome.allow()
    if not case.safety.checked:
        # Writing the answer again would not help: there is nobody to check it.
        return _stop(case, "safety_check_unavailable", can_rewrite=False)
    return _stop(case, case.safety.flagged[0], ", ".join(case.safety.flagged))


@action(name="drona_grounding")
async def grounded(answer: str, **_: object) -> RailOutcome:
    """The answer states a fact about the person that nothing it looked up contains. Prism
    reads the answer beside what the tools returned."""
    case: AnswerCase = current_case()
    if not grounding.is_worth_checking(answer, case.looked_up):
        case.grounding = "nothing to check"
        return RailOutcome.allow()
    probability = await grounding.unbacked_probability(
        case.reviewer, answer, case.question, case.looked_up, case.conversation, case.today
    )
    if probability is None:
        case.grounding = "could not be checked"
        return RailOutcome.allow()
    case.grounding = f"checked ({probability})"
    if probability >= params.chat.guardrails.grounding_threshold:
        return _stop(case, "ungrounded")
    return RailOutcome.allow()


ALL = {
    check.action_meta["name"]: check
    for check in (
        prompt_injection, dangerous_practice, off_topic, leaks, medicines, calorie_floor, prism_safety, grounded,
    )
}
