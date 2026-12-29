"""Exercise the Equifax adapter through its program-facing endpoint."""

import json
import logging
from collections.abc import Iterator
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from django.conf import settings
from django.test import Client, override_settings
from equifax_instant_client_insights_adapter import client as equifax_client
from equifax_instant_client_insights_adapter import oauth
from equifax_instant_client_insights_adapter.client import EquifaxClient
from ivaas_core.api import ErrorCode, get_api_authentication
from ivaas_core.api.authentication import (
    AuthenticationFailure,
    AuthFailureReason,
    ConfiguredProgramResolver,
    ProgramAuthenticator,
    VerifiedClient,
)

from income_verification.log_redaction import JsonLogFormatter
from tests.income_verification.security.authentication_test_support import REQUIRED_SCOPE

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

_APP = "equifax_instant_client_insights_adapter"
_PREFIX = "/api/equifax-instant-client-insights/v1"
_CORRELATION_ID = "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:equifax-test"
_HEADERS = {"Authorization": "Bearer authorized-client", "Correlation-Id": _CORRELATION_ID}
_SSN = {"socialSecurityNumber": "000001234"}
_ADDRESS = {
    "streetAddress": "1 Example Street",
    "city": "Denver",
    "state": "CO",
    "zip": "80202",
}
_NAME_ADDRESS: dict[str, object] = {
    "name": {"firstName": "Example", "lastName": "Applicant"},
    "addresses": [_ADDRESS],
}
_BIRTH_DATE: dict[str, str] = {"date": "15", "month": "06", "year": "1980"}
_EMPLOYER_RECORD = {
    "employer": {"name1": "Example Employer"},
    "historicalPayPeriodSummary": [{"datePaid": "2026-11-15", "grossEarnings": "200.00"}],
}
_SUCCESS = {
    "transactionId": "test-transaction",
    "socialServiceTransactionResponse": {"socialServiceResponses": [_EMPLOYER_RECORD]},
}
_CLIENT_CREDENTIAL = "test-client-credential"
_BEARER_VALUE = "synthetic-bearer-value"
_TOKEN_REPLY = (200, {"access_token": _BEARER_VALUE, "expires_in": 3600})
_TERMINAL_FAILURE = "income_verification.request.failed"


class _TokenVerifier:
    def verify(self, token: str) -> VerifiedClient:
        scopes = {
            "authorized-client": frozenset({REQUIRED_SCOPE}),
            "other-client": frozenset({REQUIRED_SCOPE}),
            "unmapped-client": frozenset({REQUIRED_SCOPE}),
            "wrong-scope": frozenset({"openid"}),
        }.get(token)
        if scopes is None:
            raise AuthenticationFailure(AuthFailureReason.INVALID_TOKEN)
        return VerifiedClient(client_id=token, scopes=scopes)


