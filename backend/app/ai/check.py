"""Checks every AI service with one small real call. Never prints a key.

Each LLM is asked for a small workout draft in the same structured format a real plan uses,
because a model can pass a one-word test and still fail on a real plan.

    python -m app.ai.check

Models, timeouts and the provider order come from backend/params.yaml.
"""

import asyncio
import time
import urllib.error
import urllib.request

from langchain_core.messages import HumanMessage

from app.ai.config import PROVIDER_NAMES, ai_settings
from app.ai.gateway.errors import AllProvidersFailed, describe
from app.ai.gateway.providers import build_providers
from app.ai.gateway.router import LLMGateway
from app.ai.params import params
from app.ai.schemas import WorkoutDraft
from app.ai.tracing import reach_local_server_directly

TEST_PROMPT = (
    "Draft a 2-day beginner workout plan. Use only these exercises: Goblet squat, Push-ups, "
    "Lat pulldown, Plank, Cycling, Lunges. Give each day 3 exercises, a focus and a "
    "one-sentence reason. Keep every text field under 25 words."
)


def _line(name: str, result: str) -> None:
    print(f"  {name:<34} {result}")


async def _check_llms() -> None:
    providers = {p.name: p for p in build_providers(ai_settings)}
    for position, name in enumerate(params.llm.provider_order, start=1):
        label = f"{position}. {name} ({params.llm.providers[name].model})"
        if name not in providers:
            _line(label, "no key set - skipped by the gateway")
            continue
        gateway = LLMGateway([providers[name]], secrets=ai_settings.secret_values())
        started = time.monotonic()
        try:
            draft, _ = await gateway.generate([HumanMessage(content=TEST_PROMPT)], WorkoutDraft)
            _line(label, f"OK - drafted {len(draft.days)} days in {time.monotonic() - started:.1f}s")
        except AllProvidersFailed as failure:
            last = failure.attempts[-1]
            _line(label, f"FAILED - {last.outcome}: {last.detail}")
    for name in PROVIDER_NAMES:
        if name not in params.llm.provider_order:
            _line(f"-  {name}", "not in llm.provider_order (params.yaml)")


def _check_embeddings() -> None:
    from app.rag.embeddings import build_embedder

    label = f"Embeddings ({params.embeddings.model})"
    embedder = build_embedder(ai_settings)
    if embedder is None:
        return _line(label, "no GOOGLE_API_KEY set")
    try:
        size = len(embedder.embed_query("warm-up before squats"))
    except Exception as exc:  # noqa: BLE001
        return _line(label, f"FAILED - {describe(exc, ai_settings.secret_values())}")
    expected = params.embeddings.dimensions
    _line(label, f"OK ({size} dimensions)" if size == expected else f"FAILED - got {size}, expected {expected}")


def _check_pinecone() -> None:
    from app.rag.store import build_store

    label = f"Pinecone index ({ai_settings.PINECONE_INDEX})"
    store = build_store(ai_settings)
    if store is None:
        return _line(label, "no PINECONE_API_KEY set")
    try:
        if not store.index_exists():
            return _line(label, "key OK - index not created yet (run python -m app.rag.ingest)")
        counts = {kb: len(store.existing_ids(ai_settings.namespace(kb))) for kb in ("workout", "diet")}
    except Exception as exc:  # noqa: BLE001
        return _line(label, f"FAILED - {describe(exc, ai_settings.secret_values())}")
    _line(label, f"OK ({counts['workout']} workout and {counts['diet']} diet chunks stored)")


def _check_tracking() -> None:
    key = ai_settings.LANGSMITH_API_KEY.get_secret_value().strip() if ai_settings.LANGSMITH_API_KEY else ""
    if not ai_settings.LANGSMITH_TRACING or not key:
        _line("LangSmith", "off (set LANGSMITH_TRACING=true and LANGSMITH_API_KEY)")
    else:
        try:
            from langsmith import Client

            client = Client(api_key=key, api_url=ai_settings.LANGSMITH_ENDPOINT or None)
            next(iter(client.list_projects(limit=1)), None)
            _line("LangSmith", f"OK (project {ai_settings.LANGSMITH_PROJECT})")
        except Exception as exc:  # noqa: BLE001
            _line("LangSmith", f"FAILED - {describe(exc, ai_settings.secret_values())}")

    uri = ai_settings.MLFLOW_TRACKING_URI
    if not uri:
        return _line("MLflow", "off (MLFLOW_TRACKING_URI is empty)")
    reach_local_server_directly(uri)
    try:
        with urllib.request.urlopen(f"{uri.rstrip('/')}/health", timeout=4) as response:  # noqa: S310
            _line("MLflow", "OK" if response.status == 200 else f"FAILED - HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        _line("MLflow", f"FAILED - {uri} answered HTTP {exc.code}. Is something else using that port?")
    except Exception as exc:  # noqa: BLE001
        _line("MLflow", f"FAILED - is `mlflow server` running? ({type(exc).__name__})")


def main() -> None:
    print(f"AI layer: {'ON' if ai_settings.AI_ENABLED else 'OFF (AI_ENABLED=false)'}")
    print("Model parameters: backend/params.yaml")
    print("\nLLM gateway, in the order providers are tried:")
    asyncio.run(_check_llms())
    print("\nKnowledge base:")
    _check_embeddings()
    _check_pinecone()
    _line("Approved chapters only", "yes" if ai_settings.KB_REQUIRE_APPROVED else "NO - drafts are used too")
    print("\nTracking:")
    _check_tracking()


if __name__ == "__main__":
    main()
