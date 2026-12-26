"""Tracing for every AI call: LangSmith everywhere, MLflow on the developer's computer.

Nothing here may break plan generation: a tracing problem is logged and ignored.
"""

import hashlib
import logging
import os
from urllib.parse import urlsplit

from app.ai.config import AISettings

logger = logging.getLogger(__name__)
_configured = False
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_PROXY_VARIABLES = ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def reach_local_server_directly(uri: str) -> None:
    """Adds a server on this computer to NO_PROXY when a proxy is set for the internet.

    A company proxy (HTTP_PROXY) cannot reach 127.0.0.1 on the developer's computer, so
    without this every call to the local MLflow server is answered by the proxy with an error.
    """
    host = urlsplit(uri).hostname or ""
    if host not in _LOCAL_HOSTS or not any(os.environ.get(name) for name in _PROXY_VARIABLES):
        return
    current = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    entries = [entry.strip() for entry in current.split(",") if entry.strip()]
    if host not in entries:
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = ",".join([*entries, host])


def configure_tracing(settings: AISettings) -> None:
    """Turns tracing on once. Safe to call on every request."""
    global _configured
    if _configured:
        return
    _configured = True

    langsmith_key = settings.LANGSMITH_API_KEY.get_secret_value() if settings.LANGSMITH_API_KEY else ""
    if settings.LANGSMITH_TRACING and langsmith_key.strip():
        # LangChain reads these from the process environment; `.env` values are not exported.
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = langsmith_key.strip()
        os.environ["LANGSMITH_PROJECT"] = settings.LANGSMITH_PROJECT
        if settings.LANGSMITH_ENDPOINT:
            os.environ["LANGSMITH_ENDPOINT"] = settings.LANGSMITH_ENDPOINT
    else:
        os.environ["LANGSMITH_TRACING"] = "false"

    if settings.MLFLOW_TRACKING_URI:
        try:
            import mlflow

            reach_local_server_directly(settings.MLFLOW_TRACKING_URI)
            mlflow.set_tracking_uri(settings.MLFLOW_TRACKING_URI)
            mlflow.set_experiment(settings.LANGSMITH_PROJECT)
            mlflow.langchain.autolog()
        except Exception as exc:  # noqa: BLE001
            logger.warning("MLflow tracing is off: %s", type(exc).__name__)


def customer_tag(customer_id: object) -> str:
    """A stable label for a customer in traces that cannot be turned back into their ID."""
    return hashlib.sha256(str(customer_id).encode()).hexdigest()[:16]
