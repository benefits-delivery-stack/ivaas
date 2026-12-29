"""Check the Equifax OAuth exchange and eligibility lookup client."""

import itertools
import json
import logging
import socket
from collections.abc import Callable, Iterator
from ssl import SSLCertVerificationError
from typing import Any, override
from urllib.parse import parse_qs

import httpx
import pytest
from equifax_instant_client_insights_adapter import oauth, transport
from equifax_instant_client_insights_adapter.client import EquifaxClient
from ivaas_core import IncomeSourceError, SourceResponseInvalid, SourceTimeout, SourceUnavailable

OAUTH_URL = "https://equifax.example/v1/oauth/token"
ELIGIBILITY_URL = "https://equifax.example/business/instantclientinsights/v3/eligibility"
CLIENT_ID = "test-client-id"
CLIENT_CREDENTIAL = "test-client-credential"
PAYLOAD = {"productCodes": ["SSV06"]}

type Reply = httpx.Response | Exception


class FakeEquifax:
    """Answer requests sent through real HTTPX clients, and record each request."""

    def __init__(self) -> None:
        self.replies: list[Reply] = []
        # Answers from the queue by default; a test may answer by request instead.
        self.answer: Callable[[httpx.Request], Reply] = lambda request: self.replies.pop(0)
        self.requests: list[httpx.Request] = []
        self.client_options: list[dict[str, Any]] = []

    def client(self, **options: Any) -> httpx.Client:
        self.client_options.append(options)
        return httpx.Client(transport=httpx.MockTransport(self._handle), **options)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        outcome = self.answer(request)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class UnreadableStream(httpx.SyncByteStream):
    """A response body whose read fails with the given error."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    @override
    def __iter__(self) -> Iterator[bytes]:
        raise self.error


def reply(status: int, body: object) -> httpx.Response:
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return httpx.Response(status, content=content)


def token_reply(issued: str = "first-token") -> httpx.Response:
    return reply(200, {"access_token": issued, "expires_in": "3600"})


def chained(*errors: Exception) -> Exception:
    """Return the first error, caused by the second and so on, as HTTPX raises them."""
    for outer, inner in itertools.pairwise(errors):
        outer.__cause__ = inner
    return errors[0]


def timeouts(seconds: float) -> dict[str, float]:
    """Return HTTPX's per-operation timeouts when one limit applies to all of them."""
    return dict.fromkeys(("connect", "read", "write", "pool"), seconds)


def make_client() -> EquifaxClient:
    return EquifaxClient(
        token_url=OAUTH_URL,
        eligibility_url=ELIGIBILITY_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_CREDENTIAL,
        token_timeout_seconds=4,
        lookup_timeout_seconds=20,
    )


@pytest.fixture
def equifax(monkeypatch: pytest.MonkeyPatch) -> FakeEquifax:
    fake = FakeEquifax()
    monkeypatch.setattr(transport, "Client", fake.client)
    return fake


def test_lookup_requests_token_then_sends_payload_with_it(equifax: FakeEquifax) -> None:
    equifax.replies = [token_reply(), reply(200, {"result": "found"})]

    assert make_client().lookup(PAYLOAD) == (200, {"result": "found"})

    token_request, lookup_request = equifax.requests
    assert token_request.method == "POST"
    assert str(token_request.url) == OAUTH_URL
    assert token_request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert "authorization" not in token_request.headers
    assert parse_qs(token_request.content.decode(), strict_parsing=True) == {
        "client_id": [CLIENT_ID],
        "client_secret": [CLIENT_CREDENTIAL],
        "grant_type": ["client_credentials"],
        "scope": ["https://api.equifax.com/business/instantclientinsights/v3"],
    }
    assert token_request.extensions["timeout"] == timeouts(4)

    assert lookup_request.method == "POST"
    assert str(lookup_request.url) == ELIGIBILITY_URL
    assert lookup_request.headers["authorization"] == "Bearer first-token"
    assert lookup_request.headers["content-type"] == "application/json"
    assert json.loads(lookup_request.content) == PAYLOAD
    assert lookup_request.extensions["timeout"] == timeouts(20)

    # Certificate verification stays on.
    assert not any(options.get("verify") is False for options in equifax.client_options)