@pytest.fixture
def equifax_api(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Tests choose another Equifax environment with indirect parametrization.
    environment = getattr(request, "param", "sandbox")
    installed_apps = [app for app in settings.INSTALLED_APPS if app not in settings.ADAPTERS]
    monkeypatch.setattr(
        get_api_authentication(),
        "authenticator",
        ProgramAuthenticator(
            token_verifier=_TokenVerifier(),
            required_scope=REQUIRED_SCOPE,
            program_resolver=ConfiguredProgramResolver(
                {"authorized-client": "first-program", "other-client": "second-program"}
            ),
        ),
    )
    with (
        override_settings(
            ROOT_URLCONF="tests.equifax_instant_client_insights.urls",
            ADAPTERS={
                _APP: {
                    "enabled": True,
                    "config": {
                        "environment": environment,
                        "client_id": "test-client-id",
                        "client_secret": _CLIENT_CREDENTIAL,
                        "organization_id": "example-organization",
                        "programs": ["SNAP"],
                        "token_timeout_seconds": 1.0,
                        "lookup_timeout_seconds": 2.0,
                    },
                    "retry_policy": {
                        "max_attempts": 3,
                        "backoff": {"strategy": "fixed", "seconds": 0.0},
                    },
                    "circuit_breaker": {"failure_threshold": 5, "reset_timeout_seconds": 30},
                }
            },
        ),
        override_settings(INSTALLED_APPS=[*installed_apps, _APP]),
    ):
        yield


@pytest.fixture
def lookup(equifax_api: None, monkeypatch: pytest.MonkeyPatch) -> Mock:
    stub = Mock(return_value=(200, _SUCCESS))
    monkeypatch.setattr(EquifaxClient, "lookup", stub)
    return stub


def _post(
    client: Client,
    payload: dict[str, object] | None = None,
    *,
    headers: dict[str, str] = _HEADERS,
) -> _MonkeyPatchedWSGIResponse:
    if payload is None:
        payload = {"identity": _SSN, "productCodes": ["SSV06"]}
    return client.post(
        f"{_PREFIX}/eligibility", data=payload, content_type="application/json", headers=headers
    )


@pytest.mark.parametrize(
    "identity",
    [
        _SSN,
        _NAME_ADDRESS,
        {**_NAME_ADDRESS, "dateOfBirth": _BIRTH_DATE},
        {**_SSN, **_NAME_ADDRESS, "dateOfBirth": _BIRTH_DATE},
    ],
)
def test_forwards_supported_identity_and_selected_product(
    client: Client, lookup: Mock, identity: dict[str, object]
) -> None:
    response = _post(client, {"identity": identity, "productCodes": ["SSV36"]})

    assert response.status_code == 200
    assert response.headers["Correlation-Id"] == _CORRELATION_ID
    result = response.json()
    assert result["status"] == "OK"
    assert result["sourceId"] == "equifax-instant-client-insights-v3"
    assert result["verificationId"]
    assert result["retrievedAt"]
    assert result["rawIncome"] == _SUCCESS
    lookup.assert_called_once_with(
        {
            "identity": {**identity, "clientTrackingId": result["verificationId"]},
            "organizationId": "example-organization",
            "programs": ["SNAP"],
            "productCodes": ["SSV36"],
        }
    )


def test_same_program_can_choose_a_new_window(client: Client, lookup: Mock) -> None:
    assert _post(client, {"identity": _SSN, "productCodes": ["SSV03"]}).status_code == 200
    assert _post(client, {"identity": _SSN, "productCodes": ["SSVSA"]}).status_code == 200
    assert [call.args[0]["productCodes"] for call in lookup.call_args_list] == [
        ["SSV03"],
        ["SSVSA"],
    ]


def test_another_mapped_program_can_use_the_adapter(client: Client, lookup: Mock) -> None:
    headers = {**_HEADERS, "Authorization": "Bearer other-client"}
    assert _post(client, headers=headers).status_code == 200
    lookup.assert_called_once()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"identity": {"socialSecurityNumber": "1234"}, "productCodes": ["SSV06"]},
        {"identity": {"name": _NAME_ADDRESS["name"]}, "productCodes": ["SSV06"]},
        {
            "identity": {**_NAME_ADDRESS, "dateOfBirth": {**_BIRTH_DATE, "month": "13"}},
            "productCodes": ["SSV06"],
        },
        {
            "identity": {**_NAME_ADDRESS, "addresses": [{**_ADDRESS, "state": "ZZ"}]},
            "productCodes": ["SSV06"],
        },
        {
            "identity": {**_NAME_ADDRESS, "name": {"firstName": "123", "lastName": "Applicant"}},
            "productCodes": ["SSV06"],
        },
        {
            "identity": {**_NAME_ADDRESS, "addresses": [{**_ADDRESS, "streetAddress": "  "}]},
            "productCodes": ["SSV06"],
        },
        {
            "identity": {
                **_NAME_ADDRESS,
                "addresses": [{**_ADDRESS, "type": "Current"}] * 2,
            },
            "productCodes": ["SSV06"],
        },
        {"identity": _SSN, "productCodes": ["ENROLL"]},
        {"identity": _SSN, "productCodes": []},
        {"identity": _SSN, "productCodes": ["SSV03", "SSV06"]},
        {"identity": _SSN, "productCodes": "SSV03"},
        {"identity": _SSN, "productCodes": ["SSV06"], "organizationId": "caller-value"},
        {"identity": _SSN, "productCodes": ["SSV06"], "programs": ["HUD"]},
    ],
)
def test_invalid_request_stops_before_equifax(
    client: Client, lookup: Mock, payload: dict[str, object]
) -> None:
    response = _post(client, payload)
    assert response.status_code == 400
    assert response.json()["code"] == ErrorCode.INVALID_REQUEST
    lookup.assert_not_called()


