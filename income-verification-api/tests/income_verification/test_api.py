import asyncio
import json
import logging
from collections.abc import Awaitable, Iterator
from datetime import datetime
from io import StringIO
from typing import Any, cast
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory
from example_adapter import ExampleAdapter
from ivaas_core import (
    IncomeSourceError,
    SourceResponseInvalid,
    SourceTimeout,
    SourceUnavailable,
    SubjectNotFound,
    UnsupportedLookbackPeriod,
)
from ivaas_core.api import (
    ERRORS,
    ErrorCode,
    LogField,
    RequestContextFilter,
    RequestContextMiddleware,
    set_application_id,
    set_verification_id,
    set_webhook_request_id,
)
from ivaas_core.api.request_context import set_client_log_context, set_program_log_context

from income_verification.log_redaction import JsonLogFormatter
from tests.income_verification.security.authentication_test_support import (
    TEST_ACCESS_TOKEN,
    TEST_CLIENT_ID,
    TEST_PROGRAM_ID,
)

pytestmark = pytest.mark.usefixtures("configured_api_authentication", "example_adapter_api")

CORRELATION_ID = "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:APP-2026-004471"
API_ROOT = "/api"
INCOME_VERIFICATION_PATH = f"{API_ROOT}/example/v1/income-verification"


def authenticated_headers(**headers: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {TEST_ACCESS_TOKEN}",
        **headers,
    }


def valid_request() -> dict[str, object]:
    return {
        "ssn": "000000000",
        "lookbackPeriod": {
            "startDate": "2026-01-01",
            "endDate": "2026-06-30",
        },
    }


def post_verification(client: Client, payload: object) -> Any:
    return client.post(
        INCOME_VERIFICATION_PATH,
        data=json.dumps(payload),
        content_type="application/json",
        headers=authenticated_headers(**{"Correlation-Id": CORRELATION_ID}),
    )


def assert_error_response(response: Any, code: ErrorCode, *, echoes_correlation_id: bool) -> None:
    definition = ERRORS[code]
    assert response.status_code == definition.status_code
    assert response.json() == {"code": code.value, "message": definition.message}
    if echoes_correlation_id:
        assert response.headers["Correlation-Id"] == CORRELATION_ID
    else:
        assert "Correlation-Id" not in response.headers


@pytest.fixture
def captured_income_verification_logs() -> Iterator[StringIO]:
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RequestContextFilter())
    handler.setFormatter(JsonLogFormatter())
    loggers = [
        logging.getLogger("example_adapter.api"),
        logging.getLogger("income_verification"),
        logging.getLogger("ivaas_core.api.errors"),
        logging.getLogger("ivaas_core.api.request_context"),
    ]
    original_state = [(logger.handlers, logger.level, logger.propagate) for logger in loggers]
    for logger in loggers:
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
    try:
        yield stream
    finally:
        for logger, (handlers, level, propagate) in zip(loggers, original_state, strict=True):
            logger.handlers = handlers
            logger.setLevel(level)
            logger.propagate = propagate


def _rejection_log(stream: StringIO) -> dict[str, Any]:
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    return next(r for r in records if r.get("event.name") == "income_verification.request.rejected")


def test_health_endpoint(client: Client) -> None:
    response = client.get(f"{API_ROOT}/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unmatched_request_logs_status_without_raw_path(
    client: Client, captured_income_verification_logs: StringIO
) -> None:
    response = client.get("/unmatched/sensitive-value")

    assert response.status_code == 404
    record = json.loads(captured_income_verification_logs.getvalue())
    assert record["message"] == "Request completed"
    assert record["http.response.status_code"] == 404
    assert "url.path" not in record


def test_accepts_verification_request(client: Client) -> None:
    with patch("example_adapter.api.logger") as logger:
        response = post_verification(client, valid_request())

    assert response.status_code == 200
    assert response.headers["Correlation-Id"] == CORRELATION_ID
    body = response.json()
    assert UUID(body["verificationId"]).version == 4
    assert datetime.fromisoformat(body.pop("retrievedAt")).tzinfo is not None
    body.pop("verificationId")
    assert body == {"sourceId": ExampleAdapter.source_id, "status": "OK", "rawIncome": {}}
    logger.info.assert_called_once_with(
        "income verification request accepted",
        extra={
            LogField.EVENT_NAME.value: "income_verification.request.accepted",
            LogField.HTTP_REQUEST_METHOD.value: "POST",
            LogField.URL_PATH.value: INCOME_VERIFICATION_PATH,
        },
    )


