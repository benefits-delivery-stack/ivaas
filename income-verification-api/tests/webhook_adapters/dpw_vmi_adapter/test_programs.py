"""Check DPW VMI program configuration."""

from collections.abc import Mapping
from importlib import import_module
from typing import cast

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.programs import DpwVmiProgram, configured_programs

PROGRAM_ID = "test-program"
WEBHOOK_URL = "https://program.example/webhook"
WEBHOOK_SIGNING_KEY = "test-webhook-signing-key"
ADAPTERS = {
    "dpw_vmi_adapter": {
        "enabled": True,
        "config": {
            "webhook_path": "/dpw-vmi/v1/income-report",
            "legacy_webhook_program_id": "test-program",
            "webhook_timestamp_max_age_seconds": 300,
            "program_timeout_seconds": 10,
        },
    },
}


def program_configuration(
    webhook_url: object = WEBHOOK_URL,
    webhook_signing_key: object = WEBHOOK_SIGNING_KEY,
    managed_vmi_file_delivery_enabled: object = False,
) -> Mapping[str, Mapping[str, object]]:
    return {
        "dpw_vmi": {
            "webhook_url": webhook_url,
            "webhook_signing_key": webhook_signing_key,
            "webhook_api_key": "dpw-vmi-test-key",
            "managed_vmi_file_delivery_enabled": managed_vmi_file_delivery_enabled,
            "s3_destination_bucket": "destination-bucket",
            "s3_destination_region": "us-east-1",
            "s3_destination_prefix": "VMI_",
        },
    }


@pytest.mark.parametrize(
    ("webhook_url", "webhook_signing_key", "message"),
    [
        (None, WEBHOOK_SIGNING_KEY, "webhook_url"),
        ("ftp://program.example/webhook", WEBHOOK_SIGNING_KEY, "webhook_url"),
        ("http://program.example/webhook", WEBHOOK_SIGNING_KEY, "webhook_url"),
        (
            "https://user:password@program.example/webhook",
            WEBHOOK_SIGNING_KEY,
            "webhook_url",
        ),
        (
            "https://program.example:not-a-port/webhook",
            WEBHOOK_SIGNING_KEY,
            "webhook_url",
        ),
        (WEBHOOK_URL, None, "webhook_signing_key"),
        (WEBHOOK_URL, "", "webhook_signing_key"),
    ],
)
def test_configured_programs_requires_webhook_configuration(
    webhook_url: object,
    webhook_signing_key: object,
    message: str,
) -> None:
    with (
        override_settings(
            DEBUG=False,
            PROGRAMS={PROGRAM_ID: program_configuration(webhook_url, webhook_signing_key)},
        ),
        pytest.raises(ImproperlyConfigured, match=message),
    ):
        configured_programs()


def test_configured_programs_allows_http_in_debug_mode() -> None:
    webhook_url = "http://localhost:9000/webhook"

    with override_settings(
        DEBUG=True,
        PROGRAMS={PROGRAM_ID: program_configuration(webhook_url=webhook_url)},
    ):
        result = configured_programs()

    assert result[0].webhook_url == webhook_url


@pytest.mark.parametrize("base_url", ["http://127.0.0.1:8910", "http://dpw.example"])
def test_invitation_base_url_allows_http_in_debug_mode(base_url: str) -> None:
    configuration = {
        **program_configuration()["dpw_vmi"],
        "invitations_enabled": True,
        "invitation_base_url": base_url,
        "invitation_api_key": "local-mock-invitation-key",
    }

    with override_settings(DEBUG=True, PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}):
        result = configured_programs()

    assert result[0].invitation_base_url == base_url


def test_invitation_base_url_rejects_local_http_outside_debug() -> None:
    configuration = {
        **program_configuration()["dpw_vmi"],
        "invitations_enabled": True,
        "invitation_base_url": "http://127.0.0.1:8910",
        "invitation_api_key": "local-mock-invitation-key",
    }

    with (
        override_settings(DEBUG=False, PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}),
        pytest.raises(ImproperlyConfigured, match=r"invitation_base_url.*HTTPS URL"),
    ):
        configured_programs()


@pytest.mark.parametrize("suffix", ["?token=value", "#fragment"])
def test_invitation_base_url_rejects_query_or_fragment(suffix: str) -> None:
    configuration = {
        **program_configuration()["dpw_vmi"],
        "invitations_enabled": True,
        "invitation_base_url": f"https://dpw.example{suffix}",
        "invitation_api_key": "test-key",
    }

    with (
        override_settings(DEBUG=False, PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}),
        pytest.raises(ImproperlyConfigured, match="must not include a query or fragment"),
    ):
        configured_programs()


@pytest.mark.parametrize("enabled", [False, True])
def test_configured_programs_reads_managed_delivery_flag(enabled: bool) -> None:
    with override_settings(
        PROGRAMS={PROGRAM_ID: program_configuration(managed_vmi_file_delivery_enabled=enabled)}
    ):
        result = configured_programs()

    assert result[0].managed_vmi_file_delivery_enabled is enabled


@pytest.mark.parametrize("value", [None, 0, 1, "false"])
def test_configured_programs_requires_boolean_managed_delivery_flag(
    value: object,
) -> None:
    with (
        override_settings(
            PROGRAMS={PROGRAM_ID: program_configuration(managed_vmi_file_delivery_enabled=value)}
        ),
        pytest.raises(ImproperlyConfigured, match="managed_vmi_file_delivery_enabled"),
    ):
        configured_programs()


