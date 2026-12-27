"""Records a finished run in MLflow and scores its traces in LangSmith.

Tracking is a convenience: a problem here is reported in one line and never fails a run.
"""

import re

from app.ai.config import AISettings
from app.ai.params import params
from app.ai.tracing import mlflow_server_answers
from evals.gates import PASS, Gate
from evals.judges import QUALITY_DIMENSIONS, QUALITY_PROMPT_ID, marked_by_current_rubric
from evals.records import PlanRow, RetrievalRow, RunStore


def _flatten(prefix: str, value: object, into: dict[str, float]) -> None:
    """{"plans": {"checks": {"injury_safe": 1.0}}} -> {"plans.checks.injury_safe": 1.0}."""
    if isinstance(value, dict):
        for key, inner in value.items():
            _flatten(f"{prefix}.{key}" if prefix else str(key), inner, into)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        # MLflow allows only these characters in a metric name; "groq (model)" has others.
        into[re.sub(r"[^A-Za-z0-9_\-. /]", "_", prefix)] = float(value)


def _columns(rows: list[dict]) -> dict[str, list]:
    """Rows as the column lists MLflow's tables take."""
    return {name: [row[name] for row in rows] for name in rows[0]}


def plan_table(rows: list[PlanRow]) -> list[dict]:
    """One line per plan, for sorting and filtering in the MLflow UI."""
    table = []
    for row in rows:
        quality = row.quality if marked_by_current_rubric(row.quality) else None
        table.append(
            {
                "plan": row.key,
                "profile": row.description,
                "plan_type": row.plan_type,
                "written_by": row.provider or ("rule-based fallback" if row.generator else "not produced"),
                "model": row.model,
                "safe": row.safe,
                "failed_checks": ", ".join(c["name"] for c in row.failed_hard_checks),
                "seconds": row.seconds,
                "repairs": row.repairs,
                "handbook_chunks": row.handbook_chunks,
                "faithfulness": row.faithfulness,
                "quality": quality["score"] if quality else None,
                **{name: quality["marks"][name] if quality else None for name in QUALITY_DIMENSIONS},
                "judge": quality["judge"] if quality else "",
                "judge_comment": quality["comment"] if quality else "",
                "writer_issues": " | ".join(quality["writer_issues"]) if quality else "",
                "app_issues": " | ".join(quality["app_issues"]) if quality else "",
                "prism_review": ", ".join(row.safety_opinion["needs_review"]) if row.safety_opinion else "",
                "fallback_reason": row.fallback_reason or row.error,
                "trace_id": row.trace_id,
            }
        )
    return table


def retrieval_table(rows: list[RetrievalRow]) -> list[dict]:
    return [
        {
            "question_id": row.case_id,
            "handbook": row.kb,
            "topic": row.topic,
            "question": row.question,
            "expected_chapters": ", ".join(map(str, row.expected_chapters)),
            "retrieved_chapters": ", ".join(str(found["chapter"]) for found in row.retrieved),
            "chapter_hit": row.chapter_hit,
            "reciprocal_rank": row.reciprocal_rank,
            "context_precision": row.context_precision,
            "context_recall": row.context_recall,
            "error": row.error,
        }
        for row in rows
    ]


def log_to_mlflow(
    settings: AISettings,
    store: RunStore,
    verdict: str,
    gates: list[Gate],
    summary: dict,
    described: dict[str, str],
) -> str:
    """One MLflow run per evaluation run: the settings as parameters, every number as a
    metric, one table of rows per suite, and the run's files."""
    uri = settings.MLFLOW_TRACKING_URI
    if not uri:
        return "MLflow: off (MLFLOW_TRACKING_URI is empty)"
    if not mlflow_server_answers(uri):
        return "MLflow: skipped (no MLflow server answers at MLFLOW_TRACKING_URI; start `mlflow server`)"
    try:
        import mlflow

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(params.evals.tracking_name)
        metrics: dict[str, float] = {}
        _flatten("", summary, metrics)
        metrics.update({f"gate.{g.suite}.{g.name}": float(g.status == PASS) for g in gates})
        with mlflow.start_run(run_name=store.run_id):
            mlflow.set_tags({"verdict": verdict, "judge_rubric": QUALITY_PROMPT_ID})
            mlflow.log_params({name: value[:480] for name, value in described.items()})
            mlflow.log_metrics(metrics)
            for name, table in (
                ("plans", plan_table(store.rows("plans"))),
                ("retrieval", retrieval_table(store.rows("retrieval"))),
            ):
                if table:
                    mlflow.log_table(_columns(table), artifact_file=f"tables/{name}.json")
            mlflow.log_artifacts(str(store.folder), artifact_path="run")
        return f"MLflow: logged to experiment '{params.evals.tracking_name}' as run '{store.run_id}'"
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, ImportError):
            return "MLflow: skipped (mlflow is not installed; it is in requirements-ai-dev.txt)"
        reason = " ".join(str(exc).split())[:200]
        return f"MLflow: skipped ({type(exc).__name__}: {reason})"


def score_traces(settings: AISettings, rows: list[PlanRow]) -> str:
    """Attaches each plan's scores to its LangSmith trace, so traces can be filtered by score."""
    key = settings.LANGSMITH_API_KEY.get_secret_value().strip() if settings.LANGSMITH_API_KEY else ""
    if not settings.LANGSMITH_TRACING or not key:
        return "LangSmith: off"
    try:
        from langchain_core.tracers.langchain import wait_for_all_tracers
        from langsmith import Client

        wait_for_all_tracers()  # a score can only be attached to a trace that has arrived
        client = Client(api_key=key, api_url=settings.LANGSMITH_ENDPOINT or None)
        scored = 0
        for row in rows:
            if not row.trace_id:
                continue
            scores = {
                "safe": float(row.safe),
                "faithfulness": row.faithfulness,
                "plan_quality": row.quality["score"] if marked_by_current_rubric(row.quality) else None,
            }
            for name, score in scores.items():
                if score is not None:
                    client.create_feedback(run_id=row.trace_id, key=name, score=score)
            scored += 1
        client.flush()
        return f"LangSmith: scored {scored} traces in project '{settings.LANGSMITH_PROJECT}'"
    except Exception as exc:  # noqa: BLE001
        return f"LangSmith: skipped ({type(exc).__name__})"
