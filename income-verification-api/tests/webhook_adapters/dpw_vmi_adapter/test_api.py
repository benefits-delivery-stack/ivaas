"""Check DPW VMI webhook authentication, body validation, and forwarding."""

import json
import logging
from collections.abc import Iterator
from dataclasses import replace
from importlib import import_module, reload
from unittest.mock import Mock
from uuid import UUID

import pytest
from django.apps import apps
from django.conf import settings
from django.db import OperationalError
from django.test import Client, override_settings
from django.urls import clear_url_caches
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.forwarding import ProgramResponse
from dpw_vmi_adapter.invitations import InvitationError
from dpw_vmi_adapter.models import DeliveryStatus, DpwVmiDocumentDelivery
from dpw_vmi_adapter.signing import sign
from ivaas_core.api.authentication import ConfiguredProgramResolver

from income_verification.log_redaction import JsonLogFormatter
from tests.income_verification.security.authentication_test_support import (
    REQUIRED_SCOPE,
    TEST_ACCESS_TOKEN,
    TEST_CLIENT_ID,
)

WEBHOOK_PATH = "/dpw-vmi/v1/income-report"
WEBHOOK_URL = f"/api{WEBHOOK_PATH}"
WEBHOOK_KEY = "dpw-vmi-test-key"
SIGNED_AT = 1_700_000_000
OBJECT_KEY = "VMI_01234567-89ab-cdef-0123-456789abcdef_20261117_Conf-TESTCONF123.tar.gz"
BODY = (
    b'{"event_type":"ReportSubmission","report_metadata":{"confirmation_code":"report-123"},'
    b'"client_information":{"program_id":"test-program",'
    b'"verification_id":"8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31"},"employment_records":42}'
)
AUTHENTICATION_ERROR = {
    "error_code": "WEBHOOK_AUTHENTICATION_FAILED",
    "message": "Webhook authentication failed. Check headers, timestamp, and signature.",
}
PROGRAMS = {
    "test-program": {
        "dpw_vmi": {
            "webhook_url": "https://program.example/webhook",
            "webhook_signing_key": "test-webhook-signing-key",
            "webhook_api_key": WEBHOOK_KEY,
            "invitations_enabled": True,
            "invitation_base_url": "https://dpw.example",
            "invitation_api_key": "dpw-test-invitation-key",
            "managed_vmi_file_delivery_enabled": False,
        },
    },
}
INVITATION_CORRELATION_ID = "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:APP-2026-004471"
INVITATION_HEADERS = {
    "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
    "Correlation-Id": INVITATION_CORRELATION_ID,
}


def transmission_complete_body(
    *,
    uri: object = OBJECT_KEY,
    transmission_method: object = "s3",
    completed_at: str = "2026-11-17T12:00:00Z",
) -> bytes:
    return json.dumps(
        {
            "event_type": "TransmissionComplete",
            "confirmation_code": "report-123",
            "transmission_method": transmission_method,
            "uri": uri,
            "completed_at": completed_at,
        },
        separators=(",", ":"),
    ).encode()


def signed_headers(
    *,
    body: bytes = BODY,
    timestamp: str = str(SIGNED_AT),
    key: str = WEBHOOK_KEY,
    confirmation_code: str | None = "report-123",
) -> dict[str, str]:
    headers = {
        "X-VMI-Timestamp": timestamp,
        "X-VMI-Signature": sign(body, key=key, timestamp=timestamp),
    }
    if confirmation_code is not None:
        headers["X-VMI-Confirmation-Code"] = confirmation_code
    return headers


@pytest.fixture(autouse=True)
def forward_webhook_mock(dpw_vmi_adapter: None, monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock(return_value=ProgramResponse(200, b"", None))
    monkeypatch.setattr("dpw_vmi_adapter.api.forward_webhook", mock)
    monkeypatch.setattr("dpw_vmi_adapter.api.record_invitation", Mock())
    monkeypatch.setattr("dpw_vmi_adapter.api.record_report_program", Mock(return_value=True))
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.program_for_confirmation_code",
        Mock(return_value="test-program"),
    )
    return mock


@pytest.fixture
def configured_metrics() -> dict[str, str]:
    return {}


