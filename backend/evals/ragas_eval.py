"""RAGAS metrics: context precision and recall for retrieval, faithfulness for plan reasons.

The only module that imports `ragas`, a development-only package
(`pip install -r requirements-ai-dev.txt`). RAGAS asks a judge model many small questions,
so it runs a few at a time to stay inside free-tier rate limits.
"""

import math
from typing import Any

from app.ai.params import params
from evals.records import PlanRow, RetrievalRow

# Seconds one RAGAS question may take, and how often it is retried after a rate limit.
TIMEOUT_SECONDS, MAX_RETRIES, MAX_WAIT_SECONDS = 120, 6, 60


class RagasUnavailable(RuntimeError):
    """RAGAS is not installed or could not run. Its scores are reported as not measured."""


def _evaluate(samples: list[dict], names: tuple[str, ...], llm: Any) -> list[dict[str, float | None]]:
    """One score per named metric for each sample; None where RAGAS could not score it."""
    from ragas import EvaluationDataset, RunConfig, evaluate
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall

    available = {
        "context_precision": LLMContextPrecisionWithReference,
        "context_recall": LLMContextRecall,
        "faithfulness": Faithfulness,
    }
    metrics = {name: available[name]() for name in names}
    result = evaluate(
        EvaluationDataset.from_list(samples),
        metrics=list(metrics.values()),
        llm=llm,
        run_config=RunConfig(
            timeout=TIMEOUT_SECONDS,
            max_retries=MAX_RETRIES,
            max_wait=MAX_WAIT_SECONDS,
            max_workers=params.evals.ragas_workers,
        ),
        raise_exceptions=False,  # one question that cannot be scored must not stop the run
        show_progress=False,
    )
    scores = []
    for record in result.to_pandas().to_dict("records"):
        row = {}
        for name, metric in metrics.items():
            value = record.get(metric.name)
            usable = isinstance(value, (int, float)) and not math.isnan(value)
            row[name] = round(float(value), 3) if usable else None
        scores.append(row)
    return scores


def _run(samples: list[dict], names: tuple[str, ...], llm: Any) -> list[dict[str, float | None]]:
    try:
        return _evaluate(samples, names, llm)
    except ImportError as exc:
        raise RagasUnavailable(
            "RAGAS is not installed. Run: pip install -r requirements-ai-dev.txt"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - reported by the runner; other scores still count
        raise RagasUnavailable(f"RAGAS could not run ({type(exc).__name__}: {exc})"[:300]) from exc


def score_retrieval(rows: list[RetrievalRow], llm: Any) -> None:
    """Sets `context_precision` and `context_recall` on each row that has no score yet."""
    pending = [r for r in rows if not r.error and r.context_recall is None]
    # A search that found nothing is the worst possible result, not a missing one.
    for row in pending:
        if not row.contexts:
            row.context_precision = row.context_recall = 0.0
    pending = [r for r in pending if r.contexts]
    if not pending:
        return

    samples = [
        {"user_input": r.question, "retrieved_contexts": r.contexts, "reference": r.reference}
        for r in pending
    ]
    scored = _run(samples, ("context_precision", "context_recall"), llm)
    for row, scores in zip(pending, scored, strict=True):
        row.context_precision = scores["context_precision"]
        row.context_recall = scores["context_recall"]


def score_faithfulness(rows: list[PlanRow], llm: Any) -> None:
    """Sets `faithfulness` on each AI draft that has no score yet: the share of the claims in
    the plan's reasons that the handbook sections and the given facts support."""
    pending = [r for r in rows if r.generator == "ai" and r.reasons and r.faithfulness is None]
    if not pending:
        return

    samples = [
        {
            "user_input": f"Draft a {r.plan_type} plan for this person and explain each choice.",
            "response": r.reasons,
            "retrieved_contexts": r.evidence,
        }
        for r in pending
    ]
    for row, scores in zip(pending, _run(samples, ("faithfulness",), llm), strict=True):
        row.faithfulness = scores["faithfulness"]