def test_lookup_without_data_is_successful(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ExampleAdapter, "verify", MagicMock(side_effect=SubjectNotFound()))

    response = post_verification(client, valid_request())

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "NO_DATA"
    assert body["retrievedAt"] is None
    assert body["rawIncome"] is None


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (UnsupportedLookbackPeriod, ErrorCode.INVALID_LOOKBACK_PERIOD),
        (SourceResponseInvalid, ErrorCode.INVALID_SOURCE_RESPONSE),
        (SourceUnavailable, ErrorCode.SOURCE_UNAVAILABLE),
        (SourceTimeout, ErrorCode.SOURCE_TIMEOUT),
        (IncomeSourceError, ErrorCode.INTERNAL_ERROR),
    ],
)
def test_source_failure_uses_the_http_error_contract(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
    captured_income_verification_logs: StringIO,
    failure: type[IncomeSourceError],
    code: ErrorCode,
) -> None:
    sentinel = "sensitive source failure detail"
    monkeypatch.setattr(ExampleAdapter, "verify", MagicMock(side_effect=failure(sentinel)))

    response = post_verification(client, valid_request())

    assert_error_response(response, code, echoes_correlation_id=True)
    emitted = captured_income_verification_logs.getvalue()
    records = [json.loads(line) for line in emitted.splitlines()]
    completed = next(r for r in records if r["message"] == "Request completed")
    assert completed["http.response.status_code"] == response.status_code
    assert "event.name" not in completed
    assert sentinel not in emitted


def test_rejects_malformed_full_ssn(client: Client) -> None:
    payload = valid_request()
    payload["ssn"] = "99999PII9"

    response = post_verification(client, payload)

    assert_error_response(response, ErrorCode.INVALID_SSN_FORMAT, echoes_correlation_id=True)


def test_rejects_missing_correlation_id(client: Client) -> None:
    with patch("ivaas_core.api.errors.logger") as logger:
        response = client.post(
            INCOME_VERIFICATION_PATH,
            data=json.dumps(valid_request()),
            content_type="application/json",
            headers=authenticated_headers(),
        )

    assert_error_response(response, ErrorCode.MISSING_CORRELATION_ID, echoes_correlation_id=False)
    logger.warning.assert_called_once_with(
        "income verification request rejected",
        extra={
            LogField.EVENT_NAME.value: "income_verification.request.rejected",
            LogField.ERROR_TYPE.value: "validation_error",
            LogField.ERROR_CODE.value: ErrorCode.MISSING_CORRELATION_ID.value,
            LogField.HTTP_REQUEST_METHOD.value: "POST",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 400,
            LogField.URL_PATH.value: INCOME_VERIFICATION_PATH,
            LogField.VALIDATION_ERROR_COUNT.value: 1,
            LogField.VALIDATION_ERRORS.value: [{"field": "Correlation-Id", "reason": "missing"}],
        },
    )


def test_rejects_malformed_correlation_id_without_echoing_or_retaining_it(
    client: Client,
    captured_income_verification_logs: StringIO,
) -> None:
    malformed_correlation_id = "SENTINEL-MALFORMED-CORRELATION-ID"
    response = client.post(
        INCOME_VERIFICATION_PATH,
        data=json.dumps(valid_request()),
        content_type="application/json",
        headers=authenticated_headers(**{"Correlation-Id": malformed_correlation_id}),
    )

    assert_error_response(response, ErrorCode.INVALID_CORRELATION_ID, echoes_correlation_id=False)
    record = _rejection_log(captured_income_verification_logs)
    assert record["error.code"] == ErrorCode.INVALID_CORRELATION_ID
    assert "ivaas.correlation.id" not in record
    assert malformed_correlation_id not in captured_income_verification_logs.getvalue()


def test_accepts_correlation_id_without_client_ref(client: Client) -> None:
    uuid__only_correlation_id = CORRELATION_ID.split(":")[0]
    response = client.post(
        INCOME_VERIFICATION_PATH,
        data=json.dumps(valid_request()),
        content_type="application/json",
        headers=authenticated_headers(**{"Correlation-Id": uuid__only_correlation_id}),
    )

    assert response.status_code == 200
    assert response.headers["Correlation-Id"] == uuid__only_correlation_id


