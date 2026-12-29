from fastapi import APIRouter

from app.api.routes import (
    auth,
    chat,
    coach,
    coach_calls,
    health,
    measurements,
    medical_documents,
    notifications,
    plans,
    progress,
    requests,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(coach.router)
api_router.include_router(plans.router)
api_router.include_router(requests.router)
api_router.include_router(notifications.router)
api_router.include_router(measurements.router)
api_router.include_router(medical_documents.router)
api_router.include_router(progress.router)
api_router.include_router(chat.router)
api_router.include_router(coach_calls.router)
