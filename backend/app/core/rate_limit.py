"""Shared rate limiter. Applied to the endpoints an attacker would target."""

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)

# Tight limits on credential endpoints, looser on everything else.
LOGIN_LIMIT = "10/minute"
REGISTER_LIMIT = "5/hour"
# Browsers refresh every 15 minutes per tab; this only stops scripted hammering.
REFRESH_LIMIT = "30/minute"
EXPORT_LIMIT = "5/minute"
# Plan generation can call paid AI providers, so it is capped per client.
AI_PLAN_LIMIT = "20/minute"
# Each chat message calls an AI provider several times.
CHAT_LIMIT = "20/minute"
# Each upload is read by Sarvam Document AI and then analysed, which costs credits.
DOCUMENT_LIMIT = "6/minute"
# One call to Sarvam Translate, or a few for a long answer.
TRANSLATE_LIMIT = "30/minute"
# A recording turned into text, or one part of an answer read aloud: one call to Sarvam.
SPEECH_LIMIT = "40/minute"
# The result of a phone call to a coach, posted by Sarvam's servers when the call is over.
CALL_RESULT_LIMIT = "60/minute"