def test_logs_validation_count_without_rejected_value(
    client: Client,
    captured_income_verification_logs: StringIO,
) -> None:
    rejected_ssn = "sensitive-ssn-value" * 20
    payload = valid_request()
    payload["ssn"] = rejected_ssn

    response = post_verification(client, payload)

    assert response.status_code == 400
    record = _rejection_log(captured_income_verification_logs)
    assert record["event.name"] == "income_verification.request.rejected"
    assert record["error.type"] == "validation_error"
    assert record["error.code"] == ErrorCode.INVALID_SSN_FORMAT
    assert record["validation.error.count"] == 1
    assert record["validation.errors"] == [{"field": "ssn", "reason": "invalid"}]
    assert record["http.request.method"] == "POST"
    assert record["url.path"] == INCOME_VERIFICATION_PATH
    assert record["ivaas.correlation.id"] == CORRELATION_ID
    assert rejected_ssn not in captured_income_verification_logs.getvalue()


def test_stdout_is_structured_and_request_context_does_not_leak(
    client: Client,
    captured_income_verification_logs: StringIO,
) -> None:
    payload = valid_request()
    payload["ssn"] = "000000001"

    with patch("ivaas_core.api.request_context.monotonic_ns", side_effect=[0, 5_106_000_000]):
        response = post_verification(client, payload)
    logging.getLogger("income_verification.test").info(
        "outside request context",
        extra={
            LogField.EVENT_NAME.value: "outside_request.test",
            "custom_count": 2,
            "custom_details": {"status": "ok"},
            "request": "raw-sensitive-request",
            "request_payload": {"firstName": "never-serialize-this"},
        },
    )

    assert response.status_code == 200
    records = [
        json.loads(line) for line in captured_income_verification_logs.getvalue().splitlines()
    ]
    events = {record.get("event.name"): record for record in records}
    accepted = events["income_verification.request.accepted"]
    completed = next(r for r in records if r["message"] == "Request completed")
    outside_request = events["outside_request.test"]
    assert accepted["level"] == "INFO"
    assert accepted["logger"] == "example_adapter.api"
    assert accepted["message"] == "income verification request accepted"
    assert accepted["event.name"] == "income_verification.request.accepted"
    assert accepted["ivaas.correlation.id"] == CORRELATION_ID
    assert accepted["auth.client.id"] == TEST_CLIENT_ID
    assert accepted["ivaas.program.id"] == TEST_PROGRAM_ID
    assert "ivaas.application.id" not in accepted
    assert accepted["ivaas.verification.id"] == response.json()["verificationId"]
    assert accepted["timestamp"].endswith("Z")

    assert "event.name" not in completed
    assert completed["http.response.status_code"] == response.status_code
    assert completed["ivaas.request.duration_ms"] == 5106
    assert completed["http.request.method"] == "POST"
    assert completed["url.path"] == INCOME_VERIFICATION_PATH
    assert completed["ivaas.correlation.id"] == CORRELATION_ID
    assert completed["auth.client.id"] == TEST_CLIENT_ID
    assert completed["ivaas.program.id"] == TEST_PROGRAM_ID
    assert completed["ivaas.verification.id"] == response.json()["verificationId"]

    assert outside_request["message"] == "outside request context"
    assert outside_request["event.name"] == "outside_request.test"
    assert "custom_count" not in outside_request
    assert "custom_details" not in outside_request
    assert "ivaas.correlation.id" not in outside_request
    assert "auth.client.id" not in outside_request
    assert "ivaas.program.id" not in outside_request
    assert "ivaas.application.id" not in outside_request
    assert "ivaas.verification.id" not in outside_request

    serialized_records = json.dumps(records)
    assert "000000001" not in serialized_records
    assert "raw-sensitive-request" not in serialized_records
    assert "never-serialize-this" not in serialized_records


def test_downstream_logs_inherit_verification_context(client: Client) -> None:
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RequestContextFilter())
    handler.setFormatter(JsonLogFormatter())
    downstream_loggers = [
        logging.getLogger("example_adapter"),
        logging.getLogger("ivaas_core.adapter"),
    ]
    original_state = [(logger.handlers, logger.level) for logger in downstream_loggers]
    for logger in downstream_loggers:
        logger.handlers = [handler]
        # The example adapter's logger is unconfigured in tests, so it inherits WARNING.
        logger.setLevel(logging.INFO)

    try:
        response = post_verification(client, valid_request())
    finally:
        for logger, (handlers, level) in zip(downstream_loggers, original_state, strict=True):
            logger.handlers = handlers
            logger.setLevel(level)

    assert response.status_code == 200
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    for logger in downstream_loggers:
        # Any record from the logger will do; one is enough to prove the context is inherited.
        record = next(r for r in records if r["logger"].startswith(logger.name))
        assert record["ivaas.correlation.id"] == CORRELATION_ID
        assert record["auth.client.id"] == TEST_CLIENT_ID
        assert record["ivaas.program.id"] == TEST_PROGRAM_ID
        assert "ivaas.application.id" not in record
        assert record["ivaas.verification.id"] == response.json()["verificationId"]


