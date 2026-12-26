import json
from pathlib import Path

import httpx
import pytest

from app.ai.config import AISettings
from app.ai.params import params
from app.rag import ingest
from app.rag.chunker import Chunk, chunk_chapter, parse_tags
from app.rag.embeddings import EmbeddingError, GoogleEmbedder
from app.rag.loader import KBS, load_chapter, parse_front_matter
from app.rag.retriever import HandbookRetriever
from app.rag.review import APPROVED, DRAFT, approve, load_approvals, review_status
from app.rag.store import Match, PineconeError, PineconeStore
from app.rag.validate import validate_kb
from tests.ai.fakes import HttpError

CHAPTER = """---
kb: workout
chapter: 9
title: "Exercise library: lower body"
summary: One entry per exercise.
---

# Chapter 9: Exercise library

This library lists the lower body exercises the app can use, one entry for each exercise.

## Squats

### Goblet squat

Tags: location=gym, topic=lower body, colour=blue

- **What it is:** a squat holding one weight at the chest, a good first loaded squat.
- **Loads:** the knee and the hip.

### Bodyweight squat

Tags: location=home

- **What it is:** the same squat with no weight, used at home and as a warm-up for all.
"""


def _chapter(tmp_path: Path, text: str = CHAPTER):
    folder = tmp_path / "workout"
    folder.mkdir(exist_ok=True)
    path = folder / "09-exercise-library.md"
    path.write_text(text, encoding="utf-8")
    return load_chapter(path)


def _settings(**overrides) -> AISettings:
    return AISettings(_env_file=None, **overrides)


# --- Loading and chunking ---


def test_front_matter_is_parsed_and_quotes_are_removed() -> None:
    fields, body = parse_front_matter(CHAPTER)
    assert fields["title"] == "Exercise library: lower body" and fields["chapter"] == "9"
    assert body.lstrip().startswith("# Chapter 9")


def test_each_block_becomes_one_chunk_with_its_heading_path_and_tags(tmp_path: Path) -> None:
    chunks = chunk_chapter(_chapter(tmp_path))

    assert [c.heading for c in chunks] == [
        "Exercise library: lower body",
        "Exercise library: lower body > Squats > Goblet squat",
        "Exercise library: lower body > Squats > Bodyweight squat",
    ]
    goblet = chunks[1]
    assert goblet.tags == ["location=gym", "topic=lower body"]  # unknown keys are dropped
    assert goblet.text.startswith(goblet.heading) and "Tags:" not in goblet.text
    assert goblet.metadata(APPROVED)["review_status"] == APPROVED
    assert len({c.id for c in chunks}) == 3 and all(c.id.startswith("workout-09-") for c in chunks)


def test_chunk_id_changes_only_when_its_text_changes(tmp_path: Path) -> None:
    before = chunk_chapter(_chapter(tmp_path))
    after = chunk_chapter(_chapter(tmp_path, CHAPTER.replace("no weight", "no added weight")))

    assert [c.id for c in before[:2]] == [c.id for c in after[:2]]
    assert before[2].id != after[2].id


def test_long_block_is_split_at_paragraph_breaks(tmp_path: Path) -> None:
    paragraph = " ".join(["word"] * 150)
    text = CHAPTER + "\n## Long section\n\n" + "\n\n".join([paragraph] * 4) + "\n"
    parts = [c for c in chunk_chapter(_chapter(tmp_path, text)) if "Long section" in c.heading]

    assert len(parts) == 2 and all(len(p.text.split()) < 420 for p in parts)


def test_tags_line_must_use_known_keys() -> None:
    assert parse_tags("Tags: goal=lose_fat, level=beginner") == ["goal=lose_fat", "level=beginner"]
    assert parse_tags("Tags are useful") == []


# --- Coach approval ---


def test_editing_a_chapter_cancels_its_approval(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    assert review_status(chapter, load_approvals(tmp_path)) == DRAFT

    approve([chapter], "Coach Maria", tmp_path)
    record = load_approvals(tmp_path)["workout/09-exercise-library.md"]
    assert record["approved_by"] == "Coach Maria"
    assert review_status(chapter, load_approvals(tmp_path)) == APPROVED

    edited = _chapter(tmp_path, CHAPTER.replace("a good first", "a risky first"))
    assert review_status(edited, load_approvals(tmp_path)) == DRAFT


# --- Retrieval ---


class FakeEmbedder:
    def __init__(self) -> None:
        self.documents: list[str] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.documents += texts
        return [[float(len(t))] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text))]


