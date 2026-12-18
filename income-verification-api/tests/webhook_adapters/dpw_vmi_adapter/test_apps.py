"""Check DPW VMI webhook configuration at startup."""

from importlib import import_module
from runpy import run_path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.programs import configured_programs

from config import settings as settings_module

PROGRAMS = {
    "test-program": {
        "dpw_vmi": {
            "webhook_url": "https://program.example/webhook",
            "webhook_signing_key": "test-webhook-signing-key",
            "webhook_api_key": "test-webhook-key",
            "managed_vmi_file_delivery_enabled": False,
        },
    },
}


def test_default_webhook_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COBEES_VMI_INVITATIONS_ENABLED", raising=False)
    monkeypatch.delenv("COBEES_VMI_INVITATION_API_KEY", raising=False)
    monkeypatch.delenv("COBEES_VMI_WEBHOOK_API_KEY", raising=False)
    monkeypatch.delenv("DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_LEGACY_WEBHOOK_PROGRAM_ID", raising=False)
    monkeypatch.delenv("DPW_VMI_PROGRAM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("DPW_VMI_S3_INBOX_PREFIX", raising=False)
    monkeypatch.delenv("COBEES_VMI_MANAGED_FILE_DELIVERY_ENABLED", raising=False)
    settings = run_path(settings_module.__file__)
    configuration = settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]
    assert configuration["webhook_timestamp_max_age_seconds"] == 300
    assert configuration["legacy_webhook_program_id"] is None
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["invitations_enabled"] is False
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["invitation_api_key"] == ""
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["webhook_api_key"] is None
    assert configuration["program_timeout_seconds"] == 30
    assert configuration["s3_inbox_prefix"] == ""
    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["managed_vmi_file_delivery_enabled"] is False


def test_metrics_attributes_use_adapter_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPW_VMI_METRICS_ATTRIBUTES", '{"source":"test"}')
    settings = run_path(settings_module.__file__)
    assert settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]["metrics_attributes"] == {
        "source": "test"
    }


def test_legacy_webhook_program_id_uses_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DPW_VMI_LEGACY_WEBHOOK_PROGRAM_ID", "another-program")

    settings = run_path(settings_module.__file__)

    assert settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]["legacy_webhook_program_id"] == (
        "another-program"
    )


def test_empty_legacy_webhook_program_id_disables_legacy_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DPW_VMI_LEGACY_WEBHOOK_PROGRAM_ID", "")

    settings = run_path(settings_module.__file__)

    assert settings["ADAPTERS"]["dpw_vmi_adapter"]["config"]["legacy_webhook_program_id"] is None


def test_cobees_webhook_api_key_uses_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COBEES_VMI_WEBHOOK_API_KEY", "program-key")

    settings = run_path(settings_module.__file__)

    assert settings["PROGRAMS"]["cobees"]["dpw_vmi"]["webhook_api_key"] == "program-key"


@pytest.mark.parametrize(
    ("base_url", "api_key", "metrics", "message"),
    [
        ("", "test-key", {}, "invitation_base_url.*must be configured"),
        ("https://dpw.example", "", {}, "invitation_api_key.*must be configured"),
        ("http://dpw.example", "test-key", {}, "invitation_base_url.*HTTPS URL"),
        ("https://dpw.example:invalid", "test-key", {}, "invitation_base_url.*HTTPS URL"),
        ("https://dpw.example", "test-key", [], "metrics_attributes"),
        ("https://dpw.example", "test-key", {"source": 1}, "metrics_attributes"),
    ],
)
def test_enabled_invitations_require_valid_configuration(
    base_url: str, api_key: str, metrics: object, message: str
) -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "test-program": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "invitations_enabled": True,
                "invitation_base_url": base_url,
                "invitation_api_key": api_key,
            }
        }
    }
    with (
        override_settings(
            DEBUG=False,
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "legacy_webhook_program_id": None,
                        "webhook_timestamp_max_age_seconds": 300,
                        "program_timeout_seconds": 10,
                        "metrics_attributes": metrics,
                    },
                }
            },
            PROGRAMS=programs,
        ),
        pytest.raises(ImproperlyConfigured, match=message),
    ):
        app_config.ready()


def test_each_enabled_program_requires_its_own_invitation_settings() -> None:
    programs = {
        "first-program": PROGRAMS["test-program"],
        "second-program": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "invitations_enabled": True,
            }
        },
    }
    with (
        override_settings(PROGRAMS=programs),
        pytest.raises(ImproperlyConfigured, match=r"second-program.*invitation_base_url"),
    ):
        configured_programs()