@pytest.fixture
def dpw_vmi_adapter(configured_metrics: dict[str, str]) -> Iterator[None]:
    installed_apps = [app for app in settings.INSTALLED_APPS if app not in settings.ADAPTERS]
    with (
        override_settings(
            ROOT_URLCONF="tests.webhook_adapters.dpw_vmi_adapter.urls",
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "webhook_path": WEBHOOK_PATH,
                        "legacy_webhook_program_id": None,
                        "webhook_timestamp_max_age_seconds": 300,
                        "program_timeout_seconds": 10,
                        "invitation_timeout_seconds": 7,
                        "metrics_attributes": configured_metrics,
                    },
                }
            },
            PROGRAMS=PROGRAMS,
        ),
        override_settings(INSTALLED_APPS=[*installed_apps, "dpw_vmi_adapter"]),
    ):
        api_module = import_module("dpw_vmi_adapter.api")
        adapter_urls = import_module("dpw_vmi_adapter.urls")
        test_urls = import_module("tests.webhook_adapters.dpw_vmi_adapter.urls")
        reload(api_module)
        reload(adapter_urls)
        reload(test_urls)
        clear_url_caches()
        yield
    reload(api_module)
    reload(adapter_urls)
    reload(test_urls)
    clear_url_caches()


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_openapi_exposes_invitation_contract(client: Client) -> None:
    response = client.get("/api/dpw-vmi/v1/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    operation = schema["paths"]["/api/dpw-vmi/v1/invitations"]["post"]
    assert operation["security"] == [{"ProgramOAuth2ClientCredentials": [REQUIRED_SCOPE]}]
    assert WEBHOOK_URL not in schema["paths"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/InvitationRequest"
    }
    assert any(
        parameter["name"] == "Correlation-Id" and parameter["required"]
        for parameter in operation["parameters"]
    )
    assert "Correlation-Id" in operation["responses"]["201"]["headers"]
    assert set(schema["components"]["schemas"]["InvitationRequest"]["required"]) == {
        "custom_attributes"
    }
    metrics = schema["components"]["schemas"]["InvitationRequest"]["properties"][
        "metrics_attributes"
    ]
    assert metrics["type"] == "object"
    assert metrics["additionalProperties"] == {"type": "string"}
    invitation_response = schema["components"]["schemas"]["InvitationResponse"]
    assert set(invitation_response["required"]) == {
        "tokenized_url",
        "expiration_date",
        "language",
        "verification_id",
    }
    assert invitation_response["properties"]["verification_id"]["format"] == "uuid"


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_create_invitation_adds_attributes_and_returns_tracking_id(
    client: Client, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    body = (
        b'{"custom_attributes":{"application_id":"sensitive-id","case_number":"case-1",'
        b'"county_id":"county-1","peak_tracking_number":"peak-1"},"expiration_days":7}'
    )
    dpw_body = b'{"tokenized_url":"https://dpw.example/secret-link","expiration_date":"2026-12-14","language":"en"}'
    send = Mock(return_value=dpw_body)
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)
    record_invitation = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.record_invitation", record_invitation)

    with caplog.at_level(logging.INFO, logger="dpw_vmi_adapter.api"):
        response = client.post(
            "/api/dpw-vmi/v1/invitations",
            data=body,
            content_type="application/json",
            headers=INVITATION_HEADERS,
        )

    assert response.status_code == 201
    verification_id = response.json()["verification_id"]
    assert UUID(verification_id).version == 4
    assert response.json() == {
        **json.loads(dpw_body),
        "verification_id": verification_id,
    }
    assert response.headers["Correlation-Id"] == INVITATION_CORRELATION_ID
    assert record_invitation.call_args.kwargs == {
        "verification_id": UUID(verification_id),
        "program_id": "test-program",
    }
    sent_body = json.loads(send.call_args.args[0])
    assert sent_body == {
        "custom_attributes": {
            "application_id": "sensitive-id",
            "case_number": "case-1",
            "county_id": "county-1",
            "peak_tracking_number": "peak-1",
            "program_id": "test-program",
            "correlation_id": INVITATION_CORRELATION_ID,
            "verification_id": verification_id,
        },
        "expiration_days": 7,
    }
    assert send.call_args.kwargs == {
        "base_url": "https://dpw.example",
        "api_key": "dpw-test-invitation-key",
        "timeout_seconds": 7,
    }
    logs = caplog.text
    assert "sensitive-id" not in logs
    assert "secret-link" not in logs
    assert "dpw-test-invitation-key" not in logs


@pytest.mark.usefixtures("configured_api_authentication")
@pytest.mark.parametrize(
    ("body", "configured_metrics", "expected"),
    [
        ({"metrics_attributes": {"area": "west"}}, {}, {"area": "west"}),
        ({}, {"source": "test"}, {"source": "test"}),
        (
            {"metrics_attributes": {"area": "west"}},
            {"source": "test"},
            {"area": "west", "source": "test"},
        ),
    ],
)
def test_create_invitation_combines_metrics(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, object],
    expected: dict[str, str],
) -> None:
    send = Mock(
        return_value=b'{"tokenized_url":"https://dpw.example/link","expiration_date":"2026-12-14","language":"en"}'
    )
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data={"custom_attributes": {}, **body},
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == 201
    assert json.loads(send.call_args.args[0])["metrics_attributes"] == expected


