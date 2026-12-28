from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_customer, get_current_user
from app.db.models import BodyMeasurement, Customer, User
from app.db.session import get_db
from app.schemas.user import MeasurementCreate, MeasurementResponse
from app.services.measurements import log_measurement as save_measurement

router = APIRouter(prefix="/measurements", tags=["measurements"])


@router.get("", response_model=list[MeasurementResponse])
async def my_measurements(
    customer: Customer = Depends(get_current_customer), db: AsyncSession = Depends(get_db)
) -> list[BodyMeasurement]:
    result = await db.execute(
        select(BodyMeasurement)
        .where(BodyMeasurement.customer_id == customer.id)
        .order_by(BodyMeasurement.recorded_at, BodyMeasurement.created_at)
    )
    return list(result.scalars().all())


@router.post("", response_model=MeasurementResponse, status_code=201)
async def log_measurement(
    payload: MeasurementCreate,
    user: User = Depends(get_current_user),
    customer: Customer = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
) -> BodyMeasurement:
    values = payload.model_dump(exclude={"recorded_at"})
    return await save_measurement(db, user, customer, values, payload.recorded_at)
