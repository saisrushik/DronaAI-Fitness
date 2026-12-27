"""Retrieval suite: asks the handbooks each dataset question and measures what comes back."""

from app.ai.graphs.workflow import Retriever
from evals.dataset import RetrievalCase
from evals.records import RetrievalRow


async def search(case: RetrievalCase, retriever: Retriever) -> RetrievalRow:
    row = RetrievalRow(
        case_id=case.id,
        kb=case.kb,
        topic=case.topic,
        question=case.question,
        reference=case.reference,
        expected_chapters=case.expected_chapters,
    )
    try:
        documents = await retriever.retrieve(case.kb, [case.question])
    except Exception as exc:  # noqa: BLE001 - one failed search is recorded; the run goes on
        row.error = f"{type(exc).__name__}: {exc}"[:400]
        return row

    row.retrieved = [
        {
            "id": d.metadata.get("id", ""),
            "chapter": d.metadata.get("chapter"),
            "heading": d.metadata.get("heading", ""),
            "score": d.metadata.get("score"),
        }
        for d in documents
    ]
    row.contexts = [d.page_content for d in documents]
    # Results come best match first.
    relevant = [found["chapter"] in case.expected_chapters for found in row.retrieved]
    row.chapter_hit = any(relevant)
    row.chapter_precision = round(sum(relevant) / len(relevant), 3) if relevant else 0.0
    first = next((position for position, hit in enumerate(relevant, start=1) if hit), None)
    row.reciprocal_rank = round(1 / first, 3) if first else 0.0
    return row
