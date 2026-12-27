"""Sparse retrieval: BM25 keyword scoring over the handbook chunks, held in memory.

Dense search finds chunks that mean the same as the query. BM25 finds chunks that use the
same words, which matters for names: an exercise, a food, a medical condition.

The chunks are read from the Pinecone namespace the dense search uses (their text is stored
there as metadata), so both searches always cover the same chunks and no second index has to
be kept in step. The handbooks are small, a few megabytes of text, so this fits in memory.
"""

import math
import re
from collections import Counter

from app.ai.params import SparseParams
from app.rag.store import Match

_WORD = re.compile(r"[a-z0-9]+")


def tokenise(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class BM25Index:
    """Okapi BM25 over a fixed set of chunks."""

    def __init__(self, chunks: list[Match], sparse: SparseParams) -> None:
        self._chunks = chunks
        self._k1, self._b = sparse.k1, sparse.b
        self._lengths: list[int] = []
        # word -> [(position of the chunk, times the word occurs in it)]
        self._postings: dict[str, list[tuple[int, int]]] = {}
        for position, chunk in enumerate(chunks):
            words = tokenise(chunk.metadata.get("text", ""))
            self._lengths.append(len(words))
            for word, count in Counter(words).items():
                self._postings.setdefault(word, []).append((position, count))
        self._average_length = sum(self._lengths) / len(self._lengths) if self._lengths else 0.0

    def __len__(self) -> int:
        return len(self._chunks)

    def search(self, query: str, top_k: int) -> list[Match]:
        """The best-scoring chunks, best first. A chunk sharing no word with the query is left out."""
        scores: dict[int, float] = {}
        total = len(self._chunks)
        for word in dict.fromkeys(tokenise(query)):
            postings = self._postings.get(word)
            if not postings:
                continue
            # A word found in few chunks says more about a chunk than one found in most.
            rarity = math.log(1 + (total - len(postings) + 0.5) / (len(postings) + 0.5))
            for position, count in postings:
                length = 1 - self._b + self._b * self._lengths[position] / self._average_length
                scores[position] = scores.get(position, 0.0) + rarity * count * (self._k1 + 1) / (
                    count + self._k1 * length
                )
        best = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
        return [
            Match(self._chunks[position].id, score, self._chunks[position].metadata)
            for position, score in best
        ]