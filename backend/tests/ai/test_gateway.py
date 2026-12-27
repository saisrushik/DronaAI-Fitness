import pytest
from pydantic import BaseModel

from app.ai.config import AISettings
from app.ai.gateway.circuit import CircuitBreaker
from app.ai.gateway.errors import AllProvidersFailed
from app.ai.gateway.providers import Provider, build_providers
from app.ai.params import params
from app.ai.gateway.router import LLMGateway
from tests.ai.fakes import FakeChat, HttpError, gateway_of

class Answer(BaseModel):
    value: int


MESSAGES = ["What is the value?"]
GOOD = Answer(value=7)


async def test_first_provider_answers() -> None:
    first, second = FakeChat([GOOD]), FakeChat([GOOD])
    answer, meta = await gateway_of(first, second).generate(MESSAGES, Answer)

    assert answer.value == 7
    assert (meta.provider, meta.model) == ("p1", "model-1")
    assert (meta.input_tokens, meta.output_tokens) == (100, 50)
    assert second.calls == []


async def test_server_error_is_retried_once_then_the_next_provider_answers() -> None:
    first, second = FakeChat([HttpError(503)]), FakeChat([GOOD])
    _, meta = await gateway_of(first, second).generate(MESSAGES, Answer)

    assert len(first.calls) == 2
    assert meta.provider == "p2"
    assert [a.outcome for a in meta.attempts] == ["transient", "transient", "ok"]


@pytest.mark.parametrize("status", [401, 402, 403, 404])
async def test_unusable_provider_is_not_retried_and_is_paused(status: int) -> None:
    first, second = FakeChat([HttpError(status)]), FakeChat([GOOD])
    gateway = gateway_of(first, second)
    await gateway.generate(MESSAGES, Answer)
    _, meta = await gateway.generate(MESSAGES, Answer)

    assert len(first.calls) == 1  # no retry, and skipped on the second request
    assert meta.attempts[0].outcome == "skipped"
    assert meta.provider == "p2"


@pytest.mark.parametrize("status", [400, 422])
async def test_rejected_request_is_not_sent_again_to_the_same_provider(status: int) -> None:
    first, second = FakeChat([HttpError(status, "Tool choice is required")]), FakeChat([GOOD])
    _, meta = await gateway_of(first, second).generate(MESSAGES, Answer)

    assert len(first.calls) == 1
    assert [a.outcome for a in meta.attempts] == ["rejected", "ok"]


async def test_each_provider_is_asked_for_structured_output_in_its_own_way() -> None:
    tools, default = FakeChat([HttpError(500)]), FakeChat([GOOD])
    gateway = LLMGateway(
        [Provider("a", "m", tools, structured_method="function_calling"), Provider("b", "m", default)]
    )
    await gateway.generate(MESSAGES, Answer)

    assert set(tools.methods) == {"function_calling"} and default.methods == [None]


async def test_rate_limit_moves_on_at_once() -> None:
    first, second = FakeChat([HttpError(429)]), FakeChat([GOOD])
    _, meta = await gateway_of(first, second).generate(MESSAGES, Answer)

    assert len(first.calls) == 1
    assert [a.outcome for a in meta.attempts] == ["rate_limited", "ok"]


async def test_invalid_answer_gets_one_repair_attempt_with_the_error() -> None:
    chat = FakeChat(["I think the value is seven", GOOD])
    answer, meta = await gateway_of(chat).generate(MESSAGES, Answer)

    assert answer.value == 7
    assert [a.outcome for a in meta.attempts] == ["bad_output", "ok"]
    assert "not valid" in chat.calls[1][-1].content


async def test_json_returned_as_plain_text_is_accepted() -> None:
    structured = FakeChat(['Here you go: {"value": 3}'])
    plain = FakeChat(['```json\n{"value": 4}\n```'], structured=False)

    assert (await gateway_of(structured).generate(MESSAGES, Answer))[0].value == 3
    assert (await gateway_of(plain).generate(MESSAGES, Answer))[0].value == 4