@pytest.mark.parametrize(
    ("headers", "status", "code"),
    [
        ({"Correlation-Id": _CORRELATION_ID}, 401, ErrorCode.AUTHENTICATION_REQUIRED),
        ({**_HEADERS, "Authorization": "Bearer unmapped-client"}, 403, ErrorCode.FORBIDDEN),
        ({**_HEADERS, "Authorization": "Bearer wrong-scope"}, 403, ErrorCode.FORBIDDEN),
        ({"Authorization": _HEADERS["Authorization"]}, 400, ErrorCode.MISSING_CORRELATION_ID),
    ],
)
def test_auth_and_correlation_stop_before_equifax(
    client: Client, lookup: Mock, headers: dict[str, str], status: int, code: ErrorCode
) -> None:
    response = _post(client, headers=headers)
    assert response.status_code == status
    assert response.json()["code"] == code
    lookup.assert_not_called()


def test_response_selects_only_income_employment_and_notice_fields(
    client: Client, lookup: Mock
) -> None:
    income = {
        "employee": {"positionTitle": "Example position"},
        **_EMPLOYER_RECORD,
        "fcra": {
            "disputes": [
                {
                    "fcraDisclaimer": "Disputed employment data.",
                    "disputeFields": [
                        {
                            "fieldName": "grossEarnings",
                            "fieldKeys": [{"keyName": "paycheckPayDate", "keyValue": "2026-11-15"}],
                        }
                    ],
                }
            ]
        },
    }
    result_section = {
        "productDisclaimer": "Example notice.",
        "socialServiceResponses": [income, _EMPLOYER_RECORD],
    }
    discarded = "outside-income-and-employment"
    lookup.return_value = (
        200,
        {
            "transactionId": "test-transaction",
            "accountInformation": {"data": discarded},
            "incarcerationInformation": {"data": discarded},
            "personInformation": {"data": discarded},
            "educationVerification": {"data": discarded},
            "identity": {"socialSecurityNumber": discarded},
            "socialServiceTransactionResponse": {
                **result_section,
                "socialServiceResponses": [
                    {
                        **income,
                        "employee": {"positionTitle": "Example position", "ssn": discarded},
                        "socialServiceBenefits": {"data": discarded},
                        "benefitsDateNextOpenEnrollment": discarded,
                        "workersCompensation": {"data": discarded},
                        "futureField": discarded,
                    },
                    _EMPLOYER_RECORD,
                ],
            },
        },
    )

    response = _post(client)
    assert response.status_code == 200
    assert response.json()["rawIncome"] == {
        "transactionId": "test-transaction",
        "socialServiceTransactionResponse": result_section,
    }


@pytest.mark.parametrize(
    ("status", "response_body"),
    [
        (200, {"socialServiceTransactionResponse": {"error": {"statusCode": "3001"}}}),
        (404, {"efxErrorCode": 3001}),
    ],
)
def test_definitive_no_match_completes_after_one_lookup(
    client: Client, lookup: Mock, status: int, response_body: dict[str, object]
) -> None:
    lookup.return_value = (status, response_body)
    response = _post(client)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "NO_DATA"
    assert result["rawIncome"] is None
    assert result["retrievedAt"] is None
    lookup.assert_called_once()


