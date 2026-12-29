import os
import sys
import time
import urllib.request
from types import SimpleNamespace

import pytest
from langsmith import utils as langsmith_utils

from app.ai import tracing
from app.ai.config import AISettings
from app.ai.tracing import reach_local_server_directly

PROXY_VARIABLES = ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy")


@pytest.fixture
def no_proxy_settings(monkeypatch):
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_local_mlflow_is_reached_without_the_company_proxy(no_proxy_settings) -> None:
    no_proxy_settings.setenv("HTTP_PROXY", "http://proxy.example.com:80")
    no_proxy_settings.setenv("NO_PROXY", "intranet.example.com")
    assert not urllib.request.proxy_bypass("127.0.0.1")

    reach_local_server_directly("http://127.0.0.1:5000")
    reach_local_server_directly("http://127.0.0.1:5000")  # calling twice adds it once

    assert urllib.request.proxy_bypass("127.0.0.1")
    assert urllib.request.proxy_bypass("intranet.example.com")
    assert not urllib.request.proxy_bypass("api.example.com")
    assert urllib.request.getproxies()["http"] == "http://proxy.example.com:80"


def test_proxy_settings_are_left_alone_when_there_is_nothing_to_fix(no_proxy_settings) -> None:
    # No proxy in the environment: setting NO_PROXY would hide a proxy set in Windows itself.
    reach_local_server_directly("http://127.0.0.1:5000")
    assert "NO_PROXY" not in os.environ and "no_proxy" not in os.environ

    no_proxy_settings.setenv("HTTP_PROXY", "http://proxy.example.com:80")
    reach_local_server_directly("https://mlflow.example.com")
    assert "NO_PROXY" not in os.environ and "no_proxy" not in os.environ


def test_mlflow_is_skipped_at_once_when_its_server_is_not_running(monkeypatch) -> None:
    """MLflow itself retries for about four minutes, which would hold up a coach's first plan."""
    nothing_listens_here = "http://127.0.0.1:9"
    assert tracing.mlflow_server_answers("sqlite:///mlflow.db")  # a file store: nothing to wait for
    started = time.monotonic()
    assert not tracing.mlflow_server_answers(nothing_listens_here, timeout_seconds=2)
    assert time.monotonic() - started < 5

    connections: list[str] = []
    monkeypatch.setitem(sys.modules, "mlflow", SimpleNamespace(set_tracking_uri=connections.append))
    monkeypatch.setattr(tracing, "_configured", False)
    tracing.configure_tracing(AISettings(_env_file=None, MLFLOW_TRACKING_URI=nothing_listens_here))
    assert connections == []  # MLflow was never asked to connect


def test_tracing_comes_on_even_if_something_asked_before_the_settings_were_applied(monkeypatch) -> None:
    """LangSmith remembers the first answer it reads from the environment. The keys are in
    `.env`, not in the environment, so that first answer is "off"."""
    names = ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGCHAIN_TRACING_V2")
    kept = {name: os.environ.get(name) for name in names}
    try:
        for name in names:
            os.environ.pop(name, None)
        langsmith_utils.get_env_var.cache_clear()
        assert not langsmith_utils.tracing_is_enabled()  # asked too early, and remembered

        monkeypatch.setattr(tracing, "_configured", False)
        tracing.configure_tracing(
            AISettings(_env_file=None, LANGSMITH_TRACING=True, LANGSMITH_API_KEY="a-key", LANGSMITH_PROJECT="drona-test")
        )
        assert langsmith_utils.tracing_is_enabled()
    finally:
        for name, value in kept.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
        langsmith_utils.get_env_var.cache_clear()