@pytest.mark.parametrize(
    ("max_age", "timeout", "s3_inbox_prefix", "message"),
    [
        (0, 10, "", "timestamp maximum age"),
        ("30", 10, "", "timestamp maximum age"),
        (30, 0, "", "program timeout"),
        (30, "10", "", "program timeout"),
        (30, 10, None, "inbox prefix"),
    ],
)
def test_invalid_webhook_configuration_fails_startup(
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
                        "legacy_webhook_program_id": None,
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
                "invitations_enabled": True,
                "invitation_base_url": "https://dpw.example",
                "invitation_api_key": "invitation-key",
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
                        "legacy_webhook_program_id": None,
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


def test_multiple_programs_use_shared_webhook_key() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "first": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "invitations_enabled": True,
                "invitation_base_url": "https://dpw.example",
                "invitation_api_key": "first-key",
            }
        },
        "second": {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "invitations_enabled": True,
                "invitation_base_url": "https://dpw.example",
                "invitation_api_key": "second-key",
            }
        },
    }
    adapter_settings = {
        "dpw_vmi_adapter": {
            "config": {
                "legacy_webhook_program_id": None,
                "webhook_timestamp_max_age_seconds": 300,
                "program_timeout_seconds": 10,
            }
        }
    }
    with override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings):
        app_config.ready()
        assert {program.webhook_api_key for program in app_config.programs_by_id.values()} == {
            "test-webhook-key"
        }
        assert app_config.legacy_webhook_program_id is None

    programs["second"]["dpw_vmi"]["invitations_enabled"] = False
    with (
        override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings),
        pytest.raises(ImproperlyConfigured, match="must enable invitations"),
    ):
        app_config.ready()


def test_webhook_only_program_requires_legacy_routing() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    adapter_settings = {
        "dpw_vmi_adapter": {
            "config": {
                "legacy_webhook_program_id": None,
                "webhook_timestamp_max_age_seconds": 300,
                "program_timeout_seconds": 10,
            }
        }
    }

    with (
        override_settings(PROGRAMS=PROGRAMS, ADAPTERS=adapter_settings),
        pytest.raises(ImproperlyConfigured, match="must enable invitations"),
    ):
        app_config.ready()


def test_programs_accept_distinct_webhook_keys() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        program_id: {
            "dpw_vmi": {
                **PROGRAMS["test-program"]["dpw_vmi"],
                "webhook_api_key": key,
                "invitations_enabled": True,
                "invitation_base_url": "https://dpw.example",
                "invitation_api_key": f"{program_id}-invitation-key",
            }
        }
        for program_id, key in (("first", "first-key"), ("second", "second-key"))
    }
    adapter_settings = {
        "dpw_vmi_adapter": {
            "config": {
                "legacy_webhook_program_id": None,
                "webhook_timestamp_max_age_seconds": 300,
                "program_timeout_seconds": 10,
            }
        }
    }

    with override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings):
        app_config.ready()
        assert {program.webhook_api_key for program in app_config.programs_by_id.values()} == {
            "first-key",
            "second-key",
        }

    del programs["second"]["dpw_vmi"]["webhook_api_key"]
    with (
        override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings),
        pytest.raises(ImproperlyConfigured, match=r"webhook_api_key.*non-empty string"),
    ):
        app_config.ready()


def test_legacy_program_id_must_name_configured_program() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    with (
        override_settings(
            PROGRAMS=PROGRAMS,
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "config": {
                        "legacy_webhook_program_id": "unknown",
                        "webhook_timestamp_max_age_seconds": 300,
                        "program_timeout_seconds": 10,
                    }
                }
            },
        ),
        pytest.raises(ImproperlyConfigured, match="must name a configured program"),
    ):
        app_config.ready()


@pytest.mark.parametrize(
    "program_override",
    [
        {
            "invitations_enabled": True,
            "invitation_base_url": "https://dpw.example",
            "invitation_api_key": "invitation-key",
        },
        {
            "managed_vmi_file_delivery_enabled": True,
            "s3_destination_bucket": "destination-bucket",
            "s3_destination_region": "us-east-1",
            "s3_destination_prefix": "VMI_",
        },
    ],
)
def test_legacy_program_rejects_new_routing_features(
    program_override: dict[str, object],
) -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "test-program": {"dpw_vmi": {**PROGRAMS["test-program"]["dpw_vmi"], **program_override}}
    }
    adapter_settings = {
        "dpw_vmi_adapter": {
            "config": {
                "legacy_webhook_program_id": "test-program",
                "webhook_timestamp_max_age_seconds": 300,
                "program_timeout_seconds": 10,
            }
        }
    }

    with (
        override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings),
        pytest.raises(ImproperlyConfigured, match="Clear legacy_webhook_program_id"),
    ):
        app_config.ready()


def test_legacy_program_requires_unique_inbound_key() -> None:
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", import_module("dpw_vmi_adapter"))
    programs = {
        "test-program": PROGRAMS["test-program"],
        "other-program": PROGRAMS["test-program"],
    }
    adapter_settings = {
        "dpw_vmi_adapter": {
            "config": {
                "legacy_webhook_program_id": "test-program",
                "webhook_timestamp_max_age_seconds": 300,
                "program_timeout_seconds": 10,
            }
        }
    }

    with (
        override_settings(PROGRAMS=programs, ADAPTERS=adapter_settings),
        pytest.raises(ImproperlyConfigured, match="unique inbound signing key"),
    ):
        app_config.ready()
