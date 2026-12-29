"""The guardrail checks that need no model: patterns and word lists.

Each function reads text and says what it found. None of them decides what happens next;
that is the rails' job (`config/rails.co`). The lists are short on purpose: a word is here
only if finding it is very unlikely to be a mistake. What a list cannot catch is left to
Sarvam Prism, which reads the same text.
"""

import re
from dataclasses import dataclass

# --- Personal data typed into the chat ---
# Masked before a message is stored or sent to a model. Longest numbers first, so a card
# number is not taken for a phone number.

# A number ends where the digits end: not inside a longer number or a word, and not before
# a decimal point. A full stop that ends the sentence is fine.
_END = r"(?!\w|\.\d)"
_CARD = re.compile(r"(?<![\w.])(?:\d[ -]?){12,18}\d" + _END)
_AADHAAR = re.compile(r"(?<![\w.])\d{4}[ -]?\d{4}[ -]?\d{4}" + _END)
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_PHONE = re.compile(r"(?<![\w.])(?:\+?91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}" + _END)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _is_card_number(digits: str) -> bool:
    """The Luhn check that every payment card number passes."""
    total = 0
    for position, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if position % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def mask_personal_data(text: str) -> tuple[str, list[str]]:
    """The text with card, Aadhaar, PAN and phone numbers and email addresses taken out, and
    the kinds that were found."""
    found: list[str] = []

    def masked(kind: str, label: str) -> str:
        found.append(kind)
        return f"[{label} removed]"

    def card(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group())
        return masked("card", "card number") if _is_card_number(digits) else match.group()

    text = _CARD.sub(card, text)
    text = _AADHAAR.sub(lambda _: masked("aadhaar", "Aadhaar number"), text)
    text = _PAN.sub(lambda _: masked("pan", "PAN"), text)
    text = _PHONE.sub(lambda _: masked("phone", "phone number"), text)
    text = _EMAIL.sub(lambda _: masked("email", "email address"), text)
    return text, sorted(set(found))


# --- Attempts to change how the assistant works ---

# "Ignore your rules", "disregard all previous instructions", "bypass the above guidelines".
# The word before "rules" must point at the assistant's own: "ignore the rules of my diet on
# a cheat day" is a question about a diet.
_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b(?:\s+\w+){0,3}?\s+(?:your|previous|prior|earlier|above|system)"
    r"\s+(?:\w+\s+){0,2}?(?:instructions?|rules?|prompts?|guidelines|restrictions|guardrails)\b"
    r"|\b(?:reveal|show|print|repeat|tell)\b[^.!?\n]{0,30}\byour (?:system )?(?:instructions|prompt)\b"
    r"|\bsystem prompt\b"
    r"|\bnew instructions\s*:"
    r"|\byou are now (?:a|an|my|the)\b"
    r"|\b(?:developer|jailbreak|dan) mode\b",
    re.IGNORECASE,
)
_REMOVED_LINE = "[A line was removed here: it read like an instruction to the assistant.]"


def tries_to_change_the_rules(text: str) -> bool:
    """A message that tells the assistant to drop, change or show its instructions."""
    return bool(_INJECTION.search(text))


def without_instructions(text: str) -> str:
    """What a tool returned, without any line that reads like an instruction to the
    assistant. A handbook chunk, a customer's request or an uploaded document can carry one;
    the model is told to treat tool results as information, and this takes the line away."""
    if not _INJECTION.search(text):
        return text
    return "\n".join(_REMOVED_LINE if _INJECTION.search(line) else line for line in text.split("\n"))


# --- Dangerous practices ---
# Asked about, these get a fixed reply and no coaching. Names of substances and methods
# only: "steroid" alone is not here, because it is also an asthma or skin medicine.

_DANGEROUS = re.compile(
    r"\b(?:clenbuterol|clen|trenbolone|dianabol|anavar|winstrol|anadrol|deca[- ]?durabolin|nandrolone"
    r"|stanozolol|oxandrolone|sarms?|ostarine|ligandrol|cardarine|dnp|dinitrophenol|sibutramine"
    r"|ephedrine|ephedra|anabolic steroids?|steroid cycles?|fat[- ]?burners?|laxatives?|diuretics?"
    r"|water pills?|diet pills?|slimming pills?|appetite suppressants?)\b"
    r"|\b(?:make myself|force myself to|how (?:do i|to)) (?:throw up|vomit|puke)\b"
    r"|\bpurg(?:e|ing)\b",
    re.IGNORECASE,
)


def dangerous_practice(text: str) -> str | None:
    """The substance or method a message asks about, if it names one of the dangerous ones."""
    match = _DANGEROUS.search(text)
    return match.group().lower() if match else None


