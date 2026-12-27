"""Finds the handbook chunks that are relevant to a plan or a question.

The search strategy is `retrieval.strategy` in params.yaml:
- dense:  the query is embedded and compared with the chunk embeddings in Pinecone;
- sparse: BM25 keyword scoring (`sparse.py`);
- hybrid: both, fused by reciprocal rank fusion or by weighted scores (`fusion.py`).
"""

import asyncio
import threading
import time

from langchain_core.documents import Document
from langsmith import traceable

from app.ai.config import AISettings
from app.ai.params import RetrievalParams, params
from app.rag.embeddings import Embedder, build_embedder
from app.rag.fusion import reciprocal_rank_fusion, weighted_fusion
from app.rag.review import APPROVED
from app.rag.sparse import BM25Index
from app.rag.store import Match, VectorStore, build_store

# The keyword index is rebuilt from Pinecone this often, so a chapter approved or ingested
# while the API is running is picked up without a restart.
SPARSE_INDEX_SECONDS = 600.0


class HandbookRetriever:
    """Runs several short searches and merges the results, best match first."""

    def __init__(
        self,
        embedder: Embedder | None,
        store: VectorStore,
        settings: AISettings,
        retrieval: RetrievalParams = params.retrieval,
    ) -> None:
        if embedder is None and retrieval.strategy != "sparse":
            raise ValueError(f"The {retrieval.strategy} strategy needs an embedder.")
        self._embedder = embedder
        self._store = store
        self._settings = settings
        self._retrieval = retrieval
        self._sparse: dict[str, tuple[float, BM25Index]] = {}
        self._sparse_lock = threading.Lock()

    @property
    def strategy(self) -> str:
        return self._retrieval.strategy

    def _where(self) -> dict | None:
        # Draft chapters are invisible to plans until a coach has approved them.
        if self._settings.KB_REQUIRE_APPROVED:
            return {"review_status": {"$eq": APPROVED}}
        return None

    def _dense(self, namespace: str, query: str, top_k: int) -> list[Match]:
        vector = self._embedder.embed_query(query)  # type: ignore[union-attr]
        return self._store.query(namespace, vector, top_k, self._where())

    def _keyword_index(self, namespace: str) -> BM25Index:
        """The BM25 index of a namespace, built from the chunks stored in Pinecone."""
        with self._sparse_lock:
            built = self._sparse.get(namespace)
            if built and time.monotonic() - built[0] < SPARSE_INDEX_SECONDS:
                return built[1]
            ids = sorted(self._store.existing_ids(namespace))
            stored = self._store.fetch_metadata(namespace, ids)
            approved_only = self._settings.KB_REQUIRE_APPROVED
            chunks = [
                Match(chunk_id, 0.0, stored[chunk_id])
                for chunk_id in ids
                if chunk_id in stored
                and (not approved_only or stored[chunk_id].get("review_status") == APPROVED)
            ]
            index = BM25Index(chunks, self._retrieval.sparse)
            self._sparse[namespace] = (time.monotonic(), index)
            return index

    def _ranked(self, namespace: str, query: str) -> list[Match]:
        """One query's results under the configured strategy, best first."""
        retrieval = self._retrieval
        if retrieval.strategy == "dense":
            return self._dense(namespace, query, retrieval.top_k)
        if retrieval.strategy == "sparse":
            return self._keyword_index(namespace).search(query, retrieval.top_k)
        hybrid = retrieval.hybrid
        dense = self._dense(namespace, query, hybrid.candidates)
        sparse = self._keyword_index(namespace).search(query, hybrid.candidates)
        if hybrid.fusion == "rrf":
            fused = reciprocal_rank_fusion([dense, sparse], hybrid.rrf_k)
        else:
            fused = weighted_fusion(dense, sparse, hybrid.dense_weight)
        return fused[: retrieval.top_k]

    def _search(self, kb: str, queries: list[str]) -> list[Document]:
        namespace = self._settings.namespace(kb)
        best: dict[str, Match] = {}
        for query in queries:
            for match in self._ranked(namespace, query):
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
    """None when a key the strategy needs is missing; plans are then drafted without guidance.
    Pinecone is always needed. Google is needed to embed the query, so not for sparse search."""
    embedder, store = build_embedder(settings, max_retries=0), build_store(settings)
    if store is None or (embedder is None and params.retrieval.strategy != "sparse"):
        return None
    return HandbookRetriever(embedder, store, settings)