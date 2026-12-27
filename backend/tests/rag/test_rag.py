import json
from pathlib import Path

import httpx
import pytest

from app.ai.config import AISettings
from app.ai.params import params
from app.rag import ingest
from app.rag.chunker import Chunk, chunk_chapter, parse_tags
from app.rag.fusion import reciprocal_rank_fusion, weighted_fusion
from app.rag.embeddings import EmbeddingError, GoogleEmbedder
from app.rag.loader import KBS, load_chapter, parse_front_matter
from app.rag.retriever import HandbookRetriever
from app.rag.review import APPROVED, DRAFT, approve, load_approvals, review_status
from app.rag.sparse import BM25Index, tokenise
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


def _sizes(size: int, overlap: int):
    return params.knowledge_base.model_copy(update={"chunk_size_chars": size, "chunk_overlap_chars": overlap})


def test_a_chapter_is_split_into_chunks_of_a_fixed_size_labelled_with_their_section(tmp_path: Path) -> None:
    chunks = chunk_chapter(_chapter(tmp_path), _sizes(200, 0))

    assert all(len(c.text) <= 200 for c in chunks) and len(chunks) >= 3
    assert "Tags:" not in "".join(c.text for c in chunks)  # labels are not content
    assert chunks[0].heading == "Exercise library: lower body" and chunks[0].tags == []
    goblet = next(c for c in chunks if "holding one weight" in c.text)
    assert goblet.heading == "Exercise library: lower body > Squats > Goblet squat"
    assert goblet.tags == ["location=gym", "topic=lower body"]  # unknown keys are dropped
    assert chunks[-1].heading.endswith("> Bodyweight squat") and chunks[-1].tags == ["location=home"]
    assert goblet.metadata(APPROVED)["review_status"] == APPROVED
    assert len({c.id for c in chunks}) == len(chunks) and all(c.id.startswith("workout-09-0") for c in chunks)


def test_chunk_id_changes_only_when_its_text_changes(tmp_path: Path) -> None:
    before = chunk_chapter(_chapter(tmp_path), _sizes(200, 0))
    after = chunk_chapter(_chapter(tmp_path, CHAPTER.replace("no weight", "no added weight")), _sizes(200, 0))

    assert [c.id for c in before[:-1]] == [c.id for c in after[:-1]]
    assert before[-1].id != after[-1].id


def test_text_is_cut_at_the_largest_break_that_fits_and_neighbours_overlap(tmp_path: Path) -> None:
    sentences = [f"Sentence number {n} is about training." for n in range(1, 13)]
    text = CHAPTER + "\n## Long section\n\n" + "\n\n".join(" ".join(sentences[i : i + 3]) for i in range(0, 12, 3)) + "\n"

    def sentence_chunks(overlap: int) -> list[str]:
        chunks = chunk_chapter(_chapter(tmp_path, text), _sizes(260, overlap))
        return [c.text for c in chunks if "Sentence number" in c.text]

    def shared(pairs: list[str]) -> list[bool]:
        """For each neighbouring pair, whether the second chunk opens with text from the first."""
        return [b[:30] in a for a, b in zip(pairs, pairs[1:])]

    # A paragraph of three sentences is about 115 characters. Chunks are cut between
    # paragraphs, never inside a sentence, because a blank line is the first break tried.
    separate = sentence_chunks(overlap=0)
    assert len(separate) >= 2 and not any(shared(separate))
    assert all(t.count("Sentence number") == t.count("is about training.") for t in separate)
    assert all(t.endswith("training.") for t in separate)

    # With an overlap, each chunk opens with the paragraph that ended the one before.
    overlapping = sentence_chunks(overlap=130)
    assert len(overlapping) > len(separate) and all(shared(overlapping))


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


# --- Sparse and hybrid retrieval ---

TEXTS = {
    "squat": "The goblet squat is a squat holding one weight at the chest. A squat loads the knee.",
    "plank": "The plank is a hold for the core. Keep a straight line from head to heel.",
    "knee": "With a knee injury, leave out deep knee bends such as the squat and the lunge.",
    "oats": "Rolled oats give slow carbohydrate at breakfast.",
}


def _stored(text: str, status: str = APPROVED) -> dict:
    return {"id": "", "values": [0.0], "metadata": {"text": text, "heading": "h", "chapter": 1, "review_status": status}}


