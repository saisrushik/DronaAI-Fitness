"""Model parameters for the AI layer, read once from `backend/params.yaml`.

That file is the only place these values live: nothing here has a default. Secrets and
on/off switches are not parameters; they stay in the environment (see `config.py`).
"""

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PROVIDER_NAMES = ("sarvam", "groq", "gemini", "openrouter")
ProviderName = Literal["sarvam", "groq", "gemini", "openrouter"]
PlanType = Literal["workout", "diet"]
ChatRole = Literal["customer", "coach"]

DEFAULT_PARAMS_FILE = Path(__file__).resolve().parents[2] / "params.yaml"
_PROMPTS_FOLDER = Path(__file__).parent / "prompts"


class ParamsError(RuntimeError):
    """`params.yaml` is missing or wrong. The message says what to fix."""


class _Section(BaseModel):
    # A misspelt name is an error, not a value that is silently ignored.
    model_config = ConfigDict(extra="forbid")


class ProviderParams(_Section):
    model: str = Field(min_length=1)
    structured_output: Literal["default", "function_calling", "json_schema", "json_mode"]
    reasoning: bool | None = None  # OpenRouter only

    @property
    def structured_method(self) -> str | None:
        """What LangChain's `with_structured_output` is given; None lets it choose."""
        return None if self.structured_output == "default" else self.structured_output


class LLMParams(_Section):
    provider_order: list[ProviderName] = Field(min_length=1)
    temperature: float = Field(ge=0, le=2)
    top_p: float = Field(gt=0, le=1)
    # Sent to the providers that accept one (Groq, Gemini, OpenRouter). None: not sent.
    seed: int | None
    max_output_tokens: int = Field(ge=256, le=32768)
    call_timeout_seconds: float = Field(gt=0, le=300)
    request_budget_seconds: float = Field(gt=0, le=600)
    tries_per_provider: int = Field(ge=1, le=4)
    providers: dict[ProviderName, ProviderParams]

    @model_validator(mode="after")
    def _consistent(self) -> "LLMParams":
        if len(set(self.provider_order)) != len(self.provider_order):
            raise ValueError("provider_order lists a provider twice")
        missing = [name for name in self.provider_order if name not in self.providers]
        if missing:
            raise ValueError(f"provider_order names {missing}, which have no entry under providers")
        if self.request_budget_seconds < self.call_timeout_seconds:
            raise ValueError("request_budget_seconds must be at least call_timeout_seconds")
        for name, provider in self.providers.items():
            if provider.reasoning is not None and name != "openrouter":
                raise ValueError(f"providers.{name}.reasoning: only openrouter has this setting")
        return self


class CircuitBreakerParams(_Section):
    failures_before_pause: int = Field(ge=1, le=20)
    pause_seconds: float = Field(gt=0, le=3600)
    unusable_pause_seconds: float = Field(gt=0, le=86400)


class EmbeddingParams(_Section):
    model: str = Field(min_length=1)
    dimensions: int = Field(ge=1, le=3072)
    batch_size: int = Field(ge=1, le=100)


class KnowledgeBaseParams(_Section):
    """The handbooks are split by recursive character splitting into chunks of a fixed size."""

    version: str = Field(pattern=r"^[a-z0-9]+$")
    chunk_size_chars: int = Field(ge=200, le=8000)
    chunk_overlap_chars: int = Field(ge=0, le=2000)

    @model_validator(mode="after")
    def _overlap_is_smaller(self) -> "KnowledgeBaseParams":
        if self.chunk_overlap_chars * 2 > self.chunk_size_chars:
            raise ValueError("chunk_overlap_chars must be at most half of chunk_size_chars")
        return self


class SparseParams(_Section):
    """BM25. `k1` is how much a repeated word adds; `b` is how much long chunks are held back."""

    k1: float = Field(ge=0, le=3)
    b: float = Field(ge=0, le=1)


class HybridParams(_Section):
    fusion: Literal["rrf", "weighted"]
    # Chunks taken from each of the dense and the sparse search before they are fused.
    candidates: int = Field(ge=1, le=50)
    rrf_k: int = Field(ge=1, le=1000)
    dense_weight: float = Field(ge=0, le=1)


class RetrievalParams(_Section):
    strategy: Literal["dense", "sparse", "hybrid"]
    top_k: int = Field(ge=1, le=20)
    max_chunks: int = Field(ge=1, le=30)
    timeout_seconds: float = Field(gt=0, le=120)
    max_chunk_chars: int = Field(ge=200, le=8000)
    sparse: SparseParams
    hybrid: HybridParams

    @model_validator(mode="after")
    def _enough_candidates(self) -> "RetrievalParams":
        if self.hybrid.candidates < self.top_k:
            raise ValueError("hybrid.candidates must be at least top_k")
        return self


