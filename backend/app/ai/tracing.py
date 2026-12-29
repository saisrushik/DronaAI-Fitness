"""Tracing for every AI call: LangSmith everywhere, MLflow on the developer's computer.

Nothing here may break plan generation: a tracing problem is logged and ignored.
"""

import functools
import hashlib
import logging
import os
import urllib.request
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar
from urllib.parse import urlsplit

from langsmith import traceable
from langsmith import utils as langsmith_utils

from app.ai.config import AISettings, ai_settings

Call = TypeVar("Call", bound=Callable[..., Awaitable[Any]])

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


def mlflow_server_answers(uri: str, timeout_seconds: float = 3.0) -> bool:
    """Whether MLflow can be used at this address.

    MLflow keeps retrying a server that is not running for about four minutes, which would
    hold up the first plan request. Asking the server's health page first costs three seconds.
    """
    if not uri.lower().startswith(("http://", "https://")):
        return True  # a local file or database store: nothing to wait for
    reach_local_server_directly(uri)
    try:
        with urllib.request.urlopen(f"{uri.rstrip('/')}/health", timeout=timeout_seconds) as response:  # noqa: S310
            return response.status == 200
    except Exception:  # noqa: BLE001 - not running, refused, timed out: all mean "no"
        return False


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
    # LangSmith remembers the first answer it read from the environment. If anything asked
    # before this ran, it would go on believing that tracing is off.
    forget = getattr(langsmith_utils.get_env_var, "cache_clear", None)
    if forget:
        forget()

    if settings.MLFLOW_TRACKING_URI and not mlflow_server_answers(settings.MLFLOW_TRACKING_URI):
        logger.warning("MLflow tracing is off: no MLflow server answers at MLFLOW_TRACKING_URI")
    elif settings.MLFLOW_TRACKING_URI:
        try:
            import mlflow

            mlflow.set_tracking_uri(settings.MLFLOW_TRACKING_URI)
            mlflow.set_experiment(settings.LANGSMITH_PROJECT)
            mlflow.langchain.autolog()
        except Exception as exc:  # noqa: BLE001
            logger.warning("MLflow tracing is off: %s", type(exc).__name__)


def sarvam_call(name: str, product: str, **options: Any) -> Callable[[Call], Call]:
    """For a function that calls a Sarvam product. Each call becomes a run in LangSmith
    with this name, tagged "sarvam" and with the product, inside whatever run is in progress.

    `options` are `traceable`'s own. What a trace shows of the inputs and the output is
    chosen there (`process_inputs`, `process_outputs`), so that a recording, a phone number,
    a secret or the text of a medical report is never copied to LangSmith.
    """

    def decorate(function: Call) -> Call:
        traced = traceable(name=name, tags=["sarvam", product], **options)(function)

        @functools.wraps(function)
        async def run(*args: Any, **kwargs: Any) -> Any:
            # This may be the first AI call the process makes.
            configure_tracing(ai_settings)
            return await traced(*args, **kwargs)

        return run  # type: ignore[return-value]

    return decorate


def customer_tag(customer_id: object) -> str:
    """A stable label for a customer in traces that cannot be turned back into their ID."""
    return hashlib.sha256(str(customer_id).encode()).hexdigest()[:16]
