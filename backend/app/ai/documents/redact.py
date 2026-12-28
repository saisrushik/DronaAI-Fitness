"""Takes identifying details out of the text of a document before a language model reads it.

A medical report names the patient, the doctor and the lab, and carries phone numbers and
record numbers. None of that is needed to understand the results. This is a best effort
done with patterns: it lowers what leaves the app, it does not promise that nothing does.

The patterns are kept narrow on purpose, and none of them runs past the end of a line. A
wide one ("any long run of digits") would also take out test results, and a wrong result
is worse than a doctor's name left in.
"""

import re

_GAP = r"[ \t]"  # space inside a line; never a line end
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A labelled phone number: 7 to 15 digits, with single spaces or dashes between them.
_PHONE = re.compile(
    rf"\b(?:phone|ph|tel|telephone|mobile|mob|contact|helpline)\b\.?{_GAP}*(?:no\.?|number)?{_GAP}*[:\-]?{_GAP}*"
    r"\+?\d(?:[ -]?\d){6,14}",
    re.IGNORECASE,
)
# 020-5550-0142, 0120-555-0163. A date such as 20-12-2026 does not match: its middle is short.
_DASHED_NUMBER = re.compile(r"(?<![\w.-])\+?\d{2,5}-\d{3,5}-\d{3,5}(?![\w-])")
# Aadhaar is written as three groups of four.
_GROUPED_NUMBER = re.compile(r"(?<![\w.])\d{4} \d{4} \d{4}(?![\w.])")
_LONG_NUMBER = re.compile(r"(?<![\w.])\+?\d{9,}(?![\w.])")
_BIRTH = re.compile(
    rf"\b(?:d\.?o\.?b\.?|date of birth){_GAP}*[:\-]?{_GAP}*"
    r"\d{1,2}[ \t./-]+(?:\d{1,2}|[A-Za-z]{3,9})[ \t./-]+\d{2,4}",
    re.IGNORECASE,
)
# A name is up to three words. It stops before the label of the next field on the line.
_NEXT_LABEL = r"(?:age|sex|gender|dob|date|id|uhid|ref|referred|lab|sample|collected|reported|phone|mobile)\b"
_NAME = (
    rf"(?:(?:mr|mrs|ms|miss|master|shri|smt)\.?{_GAP}+)?[A-Za-z][A-Za-z.']*"
    rf"(?:[ ](?!{_NEXT_LABEL})[A-Za-z][A-Za-z.']*){{0,2}}"
)
# "Patient name: Rahul Verma", "Patient: Rahul Verma" anywhere; a bare "Name: ..." only at
# the start of a line, so "Test name: Lipid profile" is left alone.
_PATIENT = re.compile(
    rf"(\b(?:patient(?:'s)?{_GAP}*name|name of (?:the )?patient|patient){_GAP}*[:\-]{_GAP}*"
    rf"|^{_GAP}*name{_GAP}*[:\-]{_GAP}*){_NAME}",
    re.IGNORECASE | re.MULTILINE,
)
_DOCTOR = re.compile(r"\bDr\.?[ ]+[A-Z][A-Za-z.']*(?:[ ]+[A-Z][A-Za-z.']*){0,2}")
_RECORD = re.compile(
    rf"(\b(?:patient|lab|mr|uhid|registration|sample|bill|report)\.?{_GAP}*(?:id|no|number)\.?{_GAP}*[:\-]?{_GAP}*)"
    r"[A-Za-z0-9][A-Za-z0-9/-]{3,}",
    re.IGNORECASE,
)
_REMOVED_NAME = "[name removed]"


def redact(text: str, names: tuple[str, ...] = ()) -> str:
    """The text without emails, phone and record numbers, a date of birth, the patient's and
    doctors' names, and without `names` (the signed-in person's own)."""
    text = _EMAIL.sub("[email removed]", text)
    text = _BIRTH.sub("[date of birth removed]", text)
    text = _PHONE.sub("[phone removed]", text)
    text = _RECORD.sub(r"\1[number removed]", text)
    text = _PATIENT.sub(rf"\1{_REMOVED_NAME}", text)
    text = _DOCTOR.sub("[doctor]", text)
    for name in (name.strip() for name in names):
        if len(name) < 3:
            continue
        if " " in name:
            text = re.sub(rf"\b{re.escape(name)}\b", _REMOVED_NAME, text, flags=re.IGNORECASE)
            continue
        # A first or last name on its own is taken out only as a name is written (Will, WILL),
        # so the ordinary word it may also be ("will review in 6 weeks") stays.
        for written in {name, name.title(), name.upper()} - {name.lower()}:
            text = re.sub(rf"\b{re.escape(written)}\b", _REMOVED_NAME, text)
    for pattern in (_DASHED_NUMBER, _GROUPED_NUMBER, _LONG_NUMBER):
        text = pattern.sub("[number removed]", text)
    return text