@pytest.mark.usefixtures("configured_api_authentication")
@pytest.mark.parametrize("configured_metrics", [{"source": "test"}])
@pytest.mark.parametrize("metrics", [{"source": "caller"}, {"area": 42}, []])
def test_create_invitation_rejects_reserved_or_invalid_metrics(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    metrics: object,
) -> None:
    send = Mock()
    record = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)
    monkeypatch.setattr("dpw_vmi_adapter.api.record_invitation", record)

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data={"custom_attributes": {}, "metrics_attributes": metrics},
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == 400
    record.assert_not_called()
    send.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_create_invitation_forwards_supplied_attributes(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = Mock(
        return_value=b'{"tokenized_url":"https://dpw.example/link","expiration_date":"2026-12-14","language":"en"}'
    )
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data=b'{"custom_attributes":{"application_id":"app-1"}}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == 201
    assert set(json.loads(send.call_args.args[0])["custom_attributes"]) == {
        "application_id",
        "program_id",
        "correlation_id",
        "verification_id",
    }


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_create_invitation_requires_oauth_and_valid_attributes_shape(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    send = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)
    url = "/api/dpw-vmi/v1/invitations"

    unauthenticated = client.post(url, data=b"{}", content_type="application/json")
    missing_correlation_id = client.post(
        url,
        data=b'{"custom_attributes":{"application_id":"app-1"}}',
        content_type="application/json",
        headers={"Authorization": f"Bearer {TEST_ACCESS_TOKEN}"},
    )
    invalid_correlation_id = client.post(
        url,
        data=b'{"custom_attributes":{"application_id":"app-1"}}',
        content_type="application/json",
        headers={**INVITATION_HEADERS, "Correlation-Id": "not-a-uuid"},
    )
    missing_attributes = client.post(
        url,
        data=b"{}",
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )
    malformed_attributes = client.post(
        url,
        data=b'{"custom_attributes":[]}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )
    assert unauthenticated.status_code == 401
    assert missing_correlation_id.status_code == 400
    assert invalid_correlation_id.status_code == 400
    assert missing_attributes.status_code == 400
    assert malformed_attributes.status_code == 400
    send.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
@pytest.mark.parametrize("name", ["program_id", "correlation_id", "verification_id"])
def test_create_invitation_rejects_reserved_attributes(
    client: Client, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    send = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data=json.dumps({"custom_attributes": {name: "caller-value"}}),
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == 400
    send.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_invitation_uses_authenticated_program_without_attribute_rules(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dpw_vmi_adapter import api as adapter_api

    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    monkeypatch.setitem(
        configuration.programs_by_id,
        "other-program",
        replace(
            configuration.programs_by_id["test-program"],
            program_id="other-program",
            invitation_base_url="https://other-dpw.example",
        ),
    )
    monkeypatch.setattr(
        adapter_api.api_authentication.authenticator,
        "_program_resolver",
        ConfiguredProgramResolver({TEST_CLIENT_ID: "other-program"}),
    )
    send = Mock(
        return_value=b'{"tokenized_url":"https://dpw.example/link","expiration_date":"2026-12-14","language":"en"}'
    )
    monkeypatch.setattr(adapter_api, "send_invitation", send)
    url = "/api/dpw-vmi/v1/invitations"
    first = client.post(
        url,
        data=b'{"custom_attributes":{}}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )
    second = client.post(
        url,
        data=b'{"custom_attributes":{"reference":"ref-1","case_id":"case-1"}}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert send.call_count == 2
    assert send.call_args.kwargs["base_url"] == "https://other-dpw.example"
    sent_attributes = json.loads(send.call_args.args[0])["custom_attributes"]
    assert UUID(sent_attributes.pop("verification_id")).version == 4
    assert sent_attributes == {
        "reference": "ref-1",
        "case_id": "case-1",
        "program_id": "other-program",
        "correlation_id": INVITATION_CORRELATION_ID,
    }


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_create_invitation_rejects_other_authenticated_program(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dpw_vmi_adapter import api as adapter_api

    monkeypatch.setattr(
        adapter_api.api_authentication.authenticator,
        "_program_resolver",
        ConfiguredProgramResolver({TEST_CLIENT_ID: "other-program"}),
    )
    send = Mock()
    monkeypatch.setattr(adapter_api, "send_invitation", send)

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data=b'{"custom_attributes":{"application_id":"app-1"}}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    send.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
def test_disabled_program_cannot_create_invitation(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    original_program = configuration.programs_by_id["test-program"]
    send = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.send_invitation", send)
    try:
        configuration.programs_by_id["test-program"] = replace(
            original_program, invitations_enabled=False
        )
        response = client.post(
            "/api/dpw-vmi/v1/invitations",
            data=b'{"custom_attributes":{"application_id":"app-1"}}',
            content_type="application/json",
            headers=INVITATION_HEADERS,
        )
        assert response.status_code == 403
        assert response.json()["code"] == "FORBIDDEN"
        send.assert_not_called()
    finally:
        configuration.programs_by_id["test-program"] = original_program


@pytest.mark.usefixtures("dpw_vmi_adapter", "configured_api_authentication")
@pytest.mark.parametrize(
    ("upstream_status", "client_status", "code"),
    [
        (400, 400, "INVALID_REQUEST"),
        (401, 500, "INTERNAL_ERROR"),
        (422, 502, "BAD_GATEWAY"),
        (503, 503, "SERVICE_UNAVAILABLE"),
    ],
)
def test_create_invitation_maps_dpw_failures_without_exposing_body(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    upstream_status: int,
    client_status: int,
    code: str,
) -> None:
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.send_invitation",
        Mock(side_effect=InvitationError(upstream_status, "upstream_rejection")),
    )

    response = client.post(
        "/api/dpw-vmi/v1/invitations",
        data=b'{"custom_attributes":{"application_id":"app-1","case_number":"case-1"}}',
        content_type="application/json",
        headers=INVITATION_HEADERS,
    )

    assert response.status_code == client_status
    assert response.json()["code"] == code
    assert "dpw-test-invitation-key" not in response.content.decode()


@pytest.fixture
def managed_vmi_file_delivery(dpw_vmi_adapter: None) -> Iterator[None]:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    direct_program = configuration.programs_by_id["test-program"]
    configuration.programs_by_id["test-program"] = replace(
        direct_program, managed_vmi_file_delivery_enabled=True
    )
    try:
        yield
    finally:
        configuration.programs_by_id["test-program"] = direct_program


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize("received_at", [SIGNED_AT - 5, SIGNED_AT + 300])
def test_webhook_is_acknowledged(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forward_webhook_mock: Mock,
    received_at: int,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: received_at)
    log_context_mock = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.set_webhook_request_id", log_context_mock)
    with caplog.at_level(logging.INFO, logger="dpw_vmi_adapter.api"):
        response = client.post(
            WEBHOOK_URL,
            data=BODY,
            content_type="application/json",
            headers=signed_headers(),
        )

    assert response.status_code == 200
    assert response.content == b""
    assert "Content-Type" not in response.headers
    assert forward_webhook_mock.call_args.args == (BODY,)
    assert forward_webhook_mock.call_args.kwargs["timeout_seconds"] == 10
    assert forward_webhook_mock.call_args.kwargs["vmi_timestamp"] == str(SIGNED_AT)
    events = {record.__dict__.get("event.name"): record for record in caplog.records}
    assert "dpw_vmi.webhook.received" in events
    assert "ReportSubmission" in events["dpw_vmi.webhook.event_handling"].getMessage()
    assert events["dpw_vmi.webhook.response_returned"].__dict__["http.response.status_code"] == 200
    generated_id = log_context_mock.call_args.args[0]
    assert str(UUID(generated_id)) == generated_id
    assert forward_webhook_mock.call_args.kwargs["webhook_request_id"] == generated_id
    assert "X-IVaaS-Webhook-Request-Id" not in response.headers


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_report_requires_programs_own_signing_key(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    record_report_program = Mock(return_value=True)
    monkeypatch.setattr("dpw_vmi_adapter.api.record_report_program", record_report_program)
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    other_program = replace(
        configuration.programs_by_id["test-program"],
        program_id="other-program",
        webhook_api_key="other-key",
    )
    monkeypatch.setitem(configuration.programs_by_id, "other-program", other_program)
    body = BODY.replace(b'"program_id":"test-program"', b'"program_id":"other-program"')
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    wrong_key = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )
    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body, key="other-key"),
    )

    assert wrong_key.status_code == 422
    assert response.status_code == 200
    assert forward_webhook_mock.call_args.kwargs["program"] is other_program
    assert record_report_program.call_args.kwargs["program_id"] == "other-program"


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_report_rejects_missing_program_or_unowned_invitation(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    body = BODY.replace(b'"program_id":"test-program",', b"")
    missing = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )
    unknown_body = BODY.replace(b'"program_id":"test-program"', b'"program_id":"unknown"')
    unknown = client.post(
        WEBHOOK_URL,
        data=unknown_body,
        content_type="application/json",
        headers=signed_headers(body=unknown_body),
    )
    monkeypatch.setattr("dpw_vmi_adapter.api.record_report_program", Mock(return_value=False))
    unowned = client.post(
        WEBHOOK_URL,
        data=BODY,
        content_type="application/json",
        headers=signed_headers(),
    )

    assert missing.status_code == 400
    assert unknown.status_code == 422
    assert unowned.status_code == 422
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_webhook_only_report_and_completion_need_no_invitation(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    program = replace(configuration.programs_by_id["test-program"], invitations_enabled=False)
    monkeypatch.setitem(configuration.programs_by_id, "test-program", program)
    monkeypatch.setattr(configuration, "legacy_webhook_program_id", "test-program")
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    record_report_program = Mock(return_value=True)
    monkeypatch.setattr("dpw_vmi_adapter.api.record_report_program", record_report_program)
    lookup = Mock(side_effect=OperationalError)
    monkeypatch.setattr("dpw_vmi_adapter.api.program_for_confirmation_code", lookup)
    report_body = json.loads(BODY)
    report_body.pop("client_information")
    report = json.dumps(report_body).encode()
    completion = transmission_complete_body()

    completion_response = client.post(
        WEBHOOK_URL,
        data=completion,
        content_type="application/json",
        headers=signed_headers(body=completion),
    )
    report_response = client.post(
        WEBHOOK_URL,
        data=report,
        content_type="application/json",
        headers=signed_headers(body=report),
    )

    assert completion_response.status_code == 200
    assert report_response.status_code == 200
    assert forward_webhook_mock.call_count == 2
    record_report_program.assert_not_called()
    lookup.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_unique_legacy_key_preserves_forwarding_until_invitation_cutover(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    legacy_program = replace(
        configuration.programs_by_id["test-program"], invitations_enabled=False
    )
    monkeypatch.setitem(configuration.programs_by_id, "test-program", legacy_program)
    monkeypatch.setattr(configuration, "legacy_webhook_program_id", "test-program")
    monkeypatch.setitem(
        configuration.programs_by_id,
        "other-program",
        replace(legacy_program, program_id="other-program", webhook_api_key="other-key"),
    )
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.program_for_confirmation_code", Mock(return_value=None)
    )
    record_report_program = Mock(return_value=True)
    monkeypatch.setattr("dpw_vmi_adapter.api.record_report_program", record_report_program)
    completion = transmission_complete_body()
    report_body = json.loads(BODY)
    report_body["client_information"] = {}
    report = json.dumps(report_body).encode()

    legacy_completion = client.post(
        WEBHOOK_URL,
        data=completion,
        content_type="application/json",
        headers=signed_headers(body=completion),
    )
    legacy_report = client.post(
        WEBHOOK_URL,
        data=report,
        content_type="application/json",
        headers=signed_headers(body=report),
    )

    assert legacy_completion.status_code == 200
    assert legacy_report.status_code == 200
    record_report_program.assert_not_called()
    assert forward_webhook_mock.call_count == 2

    conflicting_report = BODY.replace(
        b'"program_id":"test-program"', b'"program_id":"other-program"'
    )
    conflict = client.post(
        WEBHOOK_URL,
        data=conflicting_report,
        content_type="application/json",
        headers=signed_headers(body=conflicting_report),
    )
    assert conflict.status_code == 422
    assert forward_webhook_mock.call_count == 2

    monkeypatch.setitem(
        configuration.programs_by_id,
        "test-program",
        replace(legacy_program, invitations_enabled=True),
    )
    monkeypatch.setattr(configuration, "legacy_webhook_program_id", None)
    cutover_completion = client.post(
        WEBHOOK_URL,
        data=completion,
        content_type="application/json",
        headers=signed_headers(body=completion),
    )
    cutover_report = client.post(
        WEBHOOK_URL,
        data=report,
        content_type="application/json",
        headers=signed_headers(body=report),
    )

    assert cutover_completion.status_code == 503
    assert cutover_report.status_code == 400
    assert forward_webhook_mock.call_count == 2


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_completion_waits_for_report_routing(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.program_for_confirmation_code", Mock(return_value=None)
    )
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 503
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_completion_routes_by_confirmation_code(
    client: Client, monkeypatch: pytest.MonkeyPatch, forward_webhook_mock: Mock
) -> None:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    other_program = replace(
        configuration.programs_by_id["test-program"],
        program_id="other-program",
        webhook_api_key="other-key",
    )
    monkeypatch.setitem(configuration.programs_by_id, "other-program", other_program)
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.program_for_confirmation_code",
        Mock(return_value="other-program"),
    )
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    wrong_key = client.post(
        WEBHOOK_URL, data=body, content_type="application/json", headers=signed_headers(body=body)
    )
    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body, key="other-key"),
    )

    assert wrong_key.status_code == 422
    assert response.status_code == 200
    assert forward_webhook_mock.call_args.kwargs["program"] is other_program


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize(
    "transmission_method", ["s3", "sftp", "json", "shared_email", "future_method", None]
)
def test_direct_transmission_complete_returns_program_response(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
    transmission_method: object,
) -> None:
    body = transmission_complete_body(transmission_method=transmission_method)
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    forward_webhook_mock.return_value = ProgramResponse(
        422,
        b'{"error_code":"INVALID_REPORT"}',
        "application/problem+json",
    )
    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 422
    assert response.content == b'{"error_code":"INVALID_REPORT"}'
    assert response.headers["Content-Type"] == "application/problem+json"
    assert forward_webhook_mock.call_args.kwargs["confirmation_code"] == "report-123"


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize(
    ("body", "event_type"),
    [
        (
            transmission_complete_body(),
            "TransmissionComplete",
        ),
        (
            b'{"report_metadata":{"confirmation_code":"report-123"},'
            b'"client_information":{"program_id":"test-program",'
            b'"verification_id":"8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31"}}',
            "ReportSubmission",
        ),
    ],
)
def test_webhook_forwards_other_supported_event_shapes(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forward_webhook_mock: Mock,
    body: bytes,
    event_type: str,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 200
    assert forward_webhook_mock.call_args.args == (body,)
    handling = next(
        record
        for record in caplog.records
        if record.__dict__.get("event.name") == "dpw_vmi.webhook.event_handling"
    )
    assert event_type in handling.getMessage()


@pytest.mark.django_db
@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_delivery_is_stored_before_acknowledgement(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 200
    assert response.content == b""
    assert "Content-Type" not in response.headers
    forward_webhook_mock.assert_not_called()
    delivery = DpwVmiDocumentDelivery.objects.get()
    assert delivery.program_id == "test-program"
    assert delivery.confirmation_code == "report-123"
    assert delivery.transmission_method == "s3"
    assert delivery.source_object_key == OBJECT_KEY
    assert bytes(delivery.raw_body) == body
    assert delivery.vmi_timestamp == str(SIGNED_AT)
    assert delivery.status == DeliveryStatus.PENDING_FILE


@pytest.mark.django_db
@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_duplicate_keeps_first_delivery(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    first_body = transmission_complete_body()
    retry_body = transmission_complete_body(completed_at="2026-11-17T12:01:00Z")
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT + 1)

    for body, timestamp in (
        (first_body, str(SIGNED_AT)),
        (retry_body, str(SIGNED_AT + 1)),
    ):
        response = client.post(
            WEBHOOK_URL,
            data=body,
            content_type="application/json",
            headers=signed_headers(body=body, timestamp=timestamp),
        )
        assert response.status_code == 200

    forward_webhook_mock.assert_not_called()
    assert DpwVmiDocumentDelivery.objects.count() == 1
    delivery = DpwVmiDocumentDelivery.objects.get()
    assert bytes(delivery.raw_body) == first_body
    assert delivery.vmi_timestamp == str(SIGNED_AT)


@pytest.mark.django_db
@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_conflict_rejects_different_object_key(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    first_body = transmission_complete_body()
    conflicting_body = transmission_complete_body(uri="different.tar.gz")
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    first_response = client.post(
        WEBHOOK_URL,
        data=first_body,
        content_type="application/json",
        headers=signed_headers(body=first_body),
    )

    response = client.post(
        WEBHOOK_URL,
        data=conflicting_body,
        content_type="application/json",
        headers=signed_headers(body=conflicting_body),
    )

    assert first_response.status_code == 200
    assert response.status_code == 422
    assert response.json() == {
        "error_code": "DELIVERY_CONFLICT",
        "message": "A different object was already accepted for this transmission.",
        "errors": [{"field": "uri", "reason": "Conflicts with the accepted object key."}],
    }
    forward_webhook_mock.assert_not_called()
    assert DpwVmiDocumentDelivery.objects.count() == 1
    delivery = DpwVmiDocumentDelivery.objects.get()
    assert delivery.source_object_key == OBJECT_KEY
    assert bytes(delivery.raw_body) == first_body


@pytest.mark.usefixtures("managed_vmi_file_delivery")
@pytest.mark.parametrize(
    ("uri", "reason"),
    [
        (None, "Must be a non-empty string."),
        (42, "Must be a non-empty string."),
        ("", "Must be a non-empty string."),
        ("s3://bucket/file.tar.gz", "Must be an S3 object key, not a URL."),
        ("\ud800.tar.gz", "Must be valid UTF-8."),
        ("file.tar.gz.gpg", "Must identify an unencrypted .tar.gz file."),
        ("file.zip", "Must end in .tar.gz."),
        (f"{'a' * 1018}.tar.gz", "Must be at most 1024 bytes."),
    ],
)
def test_managed_s3_delivery_rejects_invalid_object_key_before_database_access(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
    uri: object,
    reason: str,
) -> None:
    body = transmission_complete_body(uri=uri)
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 400
    assert response.json()["errors"] == [{"field": "uri", "reason": reason}]
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_delivery_rejects_key_outside_configured_prefix(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    original_prefix = configuration.s3_inbox_prefix
    configuration.s3_inbox_prefix = "incoming/"
    try:
        response = client.post(
            WEBHOOK_URL,
            data=body,
            content_type="application/json",
            headers=signed_headers(body=body),
        )
    finally:
        configuration.s3_inbox_prefix = original_prefix

    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"field": "uri", "reason": "Must be under the configured inbox prefix."}
    ]
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_delivery_rejects_key_outside_program_prefix(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    original_program = configuration.programs_by_id["test-program"]
    configuration.programs_by_id["test-program"] = replace(
        original_program, s3_destination_prefix="incoming/"
    )
    accept_mock = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.api.accept_document_delivery", accept_mock)
    try:
        response = client.post(
            WEBHOOK_URL,
            data=body,
            content_type="application/json",
            headers=signed_headers(body=body),
        )
    finally:
        configuration.programs_by_id["test-program"] = original_program

    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"field": "uri", "reason": "Must be under the program destination prefix."}
    ]
    accept_mock.assert_not_called()
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("managed_vmi_file_delivery")
@pytest.mark.parametrize("transmission_method", ["sftp", "json", "shared_email", "future_method"])
def test_managed_program_rejects_unsupported_transmission_methods(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forward_webhook_mock: Mock,
    transmission_method: str,
) -> None:
    body = transmission_complete_body(uri=None, transmission_method=transmission_method)
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 422
    assert response.json() == {
        "error_code": "UNSUPPORTED_TRANSMISSION_METHOD",
        "message": "The transmission method is not supported for IVaaS-managed delivery.",
        "errors": [{"field": "transmission_method", "reason": "Must be s3."}],
    }
    forward_webhook_mock.assert_not_called()
    failure = next(
        record
        for record in caplog.records
        if record.__dict__.get("event.name") == "dpw_vmi.delivery.unsupported_transmission_method"
    )
    assert repr(transmission_method) in failure.getMessage()


@pytest.mark.usefixtures("managed_vmi_file_delivery")
@pytest.mark.parametrize("transmission_method", [None, "", 42])
def test_managed_program_rejects_invalid_transmission_method(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
    transmission_method: object,
) -> None:
    body = transmission_complete_body(uri=None, transmission_method=transmission_method)
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"field": "transmission_method", "reason": "Must be a non-empty string."}
    ]
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("managed_vmi_file_delivery")
def test_managed_s3_delivery_returns_503_when_database_write_fails(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    body = transmission_complete_body()
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    monkeypatch.setattr(
        "dpw_vmi_adapter.api.accept_document_delivery",
        Mock(side_effect=OperationalError),
    )

    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body),
    )

    assert response.status_code == 503
    assert response.content == b""
    assert "Content-Type" not in response.headers
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize(
    "body",
    [
        b'{"event_type":"FutureEvent"}',
        b'{"event_type":"reportsubmission"}',
        b'{"event_type":null}',
        b'{"event_type":[]}',
    ],
)
def test_webhook_ignores_unsupported_event_type(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forward_webhook_mock: Mock,
    body: bytes,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    with caplog.at_level(logging.WARNING, logger="dpw_vmi_adapter.api"):
        response = client.post(
            WEBHOOK_URL,
            data=body,
            content_type="application/json",
            headers=signed_headers(body=body),
        )

    assert response.status_code == 200
    assert response.content == b""
    assert "Content-Type" not in response.headers
    ignored = next(
        record
        for record in caplog.records
        if record.__dict__.get("event.name") == "dpw_vmi.webhook.unsupported_event_type"
    )
    assert ignored.__dict__["error.type"] == "unsupported_event_type"
    assert ignored.levelno == logging.WARNING
    assert str(json.loads(body)["event_type"]) in ignored.getMessage()
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_webhook_rejects_json_that_exceeds_parser_depth(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    body = b"{}"
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    with monkeypatch.context() as parser:
        parser.setattr("dpw_vmi_adapter.api.json.loads", Mock(side_effect=RecursionError))
        response = client.post(
            WEBHOOK_URL,
            data=body,
            content_type="application/json",
            headers=signed_headers(body=body),
        )

    assert response.status_code == 400
    assert response.json()["errors"] == [{"field": "body", "reason": "Must be valid JSON."}]
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize(
    ("body", "header_code", "field", "reason"),
    [
        (b"{", "report-123", "body", "Must be valid JSON."),
        (b"not-json", "report-123", "body", "Must be valid JSON."),
        (b"\xff", "report-123", "body", "Must be valid JSON."),
        (
            b'{"report_metadata":{"confirmation_code":"report-123"},"value":NaN}',
            "report-123",
            "body",
            "Must be valid JSON.",
        ),
        (b"[]", "report-123", "body", "Must be a JSON object."),
        (b"{}", "report-123", "report_metadata", "Must be a JSON object."),
        (
            b'{"report_metadata":[]}',
            "report-123",
            "report_metadata",
            "Must be a JSON object.",
        ),
        (
            b'{"report_metadata":{}}',
            "report-123",
            "report_metadata.confirmation_code",
            "Must be a non-empty string.",
        ),
        (
            b'{"report_metadata":{"confirmation_code":123}}',
            "report-123",
            "report_metadata.confirmation_code",
            "Must be a non-empty string.",
        ),
        (
            b'{"event_type":"TransmissionComplete"}',
            "report-123",
            "confirmation_code",
            "Must be a non-empty string.",
        ),
        (
            b'{"event_type":"TransmissionComplete","confirmation_code":"report-123"}',
            "different",
            "confirmation_code",
            "Must match X-VMI-Confirmation-Code.",
        ),
        (
            b'{"report_metadata":{"confirmation_code":"report-123"}}',
            "different",
            "report_metadata.confirmation_code",
            "Must match X-VMI-Confirmation-Code.",
        ),
    ],
)
def test_invalid_body_returns_field_error(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    forward_webhook_mock: Mock,
    body: bytes,
    header_code: str | None,
    field: str,
    reason: str,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    response = client.post(
        WEBHOOK_URL,
        data=body,
        content_type="application/json",
        headers=signed_headers(body=body, confirmation_code=header_code),
    )

    assert response.status_code == 400
    assert response.json() == {
        "error_code": "VALIDATION_ERROR",
        "message": "The request body failed validation.",
        "errors": [{"field": field, "reason": reason}],
    }
    failure = next(
        record
        for record in caplog.records
        if record.__dict__.get("event.name") == "dpw_vmi.webhook.body_validation_failed"
    )
    log = json.loads(JsonLogFormatter().format(failure))
    assert log["level"] == "ERROR"
    assert log["event.name"] == "dpw_vmi.webhook.body_validation_failed"
    assert log["http.response.status_code"] == 400
    assert field in log["message"]
    assert reason in log["message"]
    assert "report-123" not in log["message"]
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
@pytest.mark.parametrize(
    ("headers", "detail", "reason"),
    [
        (
            {"X-VMI-Signature": "a" * 128},
            "Missing X-VMI-Timestamp",
            "missing_timestamp",
        ),
        (
            signed_headers(timestamp="not-seconds"),
            "must be Unix seconds",
            "invalid_timestamp",
        ),
        (
            signed_headers(timestamp="9" * 21),
            "must be Unix seconds",
            "invalid_timestamp",
        ),
        (
            {"X-VMI-Timestamp": str(SIGNED_AT)},
            "Missing X-VMI-Signature",
            "missing_signature",
        ),
        (
            signed_headers(confirmation_code=None),
            "Missing X-VMI-Confirmation-Code",
            "missing_confirmation_code",
        ),
        (
            {**signed_headers(), "X-VMI-Signature": "invalid"},
            "128 lowercase hex characters",
            "invalid_signature",
        ),
        (signed_headers(body=b"different"), "does not match", "signature_mismatch"),
        (signed_headers(key="wrong-key"), "does not match", "signature_mismatch"),
        (
            signed_headers(timestamp=str(SIGNED_AT + 6)),
            "in the future",
            "future_timestamp",
        ),
        (
            signed_headers(timestamp=str(SIGNED_AT - 301)),
            "too old",
            "expired_timestamp",
        ),
    ],
)
def test_webhook_rejects_invalid_headers(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    headers: dict[str, str],
    detail: str,
    reason: str,
    forward_webhook_mock: Mock,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)

    with caplog.at_level(logging.WARNING, logger="dpw_vmi_adapter.security"):
        response = client.post(
            WEBHOOK_URL, data=BODY, content_type="application/json", headers=headers
        )

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_ERROR
    failure = next(record for record in caplog.records if record.name == "dpw_vmi_adapter.security")
    assert failure.levelno == logging.ERROR
    assert failure.__dict__["auth.failure.reason"] == reason
    assert detail in failure.getMessage()
    assert BODY.decode() not in failure.getMessage()
    assert WEBHOOK_KEY not in failure.getMessage()
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_webhook_signature_covers_exact_body_bytes(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    forward_webhook_mock: Mock,
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT)
    response = client.post(
        WEBHOOK_URL,
        data=b'{ "event_type": "ReportSubmission" }',
        content_type="application/json",
        headers=signed_headers(),
    )

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_ERROR
    forward_webhook_mock.assert_not_called()


@pytest.mark.usefixtures("dpw_vmi_adapter")
def test_webhook_timestamp_window_is_configurable(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dpw_vmi_adapter.security.time.time", lambda: SIGNED_AT + 301)
    with (
        override_settings(
            ADAPTERS={
                "dpw_vmi_adapter": {
                    "enabled": True,
                    "config": {
                        "webhook_path": WEBHOOK_PATH,
                        "legacy_webhook_program_id": None,
                        "webhook_timestamp_max_age_seconds": 600,
                        "program_timeout_seconds": 10,
                    },
                }
            }
        ),
        override_settings(INSTALLED_APPS=settings.INSTALLED_APPS),
    ):
        response = client.post(
            WEBHOOK_URL,
            data=BODY,
            content_type="application/json",
            headers=signed_headers(),
        )

    assert response.status_code == 200
