"""Finds the handbook sections that are relevant to a plan."""

import asyncio

from langchain_core.documents import Document
from langsmith import traceable

from app.ai.config import AISettings
from app.ai.params import RetrievalParams, params
from app.rag.embeddings import Embedder, build_embedder
from app.rag.review import APPROVED
from app.rag.store import Match, VectorStore, build_store


class HandbookRetriever:
    """Runs several short searches and merges the results, best match first."""

    def __init__(
        self,
        embedder: Embedder,
        store: VectorStore,
        settings: AISettings,
        retrieval: RetrievalParams = params.retrieval,
    ) -> None:
        self._embedder = embedder
        self._store = store
        self._settings = settings
        self._retrieval = retrieval

    def _where(self) -> dict | None:
        # Draft chapters are invisible to plans until a coach has approved them.
        if self._settings.KB_REQUIRE_APPROVED:
            return {"review_status": {"$eq": APPROVED}}
        return None

    def _search(self, kb: str, queries: list[str]) -> list[Document]:
        namespace = self._settings.namespace(kb)
        best: dict[str, Match] = {}
        for query in queries:
            vector = self._embedder.embed_query(query)
            for match in self._store.query(namespace, vector, self._retrieval.top_k, self._where()):
                if match.id not in best or match.score > best[match.id].score:
                    best[match.id] = match
        ranked = sorted(best.values(), key=lambda m: m.score, reverse=True)
        return [
            Document(
                page_content=m.metadata.get("text", ""),
                metadata={
                    "id": m.id,
                    "kb": m.metadata.get("kb", kb),
                    "chapter": m.metadata.get("chapter"),
                    "heading": m.metadata.get("heading", ""),
                    "review_status": m.metadata.get("review_status", ""),
                    "score": round(m.score, 4),
                },
            )
            for m in ranked[: self._retrieval.max_chunks]
        ]

    @traceable(run_type="retriever", name="handbook_search")
    async def retrieve(self, kb: str, queries: list[str]) -> list[Document]:
        # The Google and Pinecone clients are blocking, so they run off the event loop.
        return await asyncio.to_thread(self._search, kb, queries)


def build_retriever(settings: AISettings) -> HandbookRetriever | None:
    """None when the Google or Pinecone key is missing; plans are then drafted without guidance."""
    embedder, store = build_embedder(settings, max_retries=0), build_store(settings)
    if embedder is None or store is None:
        return None
    return HandbookRetriever(embedder, store, settings)
