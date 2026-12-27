"""Development pipeline: validate -> chunk -> embed -> store -> verify.

    python -m app.rag.ingest --dry-run        # check and count, no network calls
    python -m app.rag.ingest                  # both handbooks
    python -m app.rag.ingest --kb workout

Safe to run again: only new or changed chunks are embedded, approval changes are written as
metadata, and chunks that no longer exist are deleted. Each batch is stored as soon as it is
embedded, so a run that stops partway (a rate limit, a lost connection) loses nothing: the
next run carries on from where it stopped.
"""

import argparse
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.ai.config import AISettings, ai_settings
from app.ai.params import params
from app.ai.tracing import mlflow_server_answers
from app.rag.chunker import Chunk, chunk_chapter
from app.rag.embeddings import Embedder, EmbeddingError, build_embedder
from app.rag.loader import KBS, load_chapters
from app.rag.review import APPROVED, load_approvals, review_status
from app.rag.store import PineconeStore, build_store
from app.rag.validate import validate_kb


@dataclass
class IngestResult:
    kb: str
    namespace: str
    chunks: int = 0
    approved: int = 0
    embedded: int = 0
    metadata_updates: int = 0
    deleted: int = 0
    seconds: float = 0.0


def prepare(kb: str) -> list[tuple[Chunk, str]]:
    """Every chunk of a handbook with its review status."""
    approvals = load_approvals()
    return [
        (chunk, review_status(chapter, approvals))
        for chapter in load_chapters(kb)
        for chunk in chunk_chapter(chapter)
    ]


def ingest_kb(
    kb: str,
    settings: AISettings,
    embedder: Embedder,
    store: PineconeStore,
    batch_delay_seconds: float = 0.0,
    on_progress: Callable[[int, int], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> IngestResult:
    started = time.monotonic()
    namespace = settings.namespace(kb)
    prepared = prepare(kb)
    result = IngestResult(
        kb=kb,
        namespace=namespace,
        chunks=len(prepared),
        approved=sum(status == APPROVED for _, status in prepared),
    )

    existing = store.existing_ids(namespace)
    new = [(chunk, status) for chunk, status in prepared if chunk.id not in existing]
    kept = [(chunk, status) for chunk, status in prepared if chunk.id in existing]

    # Embed and store one batch at a time, so progress survives a failure later in the run.
    batch_size = params.embeddings.batch_size
    for start in range(0, len(new), batch_size):
        batch = new[start : start + batch_size]
        vectors = embedder.embed_documents([chunk.text for chunk, _ in batch])
        store.upsert(
            namespace,
            [
                {"id": chunk.id, "values": vector, "metadata": chunk.metadata(status)}
                for (chunk, status), vector in zip(batch, vectors, strict=True)
            ],
        )
        result.embedded += len(batch)
        if on_progress:
            on_progress(result.embedded, len(new))
        if batch_delay_seconds and start + batch_size < len(new):
            sleep(batch_delay_seconds)

    # The chunk ID contains a hash of its text, so a kept chunk can only differ in approval.
    stored = store.fetch_metadata(namespace, [chunk.id for chunk, _ in kept])
    for chunk, status in kept:
        if stored.get(chunk.id, {}).get("review_status") != status:
            store.update_metadata(namespace, chunk.id, {"review_status": status})
            result.metadata_updates += 1

    stale = sorted(existing - {chunk.id for chunk, _ in prepared})
    if stale:
        store.delete(namespace, stale)
        result.deleted = len(stale)

    result.seconds = round(time.monotonic() - started, 1)
    return result


def _log_to_mlflow(result: IngestResult, settings: AISettings) -> None:
    """Records the run in the local MLflow server, if one is configured and installed."""
    if not settings.MLFLOW_TRACKING_URI:
        return
    if not mlflow_server_answers(settings.MLFLOW_TRACKING_URI):
        print("  (MLflow logging skipped: no MLflow server answers at MLFLOW_TRACKING_URI)")
        return
    try:
        import mlflow

        mlflow.set_tracking_uri(settings.MLFLOW_TRACKING_URI)
        mlflow.set_experiment("drona-ingest")
        with mlflow.start_run(run_name=f"ingest-{result.namespace}"):
            mlflow.log_params(
                {
                    "handbook": result.kb,
                    "namespace": result.namespace,
                    "embedding_model": params.embeddings.model,
                    "embedding_dimensions": params.embeddings.dimensions,
                    "chunking": "recursive character splitting",
                    "chunk_size_chars": params.knowledge_base.chunk_size_chars,
                    "chunk_overlap_chars": params.knowledge_base.chunk_overlap_chars,
                }
            )
            mlflow.log_metrics(
                {
                    "chunks": result.chunks,
                    "approved_chunks": result.approved,
                    "embedded": result.embedded,
                    "metadata_updates": result.metadata_updates,
                    "deleted": result.deleted,
                    "seconds": result.seconds,
                }
            )
    except Exception as exc:  # noqa: BLE001 - tracking must never fail an ingestion
        print(f"  (MLflow logging skipped: {type(exc).__name__})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Embed the handbooks into Pinecone")
    parser.add_argument("--kb", choices=KBS, help="one handbook; default is both")
    parser.add_argument("--dry-run", action="store_true", help="validate and count only")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds between embedding batches")
    args = parser.parse_args()
    kbs = [args.kb] if args.kb else list(KBS)

    for kb in kbs:
        report = validate_kb(kb)
        if not report.ok:
            for problem in report.errors:
                print(f"ERROR  {problem}")
            raise SystemExit(f"The {kb} handbook failed validation. Nothing was changed.")

    if args.dry_run:
        for kb in kbs:
            prepared = prepare(kb)
            approved = sum(status == APPROVED for _, status in prepared)
            print(f"{kb}: {len(prepared)} chunks, {approved} approved -> {ai_settings.namespace(kb)}")
        print("Dry run: nothing was embedded or stored.")
        return

    embedder = build_embedder(ai_settings)
    store = build_store(ai_settings)
    if embedder is None or store is None:
        raise SystemExit("Set GOOGLE_API_KEY and PINECONE_API_KEY in backend/.env first.")
    store.ensure_index()

    for kb in kbs:
        def show(done: int, total: int, kb: str = kb) -> None:
            print(f"  {kb}: {done} of {total} new chunks embedded and stored", flush=True)

        print(f"{kb}: checking what is already stored...", flush=True)
        try:
            result = ingest_kb(kb, ai_settings, embedder, store, args.delay, show)
        except EmbeddingError as error:
            raise SystemExit(
                f"\nStopped while embedding the {kb} handbook.\n{error}\n"
                "Everything embedded so far is stored. Run the same command again to carry on."
            ) from None
        print(
            f"{kb} -> {result.namespace}: {result.chunks} chunks ({result.approved} approved), "
            f"{result.embedded} embedded, {result.metadata_updates} approval updates, "
            f"{result.deleted} deleted, {result.seconds}s"
        )
        _log_to_mlflow(result, ai_settings)
        if result.approved < result.chunks and ai_settings.KB_REQUIRE_APPROVED:
            print(
                f"  Note: {result.chunks - result.approved} chunks are from chapters a coach has "
                "not approved. Plans ignore them until they are approved and this is run again."
            )


if __name__ == "__main__":
    main()
