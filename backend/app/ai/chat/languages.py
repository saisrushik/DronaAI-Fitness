"""The languages the assistant can be asked to answer in, chosen with a #hashtag.

These are the languages Sarvam's models support. The same list, with the same codes, is in
`frontend/src/components/chat/languages.ts`.
"""

import re

ENGLISH = "en-IN"

# Code -> name in English, as it is typed after the #.
LANGUAGES: dict[str, str] = {
    "as-IN": "Assamese",
    "bn-IN": "Bengali",
    "brx-IN": "Bodo",
    "doi-IN": "Dogri",
    "en-IN": "English",
    "gu-IN": "Gujarati",
    "hi-IN": "Hindi",
    "kn-IN": "Kannada",
    "ks-IN": "Kashmiri",
    "kok-IN": "Konkani",
    "mai-IN": "Maithili",
    "ml-IN": "Malayalam",
    "mni-IN": "Manipuri",
    "mr-IN": "Marathi",
    "ne-IN": "Nepali",
    "od-IN": "Odia",
    "pa-IN": "Punjabi",
    "sa-IN": "Sanskrit",
    "sat-IN": "Santali",
    "sd-IN": "Sindhi",
    "ta-IN": "Tamil",
    "te-IN": "Telugu",
    "ur-IN": "Urdu",
}
_CODE_BY_NAME = {name.lower(): code for code, name in LANGUAGES.items()}
_HASHTAG = re.compile(r"(?<![\w#])#([A-Za-z]+)")


def language_name(code: str | None) -> str:
    """The language answers are written in. No code, or one that is not known, is English."""
    return LANGUAGES.get(code or ENGLISH, LANGUAGES[ENGLISH])


def tagged_language(text: str) -> str | None:
    """The code of the last #language in a message, for example "#hindi". None if there is none."""
    codes = [_CODE_BY_NAME.get(word.lower()) for word in _HASHTAG.findall(text)]
    return next((code for code in reversed(codes) if code), None)
