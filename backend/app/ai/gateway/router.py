"""LLM gateway: tries each provider in order until one gives a usable answer.

Two kinds of call share the same failover, retries, time budget and circuit breakers:
- `generate`: an object that matches a schema (plan drafts, judges);
- `converse`: one turn of a conversation in which the model may ask for tools (the chat
  assistant).

The gateway guarantees a well-formed answer. Whether the answer is *safe* is decided by the
caller: the plan workflow or the chat service.
"""

import asyncio
import json
import random
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, TypeVar

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import BaseModel, ValidationError

from app.ai.gateway.circuit import CircuitBreaker
from app.ai.gateway.errors import (
    AllProvidersFailed,
    BadOutput,
    FailureKind,
    classify,
    describe,
    retry_after_seconds,
)
from app.ai.gateway.providers import Provider
from app.ai.params import CircuitBreakerParams, params

T = TypeVar("T", bound=BaseModel)
# Calls one provider: (provider, messages) -> (the answer, the provider's raw message).
ProviderCall = Callable[[Provider, list[BaseMessage]], Awaitable[tuple[Any, Any]]]

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
# What providers report when an answer stopped because it reached the output limit.
_CUT_OFF = {"length", "max_tokens"}


@dataclass
class Attempt:
    provider: str
    model: str
    outcome: str  # "ok", "skipped" or a FailureKind value
    detail: str = ""
    latency_ms: int = 0


@dataclass
class GatewayMeta:
    """What happened during one gateway call. Stored on the plan and shown to the coach."""

    provider: str = ""
    model: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def text_of(message: Any) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return content if isinstance(content, str) else str(content)


def parse_json_answer(text: str, schema: type[T]) -> T:
    """Reads a JSON object out of a model's text answer and validates it."""
    match = _JSON_BLOCK.search(text or "")
    if not match:
        raise BadOutput("The answer contained no JSON object", text)
    try:
        return schema.model_validate(json.loads(match.group(0)))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise BadOutput(f"The answer did not match the expected format: {exc}", text) from exc