@pytest.mark.parametrize(
    ("status", "response_body"),
    [
        (200, {"socialServiceTransactionResponse": {"socialServiceResponses": []}}),
        (
            200,
            {
                "socialServiceTransactionResponse": {
                    "socialServiceResponses": [{"employer": {"name1": None}}]
                }
            },
        ),
        (200, {"incarcerationInformation": {"data": "not-income"}}),
        (200, {"socialServiceTransactionResponse": {"error": {"statusCode": "3002"}}}),
        (200, None),
        (400, {"efxErrorCode": "400", "description": "raw-vendor-error"}),
        (404, {"efxErrorCode": "404"}),
    ],
)
def test_unusable_result_is_a_safe_error_without_retry(
    client: Client, lookup: Mock, status: int, response_body: dict[str, object] | None
) -> None:
    lookup.return_value = (status, response_body)
    response = _post(client)
    assert response.status_code == 502
    assert response.json()["code"] == ErrorCode.INVALID_SOURCE_RESPONSE
    assert b"raw-vendor-error" not in response.content
    lookup.assert_called_once()


def _no_match_with(records: object) -> dict[str, object]:
    return {
        "socialServiceTransactionResponse": {
            "error": {"statusCode": "3001"},
            "socialServiceResponses": records,
        }
    }


def test_sandbox_records_beside_no_match_code_return_selected_income(
    client: Client, lookup: Mock
) -> None:
    discarded = "outside-income-and-employment"
    lookup.return_value = (
        200,
        {
            "transactionId": "test-transaction",
            "personInformation": {"data": discarded},
            "socialServiceTransactionResponse": {
                "statusSeverity": "INFO",
                "error": {"statusCode": "3001"},
                "socialServiceResponses": [{**_EMPLOYER_RECORD, "futureField": discarded}],
            },
        },
    )

    response = _post(client)

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "OK"
    assert result["rawIncome"] == _SUCCESS
    lookup.assert_called_once()


@pytest.mark.parametrize(
    ("equifax_api", "status", "response_body"),
    [
        pytest.param("test", 200, _no_match_with([_EMPLOYER_RECORD]), id="test"),
        pytest.param("production", 200, _no_match_with([_EMPLOYER_RECORD]), id="production"),
        pytest.param("sandbox", 404, _no_match_with([_EMPLOYER_RECORD]), id="sandbox-404"),
        pytest.param("sandbox", 503, _no_match_with([_EMPLOYER_RECORD]), id="sandbox-503"),
        pytest.param(
            "sandbox",
            200,
            {
                "efxErrorCode": "3001",
                "socialServiceTransactionResponse": {"socialServiceResponses": [_EMPLOYER_RECORD]},
            },
            id="sandbox-top-level-code",
        ),
        pytest.param(
            "sandbox",
            200,
            {**_no_match_with([_EMPLOYER_RECORD]), "efxErrorCode": "3001"},
            id="sandbox-both-codes",
        ),
        pytest.param(
            "sandbox",
            200,
            {
                "socialServiceTransactionResponse": {
                    "statusSeverity": "ERROR",
                    "error": {"statusCode": "3001"},
                    "socialServiceResponses": [_EMPLOYER_RECORD],
                }
            },
            id="sandbox-error-severity",
        ),
        pytest.param("sandbox", 200, _no_match_with("not-a-list"), id="malformed-records"),
        pytest.param(
            "sandbox",
            200,
            _no_match_with([{"historicalPayPeriodSummary": "not-a-list"}]),
            id="invalid-field",
        ),
        pytest.param(
            "sandbox", 200, _no_match_with([{"employer": {"name1": None}}]), id="unusable-record"
        ),
        pytest.param(
            "sandbox", 200, _no_match_with([{"futureField": "unselected"}]), id="unselected-only"
        ),
    ],
    indirect=["equifax_api"],
)
def test_records_beside_no_match_code_are_invalid_unless_sandbox_success(
    client: Client,
    lookup: Mock,
    status: int,
    response_body: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger(_APP)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    lookup.return_value = (status, response_body)

    response = _post(client)

    assert response.status_code == 502
    assert response.json()["code"] == ErrorCode.INVALID_SOURCE_RESPONSE
    lookup.assert_called_once()
    failures = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.eligibility.request_failed"
    ]
    assert {getattr(record, "ivaas.source.http.status_code") for record in failures} == {status}
    assert all(not hasattr(record, "http.response.status_code") for record in failures)
    assert "Example Employer" not in caplog.text


