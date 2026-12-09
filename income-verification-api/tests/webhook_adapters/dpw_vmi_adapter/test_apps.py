"""Check DPW VMI webhook configuration at startup."""

from dataclasses import replace
from importlib import import_module
from runpy import run_path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.programs import DpwVmiProgram

from config import settings as settings_module

PROGRAMS = {
    "test-program": {
        "dpw_vmi": {
            "webhook_url": "https://program.example/webhook",
            "webhook_signing_key": "test-webhook-signing-key",
            "managed_vmi_file_delivery_enabled": False,
        },
    },
}


def test_default_webhook_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COBEES_VMI_INVITATIONS_ENABLED", raising=False)
    monkeypatch.delenv("DPW_VMI_INVITATION_API_KEY", raising=False)
    monkeypatch.delenv("DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_PROGRAM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_S3_INBOX_PREFIX", raising=False)
    monkeypatch.delenv("COBEES_VMI_MANAGED_FILE_DELIVERY_ENABLED", raising=False)
    settings = run_path(settings_module.__file__)
    configuration = settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]
    assert configuration["webhook_timestamp_max_age_seconds"] == 300
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["invitations_enabled"] is False
    assert configuration["invitation_api_key"] == ""
    assert configuration["program_timeout_seconds"] == 30
    assert configuration["s3_inbox_prefix"] == ""
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["managed_vmi_file_delivery_enabled"] is False


@pytest.mark.parametrize(
    ("base_url", "api_key", "message"),
    [
        ("", "test-key", "base URL must be configured"),
        ("https://dpw.example", "", "invitation API key must be configured"),
        ("http://dpw.example", "test-key", "base URL must be an HTTPS URL"),
        ("https://dpw.example:invalid", "test-key", "base URL must be an HTTPS URL"),
    ],
)
def test_enabled_invitations_require_valid_configuration(
    base_url: str, api_key: str, message: str
) -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "test-program": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "invitations_enabled": True,
            }
        }
    }
    with (
        override_settings(
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "webhook_api_key": "test-webhook-key",
                        "webhook_timestamp_max_age_seconds": 300,
                        "program_timeout_seconds": 10,
                        "invitation_base_url": base_url,
                        "invitation_api_key": api_key,
                    },
                }
            },
            PROGRAMS=programs,
        ),
        pytest.raises(ImproperlyConfigured, match=message),
    ):
        app_config.ready()


def test_shared_invitation_settings_required_if_any_program_enables_them() -> None:
    disabled = DpwVmiProgram(
        program_id="first-program",
        webhook_url="https://program.example/webhook",
        webhook_signing_key="test-key",
        managed_vmi_file_delivery_enabled=False,
    )
    enabled = replace(
        disabled,
        program_id="second-program",
        invitations_enabled=True,
    )
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))

    with pytest.raises(ImproperlyConfigured, match="base URL must be configured"):
        app_config._configure_invitations({}, (disabled, enabled))


@pytest.mark.parametrize(
    ("api_key", "max_age", "timeout", "s3_inbox_prefix", "message"),
    [
        ("", 30, 10, "", "API key"),
        (None, 30, 10, "", "API key"),
        ("test-key", 0, 10, "", "timestamp maximum age"),
        ("test-key", "30", 10, "", "timestamp maximum age"),
        ("test-key", 30, 0, "", "program timeout"),
        ("test-key", 30, "10", "", "program timeout"),
        ("test-key", 30, 10, None, "inbox prefix"),
    ],
)
def test_invalid_webhook_configuration_fails_startup(
    api_key: object,
    max_age: object,
    timeout: object,
    s3_inbox_prefix: object,
    message: str,
) -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    with (
        override_settings(
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "webhook_path": "/dpw-vmi/v1/income-report",
                        "webhook_api_key": api_key,
                        "webhook_timestamp_max_age_seconds": max_age,
                        "program_timeout_seconds": timeout,
                        "s3_inbox_prefix": s3_inbox_prefix,
                    },
                }
            },
            PROGRAMS=PROGRAMS,
        ),
        pytest.raises(ImproperlyConfigured, match=message),
    ):
        app_config.ready()


def test_managed_delivery_requires_source_bucket() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "test-program": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "managed_vmi_file_delivery_enabled": True,
                "s3_destination_bucket": "destination-bucket",
                "s3_destination_region": "us-east-1",
                "s3_destination_prefix": "VMI_",
            }
        }
    }
    with (
        override_settings(
            PROGRAMS=programs,
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "webhook_api_key": "test-key",
                        "webhook_timestamp_max_age_seconds": 300,
                        "program_timeout_seconds": 10,
                        "s3_inbox_bucket": "",
                    },
                }
            },
        ),
        pytest.raises(ImproperlyConfigured, match="S3 inbox bucket"),
    ):
        app_config.ready()