@pytest.mark.parametrize(
    ("status", "body", "expected_id"),
    [
        (200, {"transactionId": "test-transaction"}, "test-transaction"),
        (200, {"transactionId": "1234"}, "1234"),
        (200, {"transactionId": "000001234"}, "000001234"),
        (200, {"transactionId": "000-00-1234"}, "000-00-1234"),
        (200, {"transactionId": "a" * 50}, "a" * 50),
        (
            400,
            {
                "additionalErrorDetails": {
                    "errors": [{"transactionId": "validation-1"}, {"transactionId": "validation-1"}]
                }
            },
            "validation-1",
        ),
        (503, b"unavailable", None),
        (200, {}, None),
        (200, {"transactionId": None}, None),
        (200, {"transactionId": 123}, None),
        (200, {"transactionId": "a" * 51}, None),
        (200, {"transactionId": "invalid\nvalue"}, None),
    ],
)
def test_lookup_logs_transaction_ids_matching_the_spec(
    equifax: FakeEquifax,
    status: int,
    body: object,
    expected_id: str | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger(EquifaxClient.__module__)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    equifax.replies = [token_reply(), reply(status, body)]

    with caplog.at_level(logging.INFO, logger=logger.name):
        make_client().lookup(PAYLOAD)

    (response_log,) = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.eligibility.response_received"
    ]
    assert getattr(response_log, "ivaas.source.http.status_code") == status
    if expected_id is None:
        assert not hasattr(response_log, "ivaas.source.transaction.id")
    else:
        assert getattr(response_log, "ivaas.source.transaction.id") == expected_id


@pytest.mark.parametrize(
    ("token_body", "expected_token_requests"),
    [
        ({"access_token": "first-token", "expires_in": "3600"}, 1),
        ({"access_token": "first-token", "expires_in": 3600}, 1),
        ({"access_token": "first-token", "expires_in": 10**400}, 1),
        ({"access_token": "first-token", "expires_in": 60}, 2),
        ({"access_token": "first-token", "expires_in": "9" * 50}, 2),
        ({"access_token": "first-token", "expires_in": "soon"}, 2),
        ({"access_token": "first-token"}, 2),
    ],
)
def test_lookup_reuses_token_until_shortly_before_it_expires(
    equifax: FakeEquifax, token_body: dict[str, object], expected_token_requests: int
) -> None:
    def answer(request: httpx.Request) -> Reply:
        return reply(200, token_body if str(request.url) == OAUTH_URL else {})

    equifax.answer = answer
    client = make_client()

    client.lookup(PAYLOAD)
    client.lookup(PAYLOAD)

    urls = [str(request.url) for request in equifax.requests]
    assert urls.count(OAUTH_URL) == expected_token_requests
    assert urls.count(ELIGIBILITY_URL) == 2


def test_lookup_requests_new_token_after_unauthorized(equifax: FakeEquifax) -> None:
    equifax.replies = [
        token_reply("first-token"),
        reply(401, {}),
        token_reply("second-token"),
        reply(200, {}),
    ]
    client = make_client()

    assert client.lookup(PAYLOAD) == (401, {})
    assert client.lookup(PAYLOAD) == (200, {})
    assert equifax.requests[3].headers["authorization"] == "Bearer second-token"


def test_lookup_sends_token_using_any_rfc_6750_characters(equifax: FakeEquifax) -> None:
    equifax.replies = [token_reply("aZ09-._~+/=="), reply(200, {})]

    make_client().lookup(PAYLOAD)

    assert equifax.requests[1].headers["authorization"] == "Bearer aZ09-._~+/=="


@pytest.mark.parametrize(
    ("status", "body", "expected_body"),
    [
        (400, b'{"errors": []}', {"errors": []}),
        (503, b"<html>busy</html>", None),
        (200, b"[]", None),
        (200, b"", None),
    ],
)
def test_lookup_returns_every_status_with_json_object_body(
    equifax: FakeEquifax, status: int, body: bytes, expected_body: dict[str, object] | None
) -> None:
    equifax.replies = [token_reply(), reply(status, body)]

    assert make_client().lookup(PAYLOAD) == (status, expected_body)


def test_lookup_returns_redirects_without_following_them(equifax: FakeEquifax) -> None:
    equifax.replies = [
        token_reply(),
        httpx.Response(302, headers={"Location": "https://elsewhere.example/eligibility"}),
    ]

    assert make_client().lookup(PAYLOAD) == (302, None)
    assert [str(request.url) for request in equifax.requests] == [OAUTH_URL, ELIGIBILITY_URL]