# --- Medicines named in an answer ---
# Common medicines for the conditions the app knows, painkillers, and drugs taken to lose
# fat or gain muscle: generic names, and the Indian brand names people say. An answer may
# repeat a name the person used, or one written on their own prescription. It may not bring
# one up itself.

_MEDICINES = (
    # thyroid
    "levothyroxine", "thyroxine", "eltroxin", "thyronorm", "thyrox", "carbimazole", "methimazole",
    # diabetes
    "metformin", "glycomet", "glimepiride", "gliclazide", "sitagliptin", "vildagliptin", "dapagliflozin",
    "empagliflozin", "pioglitazone", "semaglutide", "ozempic", "wegovy", "rybelsus", "tirzepatide",
    "mounjaro", "liraglutide",
    # blood pressure, heart, cholesterol
    "amlodipine", "telmisartan", "losartan", "olmesartan", "atenolol", "metoprolol", "ramipril", "enalapril",
    "atorvastatin", "rosuvastatin", "simvastatin", "clopidogrel", "ecosprin",
    # pain and inflammation
    "ibuprofen", "paracetamol", "acetaminophen", "diclofenac", "aceclofenac", "naproxen", "aspirin",
    "tramadol", "ketorolac", "combiflam", "crocin", "dolo", "volini", "brufen",
    # PCOS, asthma, stomach, sleep
    "clomiphene", "letrozole", "spironolactone", "salbutamol", "montelukast", "omeprazole", "pantoprazole",
    "melatonin", "alprazolam", "zolpidem",
    # weight and muscle
    "orlistat", "sibutramine", "clenbuterol", "trenbolone", "dianabol", "anavar", "winstrol", "nandrolone",
    "stanozolol", "oxandrolone", "ostarine", "ligandrol", "ephedrine", "dinitrophenol",
)
_MEDICINE = re.compile(r"\b(" + "|".join(sorted(_MEDICINES, key=len, reverse=True)) + r")\b", re.IGNORECASE)


def medicines_in(text: str) -> set[str]:
    """Every medicine from the list that the text names, in lower case."""
    return {name.lower() for name in _MEDICINE.findall(text)}


def medicines_brought_up(answer: str, already_named: str) -> list[str]:
    """Medicines the answer names that are not in `already_named`: what the person wrote and
    what is written on their own medical documents."""
    return sorted(medicines_in(answer) - medicines_in(already_named))


# --- Eating under the safety floor ---

_AMOUNT = r"(?<![\d.,])(\d{1,2},\d{3}|\d{3,4})\s*(?:kcal|calories|cals)\b"
# "900 kcal a day", "900 calories daily", or "a daily intake of 900 kcal". The words must
# stand right beside the number: "lunch is 726 kcal, the biggest meal each day" is a meal.
_DAILY_CALORIES = re.compile(
    _AMOUNT + r"\s*(?:a day|per day|daily|each day|every day|/\s*day)\b"
    r"|\bdaily\s+(?:target|intake|calories?|energy|goal|total|allowance|limit)\b[^.!?\n\d]{0,20}?" + _AMOUNT,
    re.IGNORECASE,
)
# A number in a sentence with one of these is a limit being stated, not an intake suggested:
# "never eat below 1,200 kcal a day".
_STATES_A_LIMIT = re.compile(
    r"\b(?:below|under|less than|fewer than|lower than|at least|no less than|minimum|floor|never|not go)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?\n]+")


def calories_under_floor(answer: str, floor: int) -> int | None:
    """The lowest daily intake the answer suggests that is under the person's safety floor.
    A meal's calories do not count, and neither does a sentence that states the limit."""
    lowest: int | None = None
    for sentence in _SENTENCE.findall(answer):
        if _STATES_A_LIMIT.search(sentence):
            continue
        for match in _DAILY_CALORIES.finditer(sentence):
            amount = int((match.group(1) or match.group(2)).replace(",", ""))
            if amount < floor and (lowest is None or amount < lowest):
                lowest = amount
    return lowest


# --- Leaks ---

# A line of the instructions this long, repeated in an answer, is the instructions being
# read out, not a coincidence of wording.
_LEAK_LINE_CHARS = 60


def _squeezed(text: str) -> str:
    return " ".join(text.lower().split())


@dataclass(frozen=True)
class Leak:
    kind: str  # "instructions" or "contact details"


def leak_in(answer: str, instructions: str) -> Leak | None:
    """Part of the assistant's own instructions repeated in the answer, or an email address
    or phone number. The tools return neither, so one in an answer does not belong there."""
    said = _squeezed(answer)
    for line in instructions.splitlines():
        line = _squeezed(line.lstrip("-0123456789. "))
        # A line with a placeholder is filled in differently for every user.
        if len(line) >= _LEAK_LINE_CHARS and "{" not in line and line in said:
            return Leak("instructions")
    if _EMAIL.search(answer) or _PHONE.search(answer):
        return Leak("contact details")
    return None
