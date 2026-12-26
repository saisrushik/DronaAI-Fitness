import os
import urllib.request

import pytest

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
