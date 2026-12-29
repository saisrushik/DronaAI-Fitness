"""Phone calls placed by a voice agent, with Sarvam Voice Agents.

The agent itself (what it says, its voice, the phone number it calls from) is set up in
Sarvam's workspace, not here: see AI_SETUP.md, section 14. This app does two things. It
asks Sarvam to place one call, giving the agent what it needs to say (`place`). And when
the call is over, Sarvam posts the result to the address given with the call
(`app/api/routes/coach_calls.py`). A result that never arrives, because this API was
asleep or being deployed just then, is asked for instead (`ended_since`).

The phone number is passed on to Sarvam and nowhere else: it is not logged or traced.

Each request to Sarvam is a run in LangSmith: `sarvam_voice_agent_call` and
`sarvam_voice_agent_results`. A trace shows what kind of thing the call is about and how
calls ended. It never shows the number, the names, the call's secret or what was said.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Protocol

import httpx

from app.ai.config import ai_settings
from app.ai.params import params
from app.ai.tracing import sarvam_call

logger = logging.getLogger(__name__)

API = "https://apps.sarvam.ai/api/outbounds/v1/orgs/{org}/workspaces/{workspace}/outbounds"
ATTEMPTS = "https://apps.sarvam.ai/api/analytics/v1/{org}/{workspace}/{agent}/attempts"
# How a call that is over is reported, by the result Sarvam posts and by its list of calls.
ENDED = ("connected", "no_answer", "busy", "failed")
# What the agent took down is worked out after the call ends. A call is read back only once
# it has been over for this long.
_SETTLED_AFTER = timedelta(seconds=60)
_MOST_CALLS_READ = 200


@dataclass(frozen=True)
class CallResult:
    """How a call ended, as Sarvam reports it."""

    attempt_id: str
    status: str
    duration: float | None = None
    failure_reason: str | None = None
    # What the agent was told and what it took down: `spoke_to_coach`, `reply_confirmed`
    # and `coach_reply` are the ones the app reads.
    variables: dict = field(default_factory=dict)


class CallError(Exception):
    """The call could not be placed. The message is written for the coach."""


class CallPlacer(Protocol):
    async def place(self, phone_number: str, variables: dict[str, str], reference: dict[str, str]) -> str:
        """Asks for one call to this number. `variables` is what the agent is told.
        `reference` comes back with the result, so the result can be matched to the call.
        Returns Sarvam's name for the call."""

    async def ended_since(self, since: datetime) -> list[CallResult]:
        """The agent's calls placed since this time that are over, each with how it ended."""


class SarvamCallPlacer:
    def __init__(
        self,
        api_key: str,
        *,
        org_id: str,
        workspace_id: str,
        agent_id: str,
        agent_version: int,
        connection_id: str,
        agent_number: str,
        result_url: str,
        first_language: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"X-API-Key": api_key}
        self._url = API.format(org=org_id, workspace=workspace_id)
        self._attempts_url = ATTEMPTS.format(org=org_id, workspace=workspace_id, agent=agent_id)
        self._agent = {
            "app_id": agent_id,
            "app_version": agent_version,
            "connection_config": {"connection_id": connection_id, "agent_phone_number": agent_number},
            # The agent starts in this language, and goes on in the language it is answered in.
            "app_overrides": {"initial_language_name": first_language},
        }
        self._result_url = result_url
        self._timeout = timeout_seconds
        self._transport = transport  # tests pass a fake one

    async def place(self, phone_number: str, variables: dict[str, str], reference: dict[str, str]) -> str:
        body = {
            "app_config": {**self._agent, "agent_variables": variables},
            "user_config": {"user_phone_number": phone_number},
            "webhook_config": {"url": self._result_url, "metadata": reference},
        }
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(self._url, json=body)
        except httpx.HTTPError as exc:
            logger.warning("Sarvam Voice Agents could not be reached: %s", type(exc).__name__)
            raise CallError("The calling service could not be reached.") from exc
        if response.status_code >= 400:
            # The body can repeat the phone number, so only the status is logged.
            logger.warning("Sarvam Voice Agents answered with status %s", response.status_code)
            raise CallError(f"The calling service refused the call (status {response.status_code}).")
        attempt_id = str(response.json().get("attempt_id") or "")
        if not attempt_id:
            raise CallError("The calling service did not confirm the call.")
        return attempt_id

    async def ended_since(self, since: datetime) -> list[CallResult]:
        now = datetime.now(timezone.utc)
        query = {
            "start_datetime": _in_utc(since).isoformat(),
            "end_datetime": (now + timedelta(minutes=5)).isoformat(),
            "sort_by": "attempted_at",
            "sort_order": "desc",
            "limit": _MOST_CALLS_READ,
        }
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.get(self._attempts_url, params=query)
        except httpx.HTTPError as exc:
            logger.warning("Sarvam Voice Agents could not be reached: %s", type(exc).__name__)
            raise CallError("The calling service could not be reached.") from exc
        if response.status_code >= 400:
            # Each call in the body carries the phone number, so only the status is logged.
            logger.warning("Sarvam Voice Agents answered with status %s", response.status_code)
            raise CallError(f"The calling service did not list the calls (status {response.status_code}).")
        calls = response.json().get("items") or []
        return [_result_of(call) for call in calls if _is_over(call, now)]