class FakeStore:
    def __init__(self) -> None:
        self.vectors: dict[str, dict] = {}
        self.filters: list[dict | None] = []
        self.results: dict[float, list[Match]] = {}

    def existing_ids(self, namespace: str) -> set[str]:
        return set(self.vectors)

    def fetch_metadata(self, namespace: str, ids: list[str]) -> dict[str, dict]:
        return {i: self.vectors[i]["metadata"] for i in ids}

    def upsert(self, namespace: str, vectors: list[dict]) -> None:
        self.vectors.update({v["id"]: v for v in vectors})

    def update_metadata(self, namespace: str, vector_id: str, metadata: dict) -> None:
        self.vectors[vector_id]["metadata"].update(metadata)

    def delete(self, namespace: str, ids: list[str]) -> None:
        for vector_id in ids:
            del self.vectors[vector_id]

    def query(self, namespace: str, vector: list[float], top_k: int, where: dict | None) -> list[Match]:
        self.filters.append(where)
        return self.results.get(vector[0], [])[:top_k]


def _match(match_id: str, score: float) -> Match:
    return Match(match_id, score, {"text": f"text of {match_id}", "heading": match_id, "chapter": 1})


async def test_only_approved_sections_are_searched_and_results_are_merged() -> None:
    store = FakeStore()
    store.results = {3.0: [_match("a", 0.5), _match("b", 0.4)], 5.0: [_match("a", 0.9), _match("c", 0.7)]}
    limits = params.retrieval.model_copy(update={"max_chunks": 2})
    retriever = HandbookRetriever(FakeEmbedder(), store, _settings(), limits)
    found = await retriever.retrieve("workout", ["abc", "abcde"])

    assert store.filters == [{"review_status": {"$eq": "approved"}}] * 2
    assert [(d.metadata["id"], d.metadata["score"]) for d in found] == [("a", 0.9), ("c", 0.7)]
    assert found[0].page_content == "text of a"


async def test_drafts_are_searchable_only_when_the_rule_is_switched_off() -> None:
    store = FakeStore()
    await HandbookRetriever(FakeEmbedder(), store, _settings(KB_REQUIRE_APPROVED=False)).retrieve("diet", ["q"])
    assert store.filters == [None]


# --- Pinecone over HTTPS ---


def _pinecone(handler) -> PineconeStore:
    return PineconeStore("pc-key", "drona-kb", 768, httpx.Client(transport=httpx.MockTransport(handler)))


def test_pinecone_store_finds_the_index_host_and_parses_matches() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.pinecone.io":
            return httpx.Response(200, json={"host": "kb.pinecone.test", "status": {"ready": True}})
        if request.url.path == "/vectors/list":
            first = "paginationToken" not in request.url.params
            page = {"vectors": [{"id": "a"}], "pagination": {"next": "t2"}} if first else {"vectors": [{"id": "b"}]}
            return httpx.Response(200, json=page)
        return httpx.Response(200, json={"matches": [{"id": "a", "score": 0.8, "metadata": {"text": "hello"}}]})

    store = _pinecone(handler)
    matches = store.query("dev-workout-v1", [0.1, 0.2], 3, {"review_status": {"$eq": "approved"}})

    assert matches == [Match("a", 0.8, {"text": "hello"})]
    assert store.existing_ids("dev-workout-v1") == {"a", "b"}
    query = next(r for r in seen if r.url.path == "/query")
    assert query.url.host == "kb.pinecone.test" and query.headers["Api-Key"] == "pc-key"
    assert json.loads(query.content) == {
        "namespace": "dev-workout-v1",
        "vector": [0.1, 0.2],
        "topK": 3,
        "includeMetadata": True,
        "filter": {"review_status": {"$eq": "approved"}},
    }
    assert sum(r.url.host == "api.pinecone.io" for r in seen) == 1  # the host is looked up once


def test_pinecone_errors_carry_the_status_and_a_missing_index_is_reported() -> None:
    missing = _pinecone(lambda request: httpx.Response(404, json={"error": "not found"}))
    assert missing.index_exists() is False

    denied = _pinecone(lambda request: httpx.Response(401, text="bad key"))
    with pytest.raises(PineconeError) as error:
        denied.query("ns", [0.1], 1, None)
    assert error.value.status_code == 401
    with pytest.raises(RuntimeError, match="Create it in the Pinecone console"):
        missing.ensure_index()


# --- Ingestion ---


def _chunk(chunk_id: str) -> Chunk:
    return Chunk(chunk_id, "workout", 1, "Title", f"Title > {chunk_id}", f"text {chunk_id}")


