"""Phone calls placed by a voice agent, with Sarvam Voice Agents.

The agent itself (what it says, its voice, the phone number it calls from) is set up in
Sarvam's workspace, not here: see AI_SETUP.md, section 14. This app does two things. It
asks Sarvam to place one call, giving the agent what it needs to say (`place`). And when
the call is over, Sarvam posts the result to the address given with the call
(`app/api/routes/coach_calls.py`).

The phone number is passed on to Sarvam and nowhere else: it is not logged or traced.
"""

import logging
from functools import lru_cache
from typing import Protocol

import httpx

from app.ai.config import ai_settings
from app.ai.params import params

logger = logging.getLogger(__name__)

API = "https://apps.sarvam.ai/api/outbounds/v1/orgs/{org}/workspaces/{workspace}/outbounds"


class CallError(Exception):
    """The call could not be placed. The message is written for the coach."""


class CallPlacer(Protocol):
    async def place(self, phone_number: str, variables: dict[str, str], reference: dict[str, str]) -> str:
        """Asks for one call to this number. `variables` is what the agent is told.
        `reference` comes back with the result, so the result can be matched to the call.
        Returns Sarvam's name for the call."""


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
