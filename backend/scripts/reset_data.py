"""Delete all seeded data so `python -m scripts.seed` can rebuild it. Dev use only."""

import asyncio

from sqlalchemy import delete

from app.core.config import settings
from app.db.models import (
    AuthSession,
    BodyMeasurement,
    Coach,
    Customer,
    CustomerRequest,
    GuardrailEvent,
    Notification,
    ProgressLog,
    User,
    WeeklyReview,
    WorkoutDietPlan,
)
from app.db.session import AsyncSessionLocal


async def reset() -> None:
    async with AsyncSessionLocal() as db:
        for model in (
            AuthSession,
            GuardrailEvent,
            WeeklyReview,
            Notification,
            CustomerRequest,
            BodyMeasurement,
            ProgressLog,
            WorkoutDietPlan,
            Customer,
            Coach,
            User,
        ):
            await db.execute(delete(model))
        await db.commit()
    print("All users, coaches, customers and plans deleted.")


if __name__ == "__main__":
    if settings.is_production:
        raise SystemExit("Refusing to wipe data with ENVIRONMENT=production.")
    asyncio.run(reset())
