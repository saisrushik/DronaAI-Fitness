"""Secrets and switches for the AI layer, read from the environment.

Keys are SecretStr so they never show up in logs or errors. Model parameters (which model,
temperature, timeouts and so on) are not here: they live in `backend/params.yaml`.
"""

from dataclasses import dataclass

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.ai.params import PROVIDER_NAMES, params

__all__ = ["PROVIDER_NAMES", "AISettings", "ai_settings"]


@dataclass(frozen=True)
class VoiceAgent:
    """What Sarvam Voice Agents needs to place a call. Each value is copied from Sarvam's
    workspace (AI_SETUP.md, section 14)."""

    api_key: str
    org_id: str
    workspace_id: str
    agent_id: str
    agent_version: int
    connection_id: str
    agent_number: str


class AISettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Master switch. Every plan is drafted by the AI layer, so no plan is generated while off.
    AI_ENABLED: bool = False
    # Comma-separated coach IDs allowed to generate plans. Empty means every coach.
    AI_PILOT_COACH_IDS: str = ""
    AI_DAILY_LIMIT_PER_COACH: int = 30

    # --- LLM gateway ---
    SARVAM_API_KEY: SecretStr | None = None
    GROQ_API_KEY: SecretStr | None = None
    GOOGLE_API_KEY: SecretStr | None = None
    OPENROUTER_API_KEY: SecretStr | None = None

    # --- Vector database ---
    PINECONE_API_KEY: SecretStr | None = None
    PINECONE_INDEX: str = "drona-kb"
    # Namespaces are "{KB_ENV}-{handbook}-{version}", so a new version can be tested first.
    KB_ENV: str = "dev"
    # Only chapters a coach has approved are used for plans.
    KB_REQUIRE_APPROVED: bool = True

    # --- Phone calls to coaches (Sarvam Voice Agents) ---
    # The workspace's own API key: not the same key as SARVAM_API_KEY.
    SARVAM_VOICE_API_KEY: SecretStr | None = None
    SARVAM_VOICE_ORG_ID: str = ""
    SARVAM_VOICE_WORKSPACE_ID: str = ""
    # The agent that makes the calls, and the committed version of it to use.
    SARVAM_VOICE_AGENT_ID: str = ""
    # A number, kept as text so that an empty line in .env does not stop the app.
    SARVAM_VOICE_AGENT_VERSION: str = ""
    # The phone connection and the number the agent calls from ("+9180...").
    SARVAM_VOICE_CONNECTION_ID: str = ""
    SARVAM_VOICE_AGENT_NUMBER: str = ""
    # The public address of this API ("https://....onrender.com"). Sarvam posts the result
    # of each call to it.
    PUBLIC_API_URL: str = ""

    # --- Tracking ---
    LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: SecretStr | None = None
    LANGSMITH_PROJECT: str = "drona-dev"
    LANGSMITH_ENDPOINT: str = ""
    # Local MLflow server. Leave empty (as in production) to turn MLflow off.
    MLFLOW_TRACKING_URI: str = ""

    @property
    def pilot_coach_ids(self) -> set[str]:
        return {c.strip() for c in self.AI_PILOT_COACH_IDS.split(",") if c.strip()}

    def key_for(self, provider: str) -> str | None:
        key = {
            "sarvam": self.SARVAM_API_KEY,
            "groq": self.GROQ_API_KEY,
            "gemini": self.GOOGLE_API_KEY,
            "openrouter": self.OPENROUTER_API_KEY,
        }.get(provider)
        value = key.get_secret_value().strip() if key else ""
        return value or None

    def voice_agent(self) -> VoiceAgent | None:
        """Everything needed to place a call, or None while any of it is missing."""
        key = self.SARVAM_VOICE_API_KEY.get_secret_value().strip() if self.SARVAM_VOICE_API_KEY else ""
        # Sarvam's workspace shows a version as "v1", so that is accepted as well as "1".
        version = self.SARVAM_VOICE_AGENT_VERSION.strip().lstrip("vV")
        agent = VoiceAgent(
            api_key=key,
            org_id=self.SARVAM_VOICE_ORG_ID.strip(),
            workspace_id=self.SARVAM_VOICE_WORKSPACE_ID.strip(),
            agent_id=self.SARVAM_VOICE_AGENT_ID.strip(),
            agent_version=int(version) if version.isdigit() else 0,
            connection_id=self.SARVAM_VOICE_CONNECTION_ID.strip(),
            agent_number=self.SARVAM_VOICE_AGENT_NUMBER.strip(),
        )
        complete = all(vars(agent).values()) and self.PUBLIC_API_URL.strip().startswith("https://")
        return agent if complete else None

    def secret_values(self) -> list[str]:
        """Every configured key, for scrubbing error messages before they are stored."""
        keys = (
            self.SARVAM_API_KEY,
            self.GROQ_API_KEY,
            self.GOOGLE_API_KEY,
            self.OPENROUTER_API_KEY,
            self.PINECONE_API_KEY,
            self.LANGSMITH_API_KEY,
            self.SARVAM_VOICE_API_KEY,
        )
        values = [k.get_secret_value().strip() for k in keys if k]
        return [v for v in values if v]

    def namespace(self, kb: str) -> str:
        return f"{self.KB_ENV}-{kb}-{params.knowledge_base.version}"


ai_settings = AISettings()