def test_ingestion_embeds_only_new_chunks_and_tracks_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    embedder, store, settings = FakeEmbedder(), FakeStore(), _settings()
    prepared = [(_chunk("one"), DRAFT), (_chunk("two"), DRAFT)]
    monkeypatch.setattr(ingest, "prepare", lambda kb: prepared)

    first = ingest.ingest_kb("workout", settings, embedder, store)
    assert (first.chunks, first.embedded, first.approved) == (2, 2, 0)
    assert first.namespace == "dev-workout-v1"
    assert store.vectors["one"]["metadata"]["review_status"] == DRAFT

    again = ingest.ingest_kb("workout", settings, embedder, store)
    assert (again.embedded, again.metadata_updates, again.deleted) == (0, 0, 0)
    assert len(embedder.documents) == 2  # nothing was embedded twice

    # The coach approves chapter "one", and chunk "two" is removed from the handbook.
    prepared[:] = [(_chunk("one"), APPROVED)]
    third = ingest.ingest_kb("workout", settings, embedder, store)
    assert (third.embedded, third.metadata_updates, third.deleted) == (0, 1, 1)
    assert store.vectors["one"]["metadata"]["review_status"] == APPROVED and "two" not in store.vectors


def test_embedding_waits_and_retries_when_rate_limited() -> None:
    class Client:
        calls = 0

        def embed_documents(self, texts, **_):
            Client.calls += 1
            if Client.calls == 1:
                raise HttpError(429)
            return [[1.0] for _ in texts]

    waits: list[float] = []
    vectors = GoogleEmbedder(Client(), 768, sleep=waits.append).embed_documents(["a", "b"])

    assert vectors == [[1.0], [1.0]] and waits == [35.0]  # limits are per minute


class _Failing:
    """An embedding client that fails with the given message a set number of times."""

    def __init__(self, message: str, failures: int = 99) -> None:
        self.message, self.failures, self.calls = message, failures, 0

    def embed_documents(self, texts, **_):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("Error embedding content") from ValueError(self.message)
        return [[1.0] for _ in texts]


def test_embedding_waits_as_long_as_google_asks_and_says_why(caplog: pytest.LogCaptureFixture) -> None:
    client = _Failing("429 RESOURCE_EXHAUSTED. Quota exceeded for sk-google-key. Please retry in 41.5s.", 1)
    waits: list[float] = []
    embedder = GoogleEmbedder(client, 768, sleep=waits.append, secrets=["sk-google-key"])

    assert embedder.embed_documents(["a"]) == [[1.0]]
    assert waits == [43.5]
    assert "rate limit was reached" in caplog.text and "RESOURCE_EXHAUSTED" in caplog.text
    assert "sk-google-key" not in caplog.text


def test_embedding_stops_at_once_when_the_daily_limit_is_used_up() -> None:
    client = _Failing("429 RESOURCE_EXHAUSTED quota metric EmbedContentRequestsPerDayPerProject")
    waits: list[float] = []
    with pytest.raises(EmbeddingError, match="daily free limit"):
        GoogleEmbedder(client, 768, sleep=waits.append).embed_documents(["a"])

    assert client.calls == 1 and waits == []


def test_embedding_gives_up_with_the_reason_after_repeated_failures() -> None:
    client = _Failing("SSL: CERTIFICATE_VERIFY_FAILED")
    with pytest.raises(EmbeddingError, match="CERTIFICATE_VERIFY_FAILED"):
        GoogleEmbedder(client, 768, sleep=lambda _: None, max_retries=2).embed_documents(["a"])

    assert client.calls == 3


def test_interrupted_ingestion_keeps_its_progress_and_resumes(monkeypatch: pytest.MonkeyPatch) -> None:
    class FlakyEmbedder(FakeEmbedder):
        fail_on_call = 2

        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            self.calls = getattr(self, "calls", 0) + 1
            if self.calls == self.fail_on_call:
                raise EmbeddingError("Google's rate limit was reached")
            return super().embed_documents(texts)

    embedder, store, settings = FlakyEmbedder(), FakeStore(), _settings()
    prepared = [(_chunk(f"c{i:02d}"), DRAFT) for i in range(45)]
    monkeypatch.setattr(ingest, "prepare", lambda kb: prepared)
    progress: list[tuple[int, int]] = []

    with pytest.raises(EmbeddingError):
        ingest.ingest_kb("workout", settings, embedder, store, on_progress=lambda *p: progress.append(p))
    assert len(store.vectors) == 20 and progress == [(20, 45)]  # the first batch was saved

    embedder.fail_on_call = -1
    result = ingest.ingest_kb("workout", settings, embedder, store)
    assert result.embedded == 25 and len(store.vectors) == 45
    assert len(embedder.documents) == 45  # nothing was embedded twice


# --- The handbooks in data/knowledge ---


@pytest.mark.parametrize("kb", KBS)
def test_handbooks_are_valid_and_cover_everything_the_app_can_use(kb: str) -> None:
    report = validate_kb(kb)
    assert report.errors == []
    assert report.chapters >= 10 and report.chunks > 100