def test_webhook_request_id_context_is_request_scoped(
    captured_income_verification_logs: StringIO,
) -> None:
    logger = logging.getLogger("income_verification.test")

    def get_response(request: HttpRequest) -> HttpResponse:
        set_webhook_request_id("test-webhook-request")
        logger.info("inside request")
        return HttpResponse()

    RequestContextMiddleware(get_response)(RequestFactory().get("/webhook"))
    logger.info("outside request")

    emitted = captured_income_verification_logs.getvalue()
    records = [json.loads(line) for line in emitted.splitlines()]
    messages = {record["message"]: record for record in records}
    assert messages["inside request"]["webhook_request_id"] == "test-webhook-request"
    completed = messages["Request completed"]
    assert completed["webhook_request_id"] == "test-webhook-request"
    assert completed["http.response.status_code"] == 200
    assert "ivaas.verification.id" not in completed
    assert "event.name" not in completed
    assert "webhook_request_id" not in messages["outside request"]


def test_async_request_context_is_isolated_between_concurrent_requests(
    captured_income_verification_logs: StringIO,
) -> None:
    context_by_path = {
        "/one": ("client-one", "program-one", "application-one", "verification-one"),
        "/two": ("client-two", "program-two", "application-two", "verification-two"),
    }

    async def get_response(request: HttpRequest) -> HttpResponse:
        await asyncio.sleep(0)
        client_id, program_id, application_id, verification_id = context_by_path[request.path]
        set_client_log_context(client_id)
        set_program_log_context(program_id)
        set_application_id(application_id)
        set_verification_id(verification_id)
        await asyncio.sleep(0)
        logging.getLogger("income_verification.concurrent").info("concurrent request")
        return HttpResponse()

    middleware = RequestContextMiddleware(get_response)
    request_factory = RequestFactory()
    requests = [
        request_factory.get(
            "/one",
            headers={
                "Correlation-Id": "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:one",
            },
        ),
        request_factory.get(
            "/two",
            headers={
                "Correlation-Id": "4b459959-cdd4-4a77-ae2f-56b57c012028:two",
            },
        ),
    ]

    async def run_requests() -> None:
        await asyncio.gather(
            *(cast(Awaitable[HttpResponse], middleware(request)) for request in requests)
        )

    asyncio.run(run_requests())
    logging.getLogger("income_verification.concurrent").info("after concurrent requests")

    records = [
        json.loads(line) for line in captured_income_verification_logs.getvalue().splitlines()
    ]
    completed = [record for record in records if record["message"] == "Request completed"]
    assert {record["ivaas.verification.id"] for record in completed} == {
        "verification-one",
        "verification-two",
    }
    assert all(record["http.response.status_code"] == 200 for record in completed)
    request_records = {
        record["ivaas.application.id"]: record
        for record in records
        if record["message"] == "concurrent request"
    }
    assert request_records["application-one"]["ivaas.correlation.id"].endswith(":one")
    assert request_records["application-one"]["auth.client.id"] == "client-one"
    assert request_records["application-one"]["ivaas.program.id"] == "program-one"
    assert request_records["application-one"]["ivaas.verification.id"] == "verification-one"
    assert request_records["application-two"]["ivaas.correlation.id"].endswith(":two")
    assert request_records["application-two"]["auth.client.id"] == "client-two"
    assert request_records["application-two"]["ivaas.program.id"] == "program-two"
    assert request_records["application-two"]["ivaas.verification.id"] == "verification-two"
    outside_request = next(r for r in records if r["message"] == "after concurrent requests")
    assert "ivaas.correlation.id" not in outside_request
    assert "auth.client.id" not in outside_request
    assert "ivaas.program.id" not in outside_request
    assert "ivaas.application.id" not in outside_request
    assert "ivaas.verification.id" not in outside_request


def test_rejects_reversed_lookback_period(client: Client) -> None:
    payload = valid_request()
    payload["lookbackPeriod"] = {
        "startDate": "2026-06-30",
        "endDate": "2026-01-01",
    }

    response = post_verification(client, payload)

    assert_error_response(response, ErrorCode.INVALID_LOOKBACK_PERIOD, echoes_correlation_id=True)


