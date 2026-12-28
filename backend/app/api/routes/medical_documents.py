"""Medical documents API: a customer uploads a report, sees its analysis, and can delete it.

The file is sent as the body of the request, not as a form, so its size can be checked as
it arrives. It is read by Sarvam Document AI and analysed; only the analysis is stored.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.documents import analysis
from app.ai.documents.reader import DocumentError
from app.ai.params import params
from app.api.deps import get_current_customer, get_current_user
from app.core.rate_limit import DOCUMENT_LIMIT, limiter
from app.db.models import Customer, MedicalDocument, User
from app.db.session import get_db
from app.schemas.medical import MedicalDocumentResponse
from app.schemas.user import MessageResponse
from app.services import medical_history

router = APIRouter(prefix="/medical-documents", tags=["medical documents"])


def max_upload_bytes() -> int:
    return params.documents.max_file_mb * 1024 * 1024


async def _file(request: Request) -> bytes:
    """The uploaded file. Stops reading as soon as it is over the limit, whatever the
    request said about its own size."""
    limit = max_upload_bytes()
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > limit:
            raise HTTPException(413, f"The file is larger than {params.documents.max_file_mb} MB.")
    if not received:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No file was sent.")
    return bytes(received)


@router.get("", response_model=list[MedicalDocumentResponse])
async def my_medical_history(
    customer: Customer = Depends(get_current_customer), db: AsyncSession = Depends(get_db)
) -> list[MedicalDocument]:
    return await medical_history.documents_of(db, customer)


@router.post("", response_model=MedicalDocumentResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(DOCUMENT_LIMIT)
async def upload_medical_document(
    request: Request,
    name: str = Query(min_length=1, max_length=200, description="The file's name"),
    source: Literal["profile", "chat"] = "profile",
    user: User = Depends(get_current_user),
    customer: Customer = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
) -> MedicalDocument:
    reason = analysis.unavailable_reason()
    if reason:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, reason)
    content = await _file(request)
    try:
        return await medical_history.add_document(db, user, customer, name, content, source)
    except DocumentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@router.delete("/{document_id}", response_model=MessageResponse)
async def delete_medical_document(
    document_id: uuid.UUID,
    user: User = Depends(get_current_user),
    customer: Customer = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    document = await medical_history.own_document(db, customer, document_id)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    await medical_history.delete_document(db, user, customer, document)
    return MessageResponse(message="The document was removed from your medical history.")