@pytest.mark.parametrize("failing_request", ["token", "eligibility"])
@pytest.mark.parametrize(
    ("error", "expected_type", "outcome", "exception_name"),
    [
        (
            chained(
                httpx.ConnectTimeout("equifax.example"),
                httpx.ConnectTimeout("equifax.example"),
                TimeoutError("equifax.example"),
            ),
            SourceTimeout,
            "timed out",
            "TimeoutError",
        ),
        (httpx.ReadTimeout("equifax.example"), SourceTimeout, "timed out", "ReadTimeout"),
        (
            chained(httpx.ConnectError("equifax.example"), socket.gaierror(-2, "equifax.example")),
            SourceUnavailable,
            "failed",
            "gaierror",
        ),
        (
            chained(
                httpx.ConnectError("equifax.example"),
                httpx.ConnectError("equifax.example"),
                SSLCertVerificationError("equifax.example"),
            ),
            SourceUnavailable,
            "failed",
            "SSLCertVerificationError",
        ),
        (httpx.ConnectError("equifax.example"), SourceUnavailable, "failed", "ConnectError"),
        (
            chained(httpx.ReadError("equifax.example"), ConnectionResetError("equifax.example")),
            SourceUnavailable,
            "failed",
            "ConnectionResetError",
        ),
        (
            httpx.RemoteProtocolError("equifax.example"),
            SourceUnavailable,
            "failed",
            "RemoteProtocolError",
        ),
    ],
)
def test_transport_failure_raises_source_error_without_cause(
    equifax: FakeEquifax,
    failing_request: str,
    error: Exception,
    expected_type: type[IncomeSourceError],
    outcome: str,
    exception_name: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger(transport.__name__)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    equifax.replies = [error] if failing_request == "token" else [token_reply(), error]

    with pytest.raises(expected_type) as raised:
        make_client().lookup(PAYLOAD)

    assert str(raised.value) == f"Equifax {failing_request} request {outcome}."
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert raised.value.source_stage == failing_request
    assert raised.value.source_http_status is None
    failures = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.http.transport_failed"
    ]
    assert {getattr(record, "exception.type") for record in failures} == {exception_name}
    assert "equifax.example" not in caplog.text


@pytest.mark.parametrize(
    ("error", "expected_type"),
    [
        (httpx.ReadTimeout("equifax.example"), SourceTimeout),
        (httpx.ReadError("equifax.example"), SourceUnavailable),
    ],
)
def test_unreadable_lookup_response_raises_source_error_with_its_status(
    equifax: FakeEquifax, error: Exception, expected_type: type[IncomeSourceError]
) -> None:
    equifax.replies = [token_reply(), httpx.Response(200, stream=UnreadableStream(error))]

    with pytest.raises(expected_type) as raised:
        make_client().lookup(PAYLOAD)

    assert raised.value.source_stage == "eligibility"
    assert raised.value.source_http_status == 200


@pytest.mark.parametrize(
    ("status", "expected_type"),
    [
        (408, SourceTimeout),
        (504, SourceTimeout),
        (429, SourceUnavailable),
        (500, SourceUnavailable),
        (503, SourceUnavailable),
        (302, IncomeSourceError),
        (400, IncomeSourceError),
        (401, IncomeSourceError),
        (403, IncomeSourceError),
    ],
)
def test_token_status_raises_matching_source_error(
    equifax: FakeEquifax, status: int, expected_type: type[IncomeSourceError]
) -> None:
    equifax.replies = [reply(status, {"error": "invalid_client"})]

    with pytest.raises(IncomeSourceError) as raised:
        make_client().lookup(PAYLOAD)

    assert type(raised.value) is expected_type
    assert str(raised.value) == f"Equifax token request returned HTTP {status}."
    assert raised.value.source_stage == "token"
    assert raised.value.source_http_status == status
    assert len(equifax.requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"token_type": "Bearer"}',
        b'{"access_token": ""}',
        b'{"access_token": 5}',
        b'{"access_token": "two words"}',
        b'{"access_token": "line\\r\\nbreak"}',
        b'{"access_token": "t\\u00f6ken"}',
    ],
)
def test_token_response_without_usable_access_token_is_invalid(
    equifax: FakeEquifax,
    body: bytes,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger(oauth.__name__)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    equifax.replies = [reply(200, body)]

    with pytest.raises(
        SourceResponseInvalid, match=r"^Equifax token response had no usable access token\.$"
    ):
        make_client().lookup(PAYLOAD)

    assert len(equifax.requests) == 1
    failures = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.oauth.token_fetch_failed"
    ]
    assert {getattr(record, "ivaas.source.http.status_code") for record in failures} == {200}
    assert all(not hasattr(record, "http.response.status_code") for record in failures)