@pytest.mark.parametrize("value", [None, 0, 1, "false"])
def test_configured_programs_requires_boolean_invitations_flag(value: object) -> None:
    configuration = dict(program_configuration()["dpw_vmi"])
    configuration["invitations_enabled"] = value
    with (
        override_settings(PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}),
        pytest.raises(ImproperlyConfigured, match="invitations_enabled"),
    ):
        configured_programs()


@pytest.mark.parametrize(
    "name", ["s3_destination_bucket", "s3_destination_region", "s3_destination_prefix"]
)
def test_managed_program_requires_destination_configuration(name: str) -> None:
    configuration = dict(program_configuration(managed_vmi_file_delivery_enabled=True)["dpw_vmi"])
    configuration[name] = ""
    with (
        override_settings(PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}),
        pytest.raises(ImproperlyConfigured, match=name),
    ):
        configured_programs()


@pytest.mark.parametrize(
    "webhook_url",
    [
        "ftp://localhost/webhook",
        "http:///webhook",
        "http://user:password@localhost/webhook",
    ],
)
def test_configured_programs_rejects_other_invalid_urls_in_debug_mode(
    webhook_url: str,
) -> None:
    with (
        override_settings(
            DEBUG=True,
            PROGRAMS={PROGRAM_ID: program_configuration(webhook_url=webhook_url)},
        ),
        pytest.raises(ImproperlyConfigured, match="webhook_url"),
    ):
        configured_programs()


def test_configured_programs_returns_all_enrolled_programs() -> None:
    programs = {
        PROGRAM_ID: {
            "dpw_vmi": {
                **program_configuration()["dpw_vmi"],
                "invitations_enabled": True,
                "invitation_base_url": "https://first-dpw.example",
                "invitation_api_key": "first-dpw-key",
            }
        },
        "second-program": {
            "dpw_vmi": {
                **program_configuration(
                    "https://second.example/webhook", "second-webhook-signing-key"
                )["dpw_vmi"],
                "invitations_enabled": True,
                "invitation_base_url": "https://second-dpw.example",
                "invitation_api_key": "second-dpw-key",
            }
        },
        "other-program": {},
    }

    with override_settings(PROGRAMS=programs):
        result = configured_programs()

    assert result == (
        DpwVmiProgram(
            program_id=PROGRAM_ID,
            webhook_url=WEBHOOK_URL,
            webhook_signing_key=WEBHOOK_SIGNING_KEY,
            webhook_api_key="dpw-vmi-test-key",
            managed_vmi_file_delivery_enabled=False,
            invitations_enabled=True,
            invitation_base_url="https://first-dpw.example",
            invitation_api_key="first-dpw-key",
            s3_destination_bucket="destination-bucket",
            s3_destination_region="us-east-1",
            s3_destination_prefix="VMI_",
        ),
        DpwVmiProgram(
            program_id="second-program",
            webhook_url="https://second.example/webhook",
            webhook_signing_key="second-webhook-signing-key",
            webhook_api_key="dpw-vmi-test-key",
            managed_vmi_file_delivery_enabled=False,
            invitations_enabled=True,
            invitation_base_url="https://second-dpw.example",
            invitation_api_key="second-dpw-key",
            s3_destination_bucket="destination-bucket",
            s3_destination_region="us-east-1",
            s3_destination_prefix="VMI_",
        ),
    )


@pytest.mark.parametrize(
    ("programs", "error"),
    [
        ({}, "requires at least one program"),
    ],
)
def test_app_ready_requires_program(
    programs: Mapping[str, Mapping[str, Mapping[str, object]]],
    error: str,
) -> None:
    app_module = import_module("dpw_vmi_adapter")
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", app_module)

    with (
        override_settings(PROGRAMS=programs, ADAPTERS=ADAPTERS),
        pytest.raises(ImproperlyConfigured, match=error),
    ):
        app_config.ready()


def test_app_ready_accepts_two_programs() -> None:
    app_module = import_module("dpw_vmi_adapter")
    app_config = DpwVmiAdapterConfig("dpw_vmi_adapter", app_module)
    with override_settings(
        PROGRAMS={
            "first-program": {"dpw_vmi": program_configuration()["dpw_vmi"]},
            "second-program": {
                "dpw_vmi": {
                    **program_configuration()["dpw_vmi"],
                    "invitations_enabled": True,
                    "invitation_base_url": "https://dpw.example",
                    "invitation_api_key": "second-key",
                    "webhook_api_key": "second-webhook-key",
                }
            },
        },
        ADAPTERS={
            "dpw_vmi_adapter": {
                **ADAPTERS["dpw_vmi_adapter"],
                "config": {
                    **cast(dict[str, object], ADAPTERS["dpw_vmi_adapter"]["config"]),
                    "legacy_webhook_program_id": "first-program",
                },
            }
        },
    ):
        app_config.ready()
    assert set(app_config.programs_by_id) == {"first-program", "second-program"}


@pytest.mark.parametrize("value", [None, "", 123, False])
def test_program_webhook_api_key_must_be_nonempty_string(value: object) -> None:
    configuration = dict(program_configuration()["dpw_vmi"])
    configuration["webhook_api_key"] = value
    with (
        override_settings(PROGRAMS={PROGRAM_ID: {"dpw_vmi": configuration}}),
        pytest.raises(ImproperlyConfigured, match=r"webhook_api_key.*non-empty string"),
    ):
        configured_programs()
