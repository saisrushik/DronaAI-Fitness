"""A customer's medical history: the analyses of the medical documents they uploaded.

Used by the medical documents API, by plan generation and by the chat assistant, so all
three follow the same rules. The file itself is never stored.
"""

import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.documents import analysis
from app.ai.documents.reader import DocumentError
from app.ai.params import params
from app.db.models import Coach, Customer, MedicalDocument, Notification, User

MAX_NAME_CHARS = 80
# What a file of each kind starts with. The name and the browser's label are not trusted.
_SIGNATURES = {"pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}
# The name is shown to the assistant, so it holds only what a file name needs.
_NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9 ._()-]+")


def file_type_of(content: bytes) -> str | None:
    """pdf, png or jpg, told from the first bytes of the file. None for anything else."""
    return next((kind for kind, start in _SIGNATURES.items() if content.startswith(start)), None)


def clean_name(name: str, file_type: str) -> str:
    """A safe name to show: no folders, no unusual characters, not too long."""
    base = re.split(r"[\\/]", name)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    stem = " ".join(_NOT_IN_A_NAME.sub(" ", stem).split()).strip(" .") or "document"
    return f"{stem[: MAX_NAME_CHARS - 4]}.{file_type}"


async def documents_of(db: AsyncSession, customer: Customer, limit: int | None = None) -> list[MedicalDocument]:
    """The customer's medical history, newest first."""
    query = (
        select(MedicalDocument)
        .where(MedicalDocument.customer_id == customer.id)
        .order_by(MedicalDocument.created_at.desc(), MedicalDocument.id)
    )
    if limit is not None:
        query = query.limit(limit)
    return list((await db.scalars(query)).all())


async def own_document(db: AsyncSession, customer: Customer, document_id: uuid.UUID) -> MedicalDocument | None:
    """The document, only if it belongs to this customer."""
    return await db.scalar(
        select(MedicalDocument).where(
            MedicalDocument.id == document_id, MedicalDocument.customer_id == customer.id
        )
    )


async def _notify_coach(db: AsyncSession, customer: Customer, message: str) -> None:
    if customer.coach_id is None:
        return
    coach_user_id = await db.scalar(select(Coach.user_id).where(Coach.id == customer.coach_id))
    db.add(Notification(user_id=coach_user_id, customer_id=customer.id, kind="health", message=message))


async def add_document(
    db: AsyncSession, user: User, customer: Customer, name: str, content: bytes, source: str
) -> MedicalDocument:
    """Reads and analyses an uploaded file and adds it to the customer's medical history.
    Raises DocumentError, with a message for the customer, when the file cannot be used."""
    file_type = file_type_of(content)
    if file_type is None:
        raise DocumentError("Only PDF, PNG and JPG files can be uploaded.", 415)
    held = await db.scalar(
        select(func.count()).select_from(MedicalDocument).where(MedicalDocument.customer_id == customer.id)
    )
    if (held or 0) >= params.documents.max_per_customer:
        raise DocumentError(
            f"You can keep up to {params.documents.max_per_customer} medical documents. "
            "Delete one you no longer need first.",
            409,
        )

    file_name = clean_name(name, file_type)
    names = (user.first_name, user.last_name, user.full_name)
    result, pages = await analysis.read_and_analyse(file_name, content, file_type, names)
    document = MedicalDocument(
        customer_id=customer.id,
        file_name=file_name,
        file_type=file_type,
        size_bytes=len(content),
        pages=pages,
        source=source,
        analysis=result,
    )
    db.add(document)
    # The coach is told that there is something new, not what it says.
    await _notify_coach(
        db, customer, f"{user.full_name} added a medical document ({result['document_type']}) to their history."
    )
    await db.commit()
    return document


async def delete_document(db: AsyncSession, user: User, customer: Customer, document: MedicalDocument) -> None:
    await db.delete(document)
    await _notify_coach(
        db,
        customer,
        f"{user.full_name} removed a medical document ({document.analysis['document_type']}) from their history.",
    )
    await db.commit()


# --- For plan generation ---


def _lines(label: str, items: list[str]) -> list[str]:
    return [f"  {label}: {'; '.join(items)}"] if items else []


def plan_text(documents: list[MedicalDocument], plan_type: str) -> str:
    """The medical history as the plan writer sees it: what each document is, what it states
    and the precautions for this kind of plan. No test values beyond the summary's."""
    precautions = "exercise_precautions" if plan_type == "workout" else "diet_precautions"
    label = "Training precautions" if plan_type == "workout" else "Eating precautions"
    lines: list[str] = []
    for document in documents[: params.documents.used_in_plans]:
        record = document.analysis
        dated = f", dated {record['report_date']}" if record.get("report_date") else ""
        lines.append(f"- {record['document_type']}{dated}: {record['summary']}")
        lines += _lines("Conditions stated", record.get("conditions", []))
        lines += _lines("Doctor's advice", record.get("doctor_advice", []))
        lines += _lines(label, record.get(precautions, []))
    return "\n".join(lines)