class LLMGateway:
    """The limits default to the values in params.yaml; tests pass their own."""

    def __init__(
        self,
        providers: Sequence[Provider],
        *,
        timeout_seconds: float = params.llm.call_timeout_seconds,
        budget_seconds: float = params.llm.request_budget_seconds,
        tries_per_provider: int = params.llm.tries_per_provider,
        breaker: CircuitBreakerParams = params.circuit_breaker,
        secrets: Sequence[str] = (),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._providers = list(providers)
        self._timeout = timeout_seconds
        self._budget = budget_seconds
        self._tries = tries_per_provider  # the first call, plus retries or corrections
        self._unusable_pause = breaker.unusable_pause_seconds
        self._secrets = list(secrets)
        self._clock = clock
        self._sleep = sleep
        self._breakers = {
            p.name: CircuitBreaker(breaker.failures_before_pause, breaker.pause_seconds, clock)
            for p in self._providers
        }

    @property
    def provider_names(self) -> list[str]:
        return [p.name for p in self._providers]

    @property
    def budget_seconds(self) -> float:
        return self._budget

    async def generate(
        self,
        messages: Sequence[BaseMessage],
        schema: type[T],
        budget_seconds: float | None = None,
    ) -> tuple[T, GatewayMeta]:
        """Returns an instance of `schema` from the first provider that produces a valid one.

        `budget_seconds` shortens the time allowed for this call, so a caller that makes
        several calls for one request can keep the whole request inside one limit.
        """

        async def call(provider: Provider, sent: list[BaseMessage]) -> tuple[T, Any]:
            return await self._call(provider, sent, schema)

        return await self._first_answer(call, messages, budget_seconds, correct_bad_output=True)

    async def converse(
        self,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any],
        budget_seconds: float | None = None,
    ) -> tuple[AIMessage, GatewayMeta]:
        """One turn of a conversation. The returned message is either the answer, or the
        tool calls the model wants run before it answers (`message.tool_calls`).

        `tools` are LangChain tools. They are only described to the model here; running
        them is the caller's job.
        """

        async def call(provider: Provider, sent: list[BaseMessage]) -> tuple[AIMessage, Any]:
            chat = provider.chat.bind_tools(list(tools)) if tools else provider.chat
            reply = await chat.ainvoke(sent)
            if not getattr(reply, "tool_calls", None):
                if not text_of(reply).strip():
                    raise BadOutput("The model returned neither an answer nor a tool call")
                # A model that reasons before it answers can spend the output limit on the
                # reasoning. What is left of the answer then stops in the middle of a sentence.
                finish = str((getattr(reply, "response_metadata", None) or {}).get("finish_reason", ""))
                if finish.lower() in _CUT_OFF:
                    raise BadOutput("The answer was cut off at the output limit", text_of(reply))
            return reply, reply

        return await self._first_answer(call, messages, budget_seconds, correct_bad_output=False)

    async def _first_answer(
        self,
        call: ProviderCall,
        messages: Sequence[BaseMessage],
        budget_seconds: float | None,
        correct_bad_output: bool,
    ) -> tuple[Any, GatewayMeta]:
        meta = GatewayMeta()
        started = self._clock()
        budget = self._budget if budget_seconds is None else min(self._budget, budget_seconds)

        for provider in self._providers:
            breaker = self._breakers[provider.name]
            if breaker.is_open:
                meta.attempts.append(
                    Attempt(provider.name, provider.model, "skipped", "Paused after earlier failures")
                )
                continue

            result = await self._try_provider(
                provider, list(messages), call, meta, started, budget, correct_bad_output
            )
            if result is not None:
                breaker.record_success()
                parsed, raw = result
                usage = getattr(raw, "usage_metadata", None) or {}
                meta.provider, meta.model = provider.name, provider.model
                meta.input_tokens = int(usage.get("input_tokens", 0) or 0)
                meta.output_tokens = int(usage.get("output_tokens", 0) or 0)
                meta.latency_ms = round((self._clock() - started) * 1000)
                return parsed, meta

        meta.latency_ms = round((self._clock() - started) * 1000)
        raise AllProvidersFailed(meta.attempts)

    async def _try_provider(
        self,
        provider: Provider,
        messages: list[BaseMessage],
        call: ProviderCall,
        meta: GatewayMeta,
        started: float,
        budget: float,
        correct_bad_output: bool,
    ) -> tuple[Any, Any] | None:
        breaker = self._breakers[provider.name]
        for attempt_number in range(self._tries):
            remaining = budget - (self._clock() - started)
            if remaining <= 0:
                meta.attempts.append(
                    Attempt(provider.name, provider.model, "skipped", "Time budget used up")
                )
                return None

            call_started = self._clock()
            try:
                parsed, raw = await asyncio.wait_for(
                    call(provider, messages), min(self._timeout, remaining)
                )
            except Exception as exc:  # noqa: BLE001 - every provider failure is handled here
                kind = classify(exc)
                meta.attempts.append(
                    Attempt(
                        provider.name,
                        provider.model,
                        kind.value,
                        describe(exc, self._secrets),
                        round((self._clock() - call_started) * 1000),
                    )
                )
                if kind is FailureKind.RATE_LIMITED:
                    breaker.open_for(retry_after_seconds(exc))
                    return None
                if kind is FailureKind.UNUSABLE:
                    breaker.open_for(self._unusable_pause)
                    return None
                if kind is FailureKind.REJECTED:
                    # Sending the same request again would be refused again.
                    breaker.record_failure()
                    return None

                breaker.record_failure()
                if attempt_number + 1 >= self._tries or breaker.is_open:
                    return None
                if kind is FailureKind.BAD_OUTPUT and correct_bad_output:
                    messages = [*messages, *self._repair_messages(exc)]
                else:
                    await self._sleep(0.5 + random.random())
                continue

            meta.attempts.append(
                Attempt(
                    provider.name,
                    provider.model,
                    "ok",
                    latency_ms=round((self._clock() - call_started) * 1000),
                )
            )
            return parsed, raw
        return None

    @staticmethod
    def _repair_messages(exc: BaseException) -> list[BaseMessage]:
        raw_text = getattr(exc, "raw_text", "")
        previous = [AIMessage(content=raw_text[:4000])] if raw_text else []
        return [
            *previous,
            HumanMessage(
                content=f"That answer was not valid: {str(exc)[:600]}\n"
                "Reply again with only a JSON object that matches the required format."
            ),
        ]

    @staticmethod
    async def _call(provider: Provider, messages: list[BaseMessage], schema: type[T]) -> tuple[T, Any]:
        options = {"method": provider.structured_method} if provider.structured_method else {}
        try:
            structured = provider.chat.with_structured_output(schema, include_raw=True, **options)
        except NotImplementedError:
            raw = await provider.chat.ainvoke(messages)
            return parse_json_answer(text_of(raw), schema), raw

        result = await structured.ainvoke(messages)
        raw, parsed = result.get("raw"), result.get("parsed")
        if isinstance(parsed, dict):
            try:
                parsed = schema.model_validate(parsed)
            except ValidationError as exc:
                raise BadOutput(f"The answer did not match the expected format: {exc}") from exc
        if parsed is None:
            # Some models return the JSON as plain text instead of through the structured channel.
            parsed = parse_json_answer(text_of(raw), schema)
        return parsed, raw
