"""The assistant's tools for a customer's medical history: the analyses of the medical
documents they uploaded.

What reaches an AI provider is the stored analysis: the kind of document, a summary, the
findings, the conditions the document states, medicines and advice as written, and
precautions. The uploaded file and its text are not kept, so they cannot be sent.
"""

from pydantic import BaseModel, Field

from app.ai.chat import lookups
from app.ai.chat.scope import ChatScope, ChatTool, make_tool
from app.db.models import Customer
from app.services import medical_history

# The newest documents a coach is shown in full for one customer.
DOCUMENTS_FOR_COACH = 5
_NOT_FOUND = (
    "No medical document has that reference. It may have been deleted. "
    "Use get_my_medical_history to see what is there."
)


class _DocumentChoice(BaseModel):
    reference: str = Field(
        description="The document's reference, such as 3fa85f64", min_length=6, max_length=40
    )


def medical_tools(scope: ChatScope, customer: Customer) -> list[ChatTool]:
    """For every customer, with or without a coach."""
    db = scope.db

    async def my_medical_history() -> str:
        return lookups.medical_history_text(await medical_history.documents_of(db, customer))

    async def read_medical_document(reference: str) -> str:
        wanted = reference.strip().lstrip("#").replace("-", "").lower()
        documents = await medical_history.documents_of(db, customer) if len(wanted) >= 6 else []
        matches = [document for document in documents if document.id.hex.startswith(wanted)]
        return lookups.medical_document_text(matches[0]) if len(matches) == 1 else _NOT_FOUND

    return [
        make_tool(
            "get_my_medical_history",
            "The customer's medical history: each medical document they uploaded, with its "
            "reference, what kind it is, a summary, the conditions it states and the precautions "
            "for training and eating.",
            "Reading your medical history",
            my_medical_history,
        ),
        make_tool(
            "read_medical_document",
            "One medical document in full: every test result or finding with its reference range, "
            "the conditions it states, the medicines and the doctor's advice as written on it.",
            "Reading your medical document",
            read_medical_document,
            _DocumentChoice,
        ),
    ]


async def customer_medical_history_text(scope: ChatScope, customer: Customer) -> str:
    """A selected customer's medical history, for their coach."""
    documents = await medical_history.documents_of(scope.db, customer, DOCUMENTS_FOR_COACH)
    if not documents:
        return "This customer has not uploaded any medical documents."
    return "\n\n".join(lookups.medical_document_text(document) for document in documents)