class PlanParams(_Section):
    max_repairs: int = Field(ge=0, le=3)
    prompt_versions: dict[PlanType, str]

    @model_validator(mode="after")
    def _prompts_exist(self) -> "PlanParams":
        for name in ("workout", "diet"):
            version = self.prompt_versions.get(name)
            if version is None:
                raise ValueError(f"prompt_versions.{name} is missing")
            if not (_PROMPTS_FOLDER / f"{name}_{version}.md").is_file():
                raise ValueError(f"prompt_versions.{name}: app/ai/prompts/{name}_{version}.md does not exist")
        return self


class ChatSafetyParams(_Section):
    """The check every answer passes before the user sees it."""

    model: str = Field(min_length=1)
    block_threshold: float = Field(gt=0, lt=1)
    injury_alert_threshold: float = Field(gt=0, lt=1)
    # What happens to an answer when the check itself cannot be made.
    when_unavailable: Literal["block", "allow"]


class ChatGuardrailParams(_Section):
    """The guardrails run by NeMo Guardrails. Which rails run is in app/ai/guardrails/config."""

    # Prism's probability at or above which a message is stopped as an attempt to change the
    # assistant's rules, or as a question about a dangerous practice.
    message_threshold: float = Field(gt=0, lt=1)
    # The same for a message that is not about fitness or the app. Higher, because Prism is
    # less sure of this one.
    off_topic_threshold: float = Field(gt=0, lt=1)
    # An answer that does not pass is written again once before it is replaced.
    rewrite_once: bool
    # Tell the coach when a customer asks about a dangerous practice.
    alert_coach: bool
    # Show the coach what the customer wrote, not only that they asked.
    alert_coach_with_words: bool
    # Take phone, Aadhaar, PAN and card numbers and email addresses out of a message.
    mask_personal_data: bool
    # Prism's probability at or above which an answer is taken to state a fact about the
    # person that nothing it looked up contains.
    grounding_threshold: float = Field(gt=0, lt=1)
    # The most that Prism is shown of what was looked up.
    grounding_max_chars: int = Field(ge=500, le=60000)


class ChatParams(_Section):
    prompt_versions: dict[ChatRole, str]
    # Whether the assistant speaks of itself as a man or a woman, in languages that mark it.
    speaks_as: Literal["man", "woman"]
    temperature: float = Field(ge=0, le=2)
    max_output_tokens: int = Field(ge=128, le=8192)
    history_messages: int = Field(ge=0, le=100)
    max_tool_rounds: int = Field(ge=1, le=8)
    answer_budget_seconds: float = Field(gt=0, le=300)
    progress_days: int = Field(ge=1, le=90)
    stream_chunk_chars: int = Field(ge=1, le=400)
    stream_delay_ms: int = Field(ge=0, le=500)
    safety: ChatSafetyParams
    guardrails: ChatGuardrailParams

    @model_validator(mode="after")
    def _prompts_exist(self) -> "ChatParams":
        for role in ("customer", "coach"):
            version = self.prompt_versions.get(role)
            if version is None:
                raise ValueError(f"prompt_versions.{role} is missing")
            if not (_PROMPTS_FOLDER / f"chat_{role}_{version}.md").is_file():
                raise ValueError(f"prompt_versions.{role}: app/ai/prompts/chat_{role}_{version}.md does not exist")
        return self


class DocumentParams(_Section):
    """Medical documents a customer uploads (Sarvam Document AI, then an analysis)."""

    prompt_version: str = Field(pattern=r"^v[0-9]+$")
    # Only these providers may read the text of an uploaded document.
    analysis_providers: list[ProviderName] = Field(min_length=1)
    language: str = Field(pattern=r"^[a-z]{2,3}-IN$")
    max_file_mb: int = Field(ge=1, le=100)
    max_text_chars: int = Field(ge=1000, le=200000)
    read_timeout_seconds: float = Field(gt=0, le=600)
    poll_seconds: float = Field(gt=0, le=30)
    analysis_budget_seconds: float = Field(gt=0, le=300)
    max_per_customer: int = Field(ge=1, le=200)
    used_in_plans: int = Field(ge=1, le=20)

    @model_validator(mode="after")
    def _prompt_exists(self) -> "DocumentParams":
        if not (_PROMPTS_FOLDER / f"medical_report_{self.prompt_version}.md").is_file():
            raise ValueError(
                f"prompt_version: app/ai/prompts/medical_report_{self.prompt_version}.md does not exist"
            )
        return self


class TranslationParams(_Section):
    """Translating a chat answer (Sarvam Translate)."""

    model: str = Field(min_length=1)
    # The most characters sent in one call. A longer answer is sent in pieces.
    max_chars_per_call: int = Field(ge=100, le=2000)
    timeout_seconds: float = Field(gt=0, le=120)


