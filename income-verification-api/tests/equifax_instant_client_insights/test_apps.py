"""Verify configuration before the Equifax adapter can make a request."""

from importlib import import_module
from runpy import run_path
from unittest.mock import Mock

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from equifax_instant_client_insights_adapter import apps

from config import settings as settings_module

_APP = apps.EquifaxAdapterConfig.name
_CONFIG = {
    "environment": "sandbox",
    "client_id": "example-client",
    "client_secret": "example-credential",
    "organization_id": "example-organization",
    "programs": ["SNAP"],
    "token_timeout_seconds": 1.0,
    "lookup_timeout_seconds": 2.0,
}


def _declaration(configuration: dict[str, object]) -> dict[str, object]:
    return {"enabled": True, "config": configuration, "retry_policy": None, "circuit_breaker": None}


def test_equifax_is_disabled_by_default_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for variable in ("EQUIFAX_ADAPTER_ENABLED", "EQUIFAX_CLIENT_ID", "EQUIFAX_CLIENT_SECRET"):
        monkeypatch.delenv(variable, raising=False)
    configuration = run_path(settings_module.__file__)
    assert configuration["ADAPTERS"][_APP]["enabled"] is False
    assert _APP not in configuration["INSTALLED_APPS"]


def test_disabled_adapter_still_parses_equifax_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIFAX_ADAPTER_ENABLED", "False")
    monkeypatch.setenv("EQUIFAX_LOOKUP_TIMEOUT_SECONDS", "7")
    declaration = run_path(settings_module.__file__)["ADAPTERS"][_APP]
    assert declaration["enabled"] is False
    assert declaration["config"]["lookup_timeout_seconds"] == 7


def test_enabled_adapter_requires_an_explicit_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EQUIFAX_ADAPTER_ENABLED", "True")
    monkeypatch.delenv("EQUIFAX_ENVIRONMENT", raising=False)
    declaration = run_path(settings_module.__file__)["ADAPTERS"][_APP]
    configuration = apps.EquifaxAdapterConfig(_APP, import_module(_APP))
    with (
        override_settings(ADAPTERS={_APP: declaration}),
        pytest.raises(ImproperlyConfigured, match="environment"),
    ):
        configuration.ready()


@pytest.mark.parametrize(
    "name",
    [
        "EQUIFAX_BREAKER_RESET_TIMEOUT_SECONDS",
        "EQUIFAX_RETRY_INITIAL_SECONDS",
        "EQUIFAX_RETRY_MAX_SECONDS",
    ],
)
def test_nonfinite_equifax_resilience_settings_fail_startup(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EQUIFAX_ADAPTER_ENABLED", "True")
    monkeypatch.setenv(name, "9" * 310)

    declaration = run_path(settings_module.__file__)["ADAPTERS"][_APP]
    declaration["config"] = _CONFIG
    configuration = apps.EquifaxAdapterConfig(_APP, import_module(_APP))
    with (
        override_settings(ADAPTERS={_APP: declaration}),
        pytest.raises(ImproperlyConfigured, match="retry or circuit-breaker settings"),
    ):
        configuration.ready()


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("environment", "https://example.invalid", "environment"),
        ("client_id", "", "client_id"),
        ("client_secret", "", "client_secret"),
        ("organization_id", "", "organization_id"),
        ("programs", [], "programs"),
        ("programs", ["TESTPS"], "programs"),
        ("lookup_timeout_seconds", -1, "lookup_timeout_seconds"),
        ("token_timeout_seconds", float("inf"), "token_timeout_seconds"),
    ],
)
def test_incomplete_enabled_configuration_fails_offline(
    key: str, value: object, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client_constructor = Mock()
    monkeypatch.setattr(apps, "EquifaxClient", client_constructor)
    configuration = apps.EquifaxAdapterConfig(_APP, import_module(_APP))
    with (
        override_settings(ADAPTERS={_APP: _declaration({**_CONFIG, key: value})}),
        pytest.raises(ImproperlyConfigured, match=message),
    ):
        configuration.ready()
    client_constructor.assert_not_called()


@pytest.mark.parametrize(
    ("environment", "host"),
    [
        ("sandbox", "api.sandbox.equifax.com"),
        ("test", "api.uat.equifax.com"),
        ("production", "api.equifax.com"),
    ],
)
def test_token_and_lookup_use_the_same_configured_environment(
    environment: str, host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client_constructor = Mock()
    monkeypatch.setattr(apps, "EquifaxClient", client_constructor)
    configuration = apps.EquifaxAdapterConfig(_APP, import_module(_APP))
    with override_settings(ADAPTERS={_APP: _declaration({**_CONFIG, "environment": environment})}):
        configuration.ready()

    client_constructor.assert_called_once_with(
        token_url=f"https://{host}/v1/oauth/token",
        eligibility_url=f"https://{host}/business/instantclientinsights/v3/eligibility",
        client_id="example-client",
        client_secret=_CONFIG["client_secret"],
        token_timeout_seconds=1.0,
        lookup_timeout_seconds=2.0,
    )
    client_constructor.return_value.lookup.assert_not_called()