@pytest.mark.parametrize(
    ("case", "sentinels"),
    [
        ("ssn", ("SENTINEL-SSN-98765",)),
        ("lookbackPeriod", ("2099-12-31", "1901-01-01")),
    ],
)
def test_rejected_request_logs_exclude_user_values(
    client: Client,
    captured_income_verification_logs: StringIO,
    case: str,
    sentinels: tuple[str, ...],
) -> None:
    payload = valid_request()
    if case == "lookbackPeriod":
        payload[case] = {"startDate": sentinels[0], "endDate": sentinels[1]}
    else:
        payload[case] = f"{sentinels[0]}\x00"

    response = post_verification(client, payload)

    assert response.status_code == 400
    emitted = captured_income_verification_logs.getvalue()
    record = _rejection_log(captured_income_verification_logs)
    assert record["event.name"] == "income_verification.request.rejected"
    assert record["error.type"] == "validation_error"
    assert record["http.request.method"] == "POST"
    assert record["http.response.status_code"] == 400
    assert record["url.path"] == INCOME_VERIFICATION_PATH
    assert record["ivaas.correlation.id"] == CORRELATION_ID
    assert record["validation.error.count"] >= 1
    assert all(set(error) == {"field", "reason"} for error in record["validation.errors"])
    assert "exception" not in record
    assert "stack" not in record
    for sentinel in sentinels:
        assert sentinel not in emitted


def test_multiple_validation_failures_use_fallback_without_logging_values(
    client: Client,
    captured_income_verification_logs: StringIO,
) -> None:
    sentinels = (
        "SENTINEL-MULTI-SSN",
        "SENTINEL-MULTI-DATE",
    )
    payload = valid_request()
    payload["ssn"] = sentinels[0]
    payload["lookbackPeriod"] = {"startDate": sentinels[1], "endDate": "2026-06-30"}

    response = post_verification(client, payload)

    assert_error_response(response, ErrorCode.INVALID_REQUEST, echoes_correlation_id=True)
    emitted = captured_income_verification_logs.getvalue()
    record = _rejection_log(captured_income_verification_logs)
    assert record["error.code"] == ErrorCode.INVALID_REQUEST
    assert record["validation.error.count"] == 2
    assert all(sentinel not in emitted for sentinel in sentinels)


def test_rejects_malformed_json(client: Client) -> None:
    response = client.post(
        INCOME_VERIFICATION_PATH,
        data="{",
        content_type="application/json",
        headers=authenticated_headers(**{"Correlation-Id": CORRELATION_ID}),
    )

    assert_error_response(response, ErrorCode.INVALID_REQUEST, echoes_correlation_id=True)


def test_openapi_exposes_versioned_income_verification_path(client: Client) -> None:
    schema = client.get(f"{API_ROOT}/example/v1/openapi.json").json()

    assert schema["info"]["version"] == "v1"
    assert schema["info"]["title"] == "Example Income Verification API"
    assert INCOME_VERIFICATION_PATH in schema["paths"]
    assert f"{API_ROOT}/health" not in schema["paths"]
    request_schema = schema["components"]["schemas"]["VerificationRequest"]
    assert set(request_schema["required"]) == {"ssn", "lookbackPeriod"}
    assert set(request_schema["properties"]) == {"ssn", "lookbackPeriod"}
    assert request_schema["properties"]["ssn"]["examples"] == ["000000000"]
    operation = schema["paths"][INCOME_VERIFICATION_PATH]["post"]
    assert {"502", "503", "504"} <= operation["responses"].keys()
    response_schema = schema["components"]["schemas"]["VerificationResponse"]
    assert response_schema["properties"]["status"]["enum"] == ["OK", "NO_DATA"]

    ivaas_spec = client.get(f"{API_ROOT}/openapi.json").json()
    connection = ivaas_spec["paths"]["/api/v1/test-connection"]["get"]
    assert {"502", "504"}.isdisjoint(connection["responses"])
    assert "SOURCE_UNAVAILABLE" not in connection["responses"]["503"]["description"]
    error_code_schema = ivaas_spec["components"]["schemas"]["Error"]["properties"]["code"]
    assert error_code_schema["type"] == "string"
    assert "enum" not in error_code_schema


def test_openapi_documentation_endpoint(client: Client) -> None:
    assert client.get(f"{API_ROOT}/docs").status_code == 200
    assert client.get(f"{API_ROOT}/example/v1/docs").status_code == 200


def test_unexpected_adapter_error_returns_500(client: Client) -> None:
    with patch(
        "example_adapter.ExampleAdapter.verify",
        side_effect=RuntimeError("simulated unexpected failure"),
    ):
        response = post_verification(client, valid_request())

    assert_error_response(
        response,
        ErrorCode.INTERNAL_ERROR,
        echoes_correlation_id=True,
    )