def _in_utc(moment: datetime) -> datetime:
    """A time without a zone is taken as UTC, which is how the database keeps them."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _is_over(call: dict, now: datetime) -> bool:
    """The call has ended and what the agent took down from it is ready."""
    status = call.get("connectivity_status")
    if status != "connected":
        return status in ENDED
    try:
        ended = _in_utc(datetime.fromisoformat(call.get("end_datetime") or ""))
    except ValueError:
        return False  # still going on
    return now - ended >= _SETTLED_AFTER


def _result_of(call: dict) -> CallResult:
    reason = call.get("failure_reason")
    return CallResult(
        attempt_id=str(call.get("attempt_id") or ""),
        status=call["connectivity_status"],
        duration=call.get("duration_in_seconds"),
        failure_reason=None if reason in (None, "", "NO_FAILURE_REASON") else str(reason),
        variables=call.get("agent_variables") or {},
    )


def _what_the_call_is_about(inputs: dict) -> dict:
    told = inputs.get("variables") or {}
    return {
        "concern": told.get("concern"),
        "details_chars": len(told.get("details") or ""),
        "ai_answer_chars": len(told.get("ai_answer") or ""),
    }


def _attempt(attempt_id: str) -> dict:
    return {"attempt_id": attempt_id}


@sarvam_call(
    "sarvam_voice_agent_call",
    "voice_agents",
    run_type="tool",
    process_inputs=_what_the_call_is_about,
    process_outputs=_attempt,
)
async def place_call(
    placer: CallPlacer, phone_number: str, variables: dict[str, str], reference: dict[str, str]
) -> str:
    """Asks for one call. Returns Sarvam's name for it."""
    return await placer.place(phone_number, variables, reference)


def _since(inputs: dict) -> dict:
    return {"since": str(inputs.get("since"))}


def _how_they_ended(results: list[CallResult]) -> dict:
    return {"calls": len(results), "statuses": sorted({result.status for result in results})}


@sarvam_call(
    "sarvam_voice_agent_results",
    "voice_agents",
    run_type="tool",
    process_inputs=_since,
    process_outputs=_how_they_ended,
)
async def ended_calls(placer: CallPlacer, since: datetime) -> list[CallResult]:
    """The agent's calls placed since this time that are over."""
    return await placer.ended_since(since)


def result_url() -> str:
    """Where Sarvam posts the result of a call: this API's own public address."""
    return f"{ai_settings.PUBLIC_API_URL.rstrip('/')}/api/v1/coach-calls/result"


@lru_cache
def get_call_placer() -> CallPlacer | None:
    """None until every value Sarvam needs is set (AI_SETUP.md, section 14): no call is
    placed, and the in-app alerts work as before."""
    voice = ai_settings.voice_agent()
    if voice is None:
        return None
    return SarvamCallPlacer(
        voice.api_key,
        org_id=voice.org_id,
        workspace_id=voice.workspace_id,
        agent_id=voice.agent_id,
        agent_version=voice.agent_version,
        connection_id=voice.connection_id,
        agent_number=voice.agent_number,
        result_url=result_url(),
        first_language=params.calls.first_language,
        timeout_seconds=params.calls.timeout_seconds,
    )