def _keyword_store(**statuses: str) -> FakeStore:
    store = FakeStore()
    store.vectors = {name: _stored(text, statuses.get(name, APPROVED)) for name, text in TEXTS.items()}
    return store


def _strategy(name: str, **hybrid) -> object:
    return params.retrieval.model_copy(
        update={"strategy": name, "hybrid": params.retrieval.hybrid.model_copy(update=hybrid)}
    )


def test_bm25_ranks_by_shared_words_rarer_words_counting_for_more() -> None:
    chunks = [Match(name, 0.0, {"text": text}) for name, text in TEXTS.items()]
    index = BM25Index(chunks, params.retrieval.sparse)

    assert tokenise("Goblet-squat: 3 x 12!") == ["goblet", "squat", "3", "x", "12"]
    assert [m.id for m in index.search("goblet squat", 3)] == ["squat", "knee"]  # "goblet" is in one chunk only
    assert [m.id for m in index.search("knee injury", 1)] == ["knee"]
    assert index.search("deadlift", 3) == []  # no shared word, no result
    assert index.search("the", 2)[0].score < index.search("oats", 1)[0].score  # a common word says little


def test_reciprocal_rank_fusion_uses_ranks_and_rewards_agreement() -> None:
    dense = [Match("a", 0.91, {}), Match("b", 0.90, {}), Match("c", 0.10, {})]
    sparse = [Match("c", 14.0, {}), Match("b", 2.0, {})]
    fused = reciprocal_rank_fusion([dense, sparse], k=60)

    # b is second in both lists; a and c are first in one list only (c is also third in the other).
    assert [m.id for m in fused] == ["c", "b", "a"]
    assert fused[1].score == pytest.approx(2 / 62) and fused[2].score == pytest.approx(1 / 61)


def test_weighted_fusion_scales_each_list_then_applies_the_weight() -> None:
    dense = [Match("a", 0.9, {}), Match("b", 0.8, {}), Match("c", 0.5, {})]
    sparse = [Match("c", 12.0, {}), Match("b", 3.0, {})]

    balanced = weighted_fusion(dense, sparse, dense_weight=0.5)
    assert [(m.id, round(m.score, 3)) for m in balanced] == [("a", 0.5), ("c", 0.5), ("b", 0.375)]
    assert [m.id for m in weighted_fusion(dense, sparse, dense_weight=1.0)] == ["a", "b", "c"]  # dense only
    assert [m.id for m in weighted_fusion(dense, sparse, dense_weight=0.0)][0] == "c"  # sparse only
    assert weighted_fusion([Match("a", 0.3, {})], [], 0.7)[0].score == pytest.approx(0.7)  # one result counts as 1


async def test_sparse_search_reads_the_stored_chunks_once_and_needs_no_embedding() -> None:
    store = _keyword_store(plank=DRAFT)
    retriever = HandbookRetriever(None, store, _settings(), _strategy("sparse"))

    found = await retriever.retrieve("workout", ["goblet squat", "plank hold"])
    assert [d.metadata["id"] for d in found] == ["squat", "knee"]  # the plank chapter is not approved
    assert found[0].page_content == TEXTS["squat"] and store.filters == []  # Pinecone was not searched

    with pytest.raises(ValueError, match="needs an embedder"):
        HandbookRetriever(None, store, _settings(), _strategy("hybrid"))


@pytest.mark.parametrize(("fusion", "expected"), [("rrf", ["knee", "oats", "squat"]), ("weighted", ["oats", "knee", "squat"])])
async def test_hybrid_search_fuses_the_dense_and_the_sparse_results(fusion: str, expected: list[str]) -> None:
    store = _keyword_store()
    # The embedding of the 11-character query matches "oats" best, then "knee".
    store.results = {11.0: [Match("oats", 0.8, _stored(TEXTS["oats"])["metadata"]), Match("knee", 0.6, _stored(TEXTS["knee"])["metadata"])]}
    retriever = HandbookRetriever(FakeEmbedder(), store, _settings(), _strategy("hybrid", fusion=fusion, dense_weight=0.7))

    found = await retriever.retrieve("workout", ["knee squats"])
    # The keyword search finds "knee" then "squat" (both contain the word "knee").
    # Rank fusion puts "knee" first: it is the only chunk both searches found.
    # Weighted scores at 0.7 keep the dense search's first choice, "oats", on top.
    assert [d.metadata["id"] for d in found] == expected
    assert store.filters == [{"review_status": {"$eq": "approved"}}]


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