async def test_slow_provider_times_out_and_the_next_one_answers() -> None:
    slow, fast = FakeChat([GOOD], delay=0.2), FakeChat([GOOD])
    _, meta = await gateway_of(slow, fast, timeout_seconds=0.01).generate(MESSAGES, Answer)

    assert meta.provider == "p2"
    assert meta.attempts[0].outcome == "transient"


async def test_all_providers_failing_raises_with_every_attempt() -> None:
    gateway = gateway_of(FakeChat([HttpError(500)]), FakeChat([HttpError(429)]))
    with pytest.raises(AllProvidersFailed) as failure:
        await gateway.generate(MESSAGES, Answer)

    assert [a.outcome for a in failure.value.attempts] == ["transient", "transient", "rate_limited"]


async def test_time_budget_stops_further_attempts() -> None:
    gateway = gateway_of(FakeChat([HttpError(500)]), FakeChat([GOOD]), budget_seconds=0)
    with pytest.raises(AllProvidersFailed) as failure:
        await gateway.generate(MESSAGES, Answer)

    assert {a.outcome for a in failure.value.attempts} == {"skipped"}


async def test_api_keys_never_appear_in_recorded_errors() -> None:
    gateway = gateway_of(FakeChat([HttpError(500, "bad key sk-secret-123 rejected")]), secrets=["sk-secret-123"])
    with pytest.raises(AllProvidersFailed) as failure:
        await gateway.generate(MESSAGES, Answer)

    details = " ".join(a.detail for a in failure.value.attempts)
    assert "sk-secret-123" not in details and "***" in details


def test_circuit_opens_after_repeated_failures_and_recovers() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60, clock=lambda: now[0])
    for _ in range(3):
        breaker.record_failure()
    assert breaker.is_open

    now[0] = 61
    assert not breaker.is_open  # one trial call is allowed
    breaker.record_failure()
    assert breaker.is_open

    now[0] = 200
    breaker.record_success()
    assert not breaker.is_open


def test_providers_follow_the_configured_order_and_skip_missing_keys() -> None:
    settings = AISettings(
        _env_file=None, OPENROUTER_API_KEY="or-key", GROQ_API_KEY="groq-key", SARVAM_API_KEY="  "
    )
    llm = params.llm.model_copy(
        update={"provider_order": ["openrouter", "groq", "sarvam"], "call_timeout_seconds": 12.5}
    )
    providers = build_providers(settings, llm)

    assert [p.name for p in providers] == ["openrouter", "groq"]
    assert providers[1].model == "groq-test"
    assert [p.structured_method for p in providers] == ["json_schema", "json_schema"]
    # langchain-openrouter takes its timeout in milliseconds, not seconds.
    assert providers[0].chat.request_timeout == 12500
    assert "or-key" not in repr(settings) and "groq-key" not in repr(settings)

def test_sampling_parameters_reach_every_provider() -> None:
    settings = AISettings(
        _env_file=None, SARVAM_API_KEY="s", GROQ_API_KEY="g", GOOGLE_API_KEY="k", OPENROUTER_API_KEY="o"
    )
    chats = {p.name: p.chat for p in build_providers(settings)}  # test parameters: top_p 0.9, seed 7

    assert chats["sarvam"].top_p == 0.9  # Sarvam has no seed setting
    assert chats["groq"].model_kwargs == {"top_p": 0.9, "seed": 7}
    assert (chats["gemini"].top_p, chats["gemini"].seed) == (0.9, 7)
    assert (chats["openrouter"].top_p, chats["openrouter"].seed) == (0.9, 7)

    unseeded = build_providers(settings, params.llm.model_copy(update={"seed": None}))
    assert {p.name: p.chat for p in unseeded}["groq"].model_kwargs == {"top_p": 0.9}