@pytest.mark.parametrize(
    ("vendor_status", "body", "status", "code"),
    [
        (401, None, 503, ErrorCode.SOURCE_UNAVAILABLE),
        (429, None, 503, ErrorCode.SOURCE_UNAVAILABLE),
        (503, None, 503, ErrorCode.SOURCE_UNAVAILABLE),
        (200, {"efxErrorCode": "1001"}, 503, ErrorCode.SOURCE_UNAVAILABLE),
        (504, None, 504, ErrorCode.SOURCE_TIMEOUT),
    ],
)
def test_shared_retry_limit(
    client: Client,
    lookup: Mock,
    vendor_status: int,
    body: dict[str, object] | None,
    status: int,
    code: ErrorCode,
) -> None:
    lookup.return_value = (vendor_status, body)
    response = _post(client)
    assert response.status_code == status
    assert response.json()["code"] == code
    assert lookup.call_count == 3


def test_open_breaker_skips_the_equifax_call(client: Client, lookup: Mock) -> None:
    lookup.return_value = (503, None)
    _post(client)
    _post(client)
    assert lookup.call_count == 5

    response = _post(client)
    assert response.status_code == 503
    assert response.json()["code"] == ErrorCode.SOURCE_UNAVAILABLE
    assert lookup.call_count == 5


