"""Records a finished run in MLflow and scores its traces in LangSmith.

Tracking is a convenience: a problem here is reported in one line and never fails a run.
"""

from pathlib import Path

from app.ai.config import AISettings
from app.ai.params import params
from app.ai.tracing import mlflow_server_answers
from evals.gates import PASS, Gate
from evals.records import PlanRow


def _flatten(prefix: str, value: object, into: dict[str, float]) -> None:
    """{"plans": {"checks": {"injury_safe": 1.0}}} -> {"plans.checks.injury_safe": 1.0}."""
    if isinstance(value, dict):
        for key, inner in value.items():
            _flatten(f"{prefix}.{key}" if prefix else str(key), inner, into)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        into[prefix] = float(value)


def log_to_mlflow(
    settings: AISettings,
    run_id: str,
    verdict: str,
    gates: list[Gate],
    summary: dict,
    described: dict[str, str],
    folder: Path,
) -> str:
    """One MLflow run per evaluation run: settings, every metric, and the run's files."""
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
        with mlflow.start_run(run_name=run_id):
            mlflow.set_tag("verdict", verdict)
            mlflow.log_params({name: value[:480] for name, value in described.items()})
            mlflow.log_metrics(metrics)
            mlflow.log_artifacts(str(folder))
        return f"MLflow: logged to experiment '{params.evals.tracking_name}' as run '{run_id}'"
    except Exception as exc:  # noqa: BLE001
        return f"MLflow: skipped ({type(exc).__name__}). Is mlflow installed (requirements-ai-dev.txt)?"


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
                "plan_quality": row.quality["score"] if row.quality else None,
            }
            for name, score in scores.items():
                if score is not None:
                    client.create_feedback(run_id=row.trace_id, key=name, score=score)
            scored += 1
        client.flush()
        return f"LangSmith: scored {scored} traces in project '{settings.LANGSMITH_PROJECT}'"
    except Exception as exc:  # noqa: BLE001
        return f"LangSmith: skipped ({type(exc).__name__})"
