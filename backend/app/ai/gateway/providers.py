"""Builds the chat model for each provider. The only place provider packages are imported."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.ai.config import AISettings
from app.ai.params import LLMParams, params


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    chat: Any  # a LangChain chat model (or a fake with the same methods in tests)
    structured_method: str | None = None


def _common(settings: AISettings, llm: LLMParams, provider: str) -> dict:
    return {
        "model": llm.providers[provider].model,
        "api_key": settings.key_for(provider),
        "temperature": llm.temperature,
        "max_tokens": llm.max_output_tokens,
        # The gateway does its own retries and failover.
        "max_retries": 0,
    }


def _seed(llm: LLMParams) -> dict:
    return {} if llm.seed is None else {"seed": llm.seed}


def _sarvam(settings: AISettings, llm: LLMParams) -> Any:
    from langchain_sarvam import ChatSarvam

    # Sarvam has no seed setting.
    return ChatSarvam(
        **_common(settings, llm, "sarvam"),
        top_p=llm.top_p,
        model_kwargs={"request_options": {"timeout_in_seconds": llm.call_timeout_seconds}},
    )


def _groq(settings: AISettings, llm: LLMParams) -> Any:
    from langchain_groq import ChatGroq

    # This integration has no field for these two, so they go in with the request itself.
    return ChatGroq(
        **_common(settings, llm, "groq"),
        timeout=llm.call_timeout_seconds,
        model_kwargs={"top_p": llm.top_p, **_seed(llm)},
    )


def _gemini(settings: AISettings, llm: LLMParams) -> Any:
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        **_common(settings, llm, "gemini"),
        timeout=llm.call_timeout_seconds,
        top_p=llm.top_p,
        **_seed(llm),
    )


def _openrouter(settings: AISettings, llm: LLMParams) -> Any:
    from langchain_openrouter import ChatOpenRouter

    # This integration takes its timeout in milliseconds.
    timeout_ms = int(llm.call_timeout_seconds * 1000)
    reasoning = llm.providers["openrouter"].reasoning
    options = {} if reasoning is None else {"reasoning": {"enabled": reasoning}}
    return ChatOpenRouter(
        **_common(settings, llm, "openrouter"),
        timeout=timeout_ms,
        top_p=llm.top_p,
        **_seed(llm),
        **options,
    )


_BUILDERS: dict[str, Callable[[AISettings, LLMParams], Any]] = {
    "sarvam": _sarvam,
    "groq": _groq,
    "gemini": _gemini,
    "openrouter": _openrouter,
}


def build_providers(settings: AISettings, llm: LLMParams = params.llm) -> list[Provider]:
    """Providers in the order set in params.yaml. One with no API key is left out."""
    return [
        Provider(
            name=name,
            model=llm.providers[name].model,
            chat=_BUILDERS[name](settings, llm),
            structured_method=llm.providers[name].structured_method,
        )
        for name in llm.provider_order
        if settings.key_for(name)
    ]