def test_retry_logs_omit_credentials_and_subject_data(
    client: Client,
    equifax_api: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    oauth_value = "synthetic-bearer-value"
    vendor_description = "synthetic-private-vendor-description"
    exchange = Mock(return_value=(200, {"access_token": oauth_value, "expires_in": 3600}))
    transaction_ids = ["attempt-1", "attempt-2", "attempt-3"]
    request = Mock(
        side_effect=[
            (503, {"transactionId": transaction_id, "description": vendor_description})
            for transaction_id in transaction_ids
        ]
    )
    clock = Mock()
    clock.monotonic.return_value = 5.0
    clock.monotonic_ns.side_effect = [1_000_000_000, 4_852_000_000]
    monkeypatch.setattr(oauth, "time", clock)
    monkeypatch.setattr(oauth, "send", exchange)
    monkeypatch.setattr(equifax_client, "send", request)
    monkeypatch.setattr(logging.getLogger("ivaas_core"), "handlers", [caplog.handler])
    logger = logging.getLogger(_APP)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    caplog.set_level(logging.INFO, logger=_APP)

    response = _post(client)

    assert response.status_code == 503
    exchange.assert_called_once()
    assert request.call_count == 3
    formatter = JsonLogFormatter()
    logs = "\n".join(formatter.format(record) for record in caplog.records)
    assert "attempt 3 of 3 failed" in logs
    records = [json.loads(line) for line in logs.splitlines()]
    events = {record.get("event.name"): record for record in records}
    assert {
        "equifax.oauth.token_fetch_started",
        "equifax.oauth.token_fetched",
        "equifax.oauth.token_reused",
        "equifax.eligibility.request_started",
        "equifax.eligibility.request_failed",
    } <= events.keys()
    assert events["equifax.oauth.token_fetched"]["duration_ms"] == 3852
    assert "duration_ms" not in events["equifax.oauth.token_reused"]
    assert events["income_verification.source.completed"]["ivaas.source.status"] == "UNAVAILABLE"
    responses = [
        record
        for record in records
        if record.get("event.name") == "equifax.eligibility.response_received"
    ]
    assert [record["ivaas.source.transaction.id"] for record in responses] == transaction_ids
    assert all(record["ivaas.source.http.status_code"] == 503 for record in responses)
    for sensitive in (
        _SSN["socialSecurityNumber"],
        oauth_value,
        vendor_description,
        _CLIENT_CREDENTIAL,
    ):
        assert sensitive not in logs
        assert sensitive not in response.content.decode()


def _terminal_failure(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    formatter = JsonLogFormatter()
    logs: list[dict[str, object]] = [
        json.loads(formatter.format(record)) for record in caplog.records
    ]
    return [log for log in logs if log.get("event.name") == _TERMINAL_FAILURE][-1]


@pytest.mark.parametrize(
    ("token_reply", "lookup_reply", "stage", "source_status", "status"),
    [
        pytest.param((200, {"token_type": "Bearer"}), None, "token", 200, 502, id="token"),
        pytest.param(_TOKEN_REPLY, (503, None), "eligibility", 503, 503, id="retryable"),
        pytest.param(
            _TOKEN_REPLY,
            (200, {**_no_match_with([_EMPLOYER_RECORD]), "efxErrorCode": "3001"}),
            "eligibility",
            200,
            502,
            id="contradictory",
        ),
    ],
)
def test_terminal_error_log_names_the_failed_equifax_stage(
    client: Client,
    equifax_api: None,
    token_reply: tuple[int, dict[str, object]],
    lookup_reply: tuple[int, dict[str, object] | None] | None,
    stage: str,
    source_status: int,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    lookup = Mock(return_value=lookup_reply)
    monkeypatch.setattr(oauth, "send", Mock(return_value=token_reply))
    monkeypatch.setattr(equifax_client, "send", lookup)
    monkeypatch.setattr(logging.getLogger("ivaas_core"), "handlers", [caplog.handler])

    response = _post(client)

    assert response.status_code == status
    assert lookup.called == (stage == "eligibility")
    failure = _terminal_failure(caplog)
    assert failure["ivaas.source.stage"] == stage
    assert failure["ivaas.source.http.status_code"] == source_status
    assert failure["http.response.status_code"] == status
    formatter = JsonLogFormatter()
    logs = "\n".join(formatter.format(record) for record in caplog.records)
    for sensitive in (
        _SSN["socialSecurityNumber"],
        _BEARER_VALUE,
        _CLIENT_CREDENTIAL,
        "Example Employer",
    ):
        assert sensitive not in logs


def test_open_breaker_error_log_has_no_stale_source_diagnostics(
    client: Client,
    equifax_api: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    lookup = Mock(return_value=(503, None))
    monkeypatch.setattr(oauth, "send", Mock(return_value=_TOKEN_REPLY))
    monkeypatch.setattr(equifax_client, "send", lookup)
    monkeypatch.setattr(logging.getLogger("ivaas_core"), "handlers", [caplog.handler])

    _post(client)
    caplog.clear()
    # The fifth Equifax failure, during the second request, opens the breaker.
    _post(client)
    tripping = _terminal_failure(caplog)
    caplog.clear()
    response = _post(client)
    open_breaker = _terminal_failure(caplog)

    assert lookup.call_count == 5
    assert response.status_code == 503
    assert tripping["ivaas.source.stage"] == "eligibility"
    assert tripping["ivaas.source.http.status_code"] == 503
    assert open_breaker["http.response.status_code"] == 503
    assert "ivaas.source.stage" not in open_breaker
    assert "ivaas.source.http.status_code" not in open_breaker


def test_generated_adapter_contract(client: Client, lookup: Mock) -> None:
    response = client.get(f"{_PREFIX}/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    operation = schema["paths"][f"{_PREFIX}/eligibility"]["post"]
    assert operation["security"] == [{"ProgramOAuth2ClientCredentials": [REQUIRED_SCOPE]}]
    assert {"200", "400", "401", "403", "500", "502", "503", "504"} <= operation["responses"].keys()
    assert "Correlation-Id" in operation["responses"]["200"]["headers"]
    assert "NO_DATA" in operation["description"]
    models = schema["components"]["schemas"]
    request = models["EligibilityRequest"]["properties"]
    assert request["productCodes"]["minItems"] == request["productCodes"]["maxItems"] == 1
    assert "dateOfBirth" not in models["NameAndAddressIdentity"]["required"]
    assert "socialServiceTransactionResponse" in models["EquifaxRawIncome"]["properties"]
    lookup.assert_not_called()
