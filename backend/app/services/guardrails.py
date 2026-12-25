"""Audit log for safety rules (FR-7.7)."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Customer, GuardrailEvent


def record_guardrails(
    db: AsyncSession,
    customer: Customer,
    events: list[dict],
    source: str,
    plan_id: uuid.UUID | None = None,
) -> None:
    """Logs safety events produced by the calculators and generators. The caller commits."""
    db.add_all(
        GuardrailEvent(
            customer_id=customer.id,
            plan_id=plan_id,
            source=source,
            rule=event["rule"],
            action=event["action"],
            detail=event["detail"][:1000],
        )
        for event in events
    )
