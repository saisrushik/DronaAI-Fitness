import os
from collections.abc import AsyncGenerator
from pathlib import Path

# Tests run against a throwaway SQLite database, never the real one.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-automated-tests-only")
# Tests never reach a real AI provider, vector database or tracing service, whatever is in .env.
for _name in (
    "SARVAM_API_KEY",
    "GROQ_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "PINECONE_API_KEY",
    "LANGSMITH_API_KEY",
    "MLFLOW_TRACKING_URI",
):
    os.environ[_name] = ""
# Plans are only generated through the AI layer. With no provider keys, every draft is the
# rule-based fallback, which is what tests that are not about the AI itself work with.
os.environ["AI_ENABLED"] = "true"
# Tests use their own fixed model parameters, so editing backend/params.yaml never breaks them.
os.environ["AI_PARAMS_FILE"] = str(Path(__file__).parent / "params.test.yaml")
os.environ["LANGSMITH_TRACING"] = "false"

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.db.models import CHAT_SCHEMA  # noqa: E402
from app.db.session import Base, get_db, get_session_factory  # noqa: E402
from app.main import app  # noqa: E402

CUSTOMER = {
    "first_name": "Test",
    "last_name": "Customer",
    "email": "customer@test.com",
    "password": "Password123!",
    "role": "customer",
    "accepted_disclaimer": True,
    "date_of_birth": "1994-03-15",
    "gender": "male",
    "height_cm": 180,
    "weight_kg": 85,
    "waist_cm": 94,
    "neck_cm": 40,
}

COACH = {
    "first_name": "Test",
    "last_name": "Coach",
    "email": "coach@test.com",
    "password": "Password123!",
    "role": "coach",
    "accepted_disclaimer": True,
}

CUSTOMER_PROFILE = {
    "height_cm": 180,
    "weight_kg": 85,
    "waist_cm": 94,
    "neck_cm": 40,
    "activity_level": "moderate",
    "primary_goal": "lose_fat",
    "diet_type": "non_vegetarian",
    "budget_level": "medium",
    "dietary_preferences": [],
    "medical_conditions": [],
    "stress_level": "medium",
    "injuries": [],
    "training_experience": "intermediate",
    "training_location": "gym",
    "training_days_per_week": 4,
}


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    # SQLite has no schemas, so the tables of the `chat` schema are created without one.
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {CHAT_SCHEMA: None}},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # SQLite ignores ON DELETE CASCADE / SET NULL unless asked to enforce foreign keys.
    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def override_get_db() -> AsyncGenerator:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.state.limiter.reset()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        async_client.session_factory = session_factory  # type: ignore[attr-defined]
        yield async_client

    app.dependency_overrides.clear()
    await engine.dispose()


async def register(client: AsyncClient, payload: dict) -> None:
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201, response.text


async def sent_plan(client: AsyncClient, customer_id: str, plan_type: str) -> dict:
    """As the logged-in coach: generates a plan and sends it to the customer."""
    draft = await client.post(
        f"/api/v1/coach/customers/{customer_id}/plans", json={"plan_type": plan_type}
    )
    assert draft.status_code == 201, draft.text
    sent = await client.post(f"/api/v1/coach/plans/{draft.json()['id']}/send")
    assert sent.status_code == 200, sent.text
    return sent.json()


async def login(client: AsyncClient, email: str, password: str = "Password123!") -> dict:
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()