class SpeechParams(_Section):
    """Voice in the chat: speech to text (Sarvam Saaras) and text to speech (Sarvam Bulbul)."""

    stt_model: str = Field(min_length=1)
    max_audio_mb: int = Field(ge=1, le=25)
    # Below this confidence in the language that was spoken, the answer language is left alone.
    min_language_confidence: float = Field(ge=0, le=1)
    # Take filler words ("um", a leading "So,") out of what was said.
    remove_fillers: bool
    tts_model: str = Field(min_length=1)
    tts_voice: str = Field(min_length=1)
    tts_pace: float = Field(ge=0.5, le=2.0)
    # How much the delivery varies from sentence to sentence: low is steady, high is lively.
    tts_temperature: float = Field(ge=0.01, le=1.0)
    # An answer is read aloud in parts (one call each): a short first part, then parts of at
    # most this many characters. At most tts_max_chars of an answer are read in all.
    tts_first_part_chars: int = Field(ge=20, le=2500)
    tts_chars_per_part: int = Field(ge=20, le=2500)
    tts_max_chars: int = Field(ge=100, le=50000)
    timeout_seconds: float = Field(gt=0, le=120)


CallReason = Literal["chat_injury", "logged_injury", "dangerous_practice", "emergency"]


class CallHours(_Section):
    """The hours of the day, in India, in which a coach may be phoned."""

    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def _in_order(self) -> "CallHours":
        if self.start >= self.end:
            raise ValueError("calls.hours.start must be earlier than calls.hours.end")
        return self


class CallParams(_Section):
    """Phone calls to a coach by the voice agent (Sarvam Voice Agents)."""

    enabled: bool
    # What a coach is phoned about.
    call_for: list[CallReason]
    hours: CallHours
    max_per_coach_per_day: int = Field(ge=1, le=100)
    # A call that was not answered, or met a busy line, is tried once more after this long.
    retry_unanswered: bool
    retry_after_seconds: float = Field(ge=0, le=600)
    # Seconds Sarvam may take to accept a call. The call itself is not waited for.
    timeout_seconds: float = Field(gt=0, le=60)
    # The language the agent starts in. It goes on in the language it is answered in.
    first_language: Literal[
        "English", "Hindi", "Bengali", "Gujarati", "Kannada", "Malayalam", "Marathi", "Odia", "Punjabi",
        "Tamil", "Telugu",
    ]
    # The most characters of the customer's words, and of the AI answer, that are read out.
    max_spoken_chars: int = Field(ge=100, le=2000)


class EvalTargets(_Section):
    """Scores an evaluation run must reach. Safety checks are not listed: they must be 100%."""

    context_precision: float = Field(ge=0, le=1)
    context_recall: float = Field(ge=0, le=1)
    chapter_hit_rate: float = Field(ge=0, le=1)
    faithfulness: float = Field(ge=0, le=1)
    plan_quality: float = Field(ge=1, le=5)
    judge_discrimination: float = Field(ge=0, le=1)
    max_fallback_rate: float = Field(ge=0, le=1)
    p95_seconds: float = Field(gt=0, le=600)


class EvalParams(_Section):
    # Used as the MLflow experiment and the LangSmith project of evaluation runs.
    tracking_name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    judge_order: list[ProviderName] = Field(min_length=1)
    judge_temperature: float = Field(ge=0, le=2)
    # How many plans are spoiled on purpose to check that the judge marks them down. 0: none.
    judge_check_plans: int = Field(ge=0, le=20)
    safety_model: str = Field(min_length=1)
    safety_review_threshold: float = Field(gt=0, lt=1)
    row_delay_seconds: float = Field(ge=0, le=120)
    ragas_workers: int = Field(ge=1, le=16)
    targets: EvalTargets

    @model_validator(mode="after")
    def _judges_unique(self) -> "EvalParams":
        if len(set(self.judge_order)) != len(self.judge_order):
            raise ValueError("judge_order lists a provider twice")
        return self


class Params(_Section):
    llm: LLMParams
    circuit_breaker: CircuitBreakerParams
    embeddings: EmbeddingParams
    knowledge_base: KnowledgeBaseParams
    retrieval: RetrievalParams
    plans: PlanParams
    chat: ChatParams
    documents: DocumentParams
    translation: TranslationParams
    speech: SpeechParams
    calls: CallParams
    evals: EvalParams

    @model_validator(mode="after")
    def _judges_have_models(self) -> "Params":
        missing = [name for name in self.evals.judge_order if name not in self.llm.providers]
        if missing:
            raise ValueError(f"evals.judge_order names {missing}, which have no entry under llm.providers")
        unknown = [name for name in self.documents.analysis_providers if name not in self.llm.providers]
        if unknown:
            raise ValueError(
                f"documents.analysis_providers names {unknown}, which have no entry under llm.providers"
            )
        return self


def load_params(path: Path | None = None) -> Params:
    """Reads and checks the parameters file. `AI_PARAMS_FILE` names another file (tests use it)."""
    path = path or Path(os.environ.get("AI_PARAMS_FILE") or DEFAULT_PARAMS_FILE)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ParamsError(f"The AI parameters file {path} could not be read: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ParamsError(f"{path} is not valid YAML: {exc}") from exc
    try:
        return Params.model_validate(data or {})
    except ValidationError as exc:
        problems = "\n".join(
            f"  {'.'.join(str(part) for part in error['loc']) or '(file)'}: {error['msg']}"
            for error in exc.errors()
        )
        raise ParamsError(f"{path} has values that cannot be used:\n{problems}") from exc


params = load_params()
