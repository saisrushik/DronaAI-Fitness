import os
from collections.abc import AsyncGenerator

# Tests run against a throwaway SQLite database, never the real one.
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-automated-tests-only")

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.db.session import Base, get_db  # noqa: E402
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
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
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


async def login(client: AsyncClient, email: str, password: str = "Password123!") -> dict:
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()
