"""Hybrid retrieval: turns the dense and the sparse result lists into one."""

from app.rag.store import Match


def reciprocal_rank_fusion(rankings: list[list[Match]], k: int) -> list[Match]:
    """A chunk scores 1 / (k + rank) in every list it appears in, and the scores are added.

    Only ranks are used, so it does not matter that cosine similarity and BM25 are on
    different scales. A chunk both searches found ranks above one only a single search found.
    """
    scores: dict[str, float] = {}
    found: dict[str, Match] = {}
    for ranking in rankings:
        for rank, match in enumerate(ranking, start=1):
            scores[match.id] = scores.get(match.id, 0.0) + 1 / (k + rank)
            found.setdefault(match.id, match)
    return _ranked(scores, found)


def weighted_fusion(dense: list[Match], sparse: list[Match], dense_weight: float) -> list[Match]:
    """Each list's scores are scaled to 0..1, then combined as
    `dense_weight` x dense + (1 - `dense_weight`) x sparse. A chunk missing from a list
    scores 0 in it."""
    scores: dict[str, float] = {}
    found: dict[str, Match] = {}
    for ranking, weight in ((dense, dense_weight), (sparse, 1 - dense_weight)):
        for match, scaled in zip(ranking, _scaled(ranking), strict=True):
            scores[match.id] = scores.get(match.id, 0.0) + weight * scaled
            found.setdefault(match.id, match)
    return _ranked(scores, found)


def _scaled(ranking: list[Match]) -> list[float]:
    """Scores stretched so the best is 1 and the worst is 0. A single result, or results
    that all score the same, count as 1."""
    if not ranking:
        return []
    low, high = min(m.score for m in ranking), max(m.score for m in ranking)
    if high == low:
        return [1.0] * len(ranking)
    return [(m.score - low) / (high - low) for m in ranking]


def _ranked(scores: dict[str, float], found: dict[str, Match]) -> list[Match]:
    order = sorted(scores, key=lambda match_id: -scores[match_id])
    return [Match(match_id, scores[match_id], found[match_id].metadata) for match_id in order]