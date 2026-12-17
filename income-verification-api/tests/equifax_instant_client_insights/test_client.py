"""Check the Equifax OAuth exchange and eligibility lookup client."""

import json
import logging
import socket
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from ssl import SSLCertVerificationError
from typing import override
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs
from urllib.request import BaseHandler, Request, build_opener
from urllib.response import addinfourl

import pytest
from equifax_instant_client_insights_adapter import oauth, transport
from equifax_instant_client_insights_adapter.client import EquifaxClient
from ivaas_core import IncomeSourceError, SourceResponseInvalid, SourceTimeout, SourceUnavailable

OAUTH_URL = "https://equifax.example/v1/oauth/token"
ELIGIBILITY_URL = "https://equifax.example/business/instantclientinsights/v3/eligibility"
CLIENT_ID = "test-client-id"
CLIENT_CREDENTIAL = "test-client-credential"
PAYLOAD = {"productCodes": ["SSV06"]}


class Body(BytesIO):
    """A response body carrying the status message urllib reads."""

    def __init__(self, value: bytes, message: str = "OK") -> None:
        super().__init__(value)
        self.msg = message


class UnreadableBody(Body):
    """A response body whose read fails with the given error."""

    def __init__(self, error: Exception) -> None:
        super().__init__(b"")
        self.error = error

    @override
    def read(self, size: int | None = -1, /) -> bytes:
        raise self.error


class RedirectingEquifax(BaseHandler):
    """Issue a token, then redirect every other request elsewhere."""

    handler_order = 100

    def __init__(self) -> None:
        self.urls: list[str] = []

    def https_open(self, request: Request) -> addinfourl:
        self.urls.append(request.full_url)
        if request.full_url == OAUTH_URL:
            body = json.dumps({"access_token": "first-token"}).encode()
            return addinfourl(Body(body), Message(), request.full_url, code=200)
        headers = Message()
        headers["Location"] = "https://elsewhere.example/eligibility"
        return addinfourl(Body(b"", "Found"), headers, request.full_url, code=302)


def reply(status: int, body: object) -> addinfourl | HTTPError:
    """Return urllib's result for the status: a response, or an HTTPError to raise."""
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    if 200 <= status < 300:
        return addinfourl(Body(content), Message(), "https://equifax.example", code=status)
    return HTTPError("https://equifax.example", status, "Error", Message(), Body(content))


def token_reply(issued: str = "first-token") -> addinfourl | HTTPError:
    return reply(200, {"access_token": issued, "expires_in": "3600"})


def make_client() -> EquifaxClient:
    return EquifaxClient(
        token_url=OAUTH_URL,
        eligibility_url=ELIGIBILITY_URL,
        client_id=CLIENT_ID,
        client_secret=CLIENT_CREDENTIAL,
        token_timeout_seconds=4,
        lookup_timeout_seconds=20,
    )


def headers_of(request: Request) -> dict[str, str]:
    return {name.lower(): value for name, value in request.header_items()}


@pytest.fixture
def equifax_open(monkeypatch: pytest.MonkeyPatch) -> Mock:
    open_mock = Mock()
    monkeypatch.setattr(transport._opener, "open", open_mock)
    return open_mock


def test_lookup_requests_token_then_sends_payload_with_it(equifax_open: Mock) -> None:
    equifax_open.side_effect = [token_reply(), reply(200, {"result": "found"})]

    assert make_client().lookup(PAYLOAD) == (200, {"result": "found"})

    token_call, lookup_call = equifax_open.call_args_list
    token_request = token_call.args[0]
    assert token_request.full_url == OAUTH_URL
    assert token_request.method == "POST"
    assert headers_of(token_request) == {"content-type": "application/x-www-form-urlencoded"}
    assert isinstance(token_request.data, bytes)
    assert parse_qs(token_request.data.decode(), strict_parsing=True) == {
        "client_id": [CLIENT_ID],
        "client_secret": [CLIENT_CREDENTIAL],
        "grant_type": ["client_credentials"],
        "scope": ["https://api.equifax.com/business/instantclientinsights/v3"],
    }
    assert token_call.kwargs == {"timeout": 4}

    lookup_request = lookup_call.args[0]
    assert lookup_request.full_url == ELIGIBILITY_URL
    assert lookup_request.method == "POST"
    assert headers_of(lookup_request) == {
        "authorization": "Bearer first-token",
        "content-type": "application/json",
    }
    assert isinstance(lookup_request.data, bytes)
    assert json.loads(lookup_request.data) == PAYLOAD
    assert lookup_call.kwargs == {"timeout": 20}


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
    equifax_open: Mock, token_body: dict[str, object], expected_token_requests: int
) -> None:
    def answer(request: Request, timeout: float) -> addinfourl | HTTPError:
        return reply(200, token_body if request.full_url == OAUTH_URL else {})

    equifax_open.side_effect = answer
    client = make_client()

    client.lookup(PAYLOAD)
    client.lookup(PAYLOAD)

    urls = [call.args[0].full_url for call in equifax_open.call_args_list]
    assert urls.count(OAUTH_URL) == expected_token_requests
    assert urls.count(ELIGIBILITY_URL) == 2


def test_lookup_requests_new_token_after_unauthorized(equifax_open: Mock) -> None:
    equifax_open.side_effect = [
        token_reply("first-token"),
        reply(401, {}),
        token_reply("second-token"),
        reply(200, {}),
    ]
    client = make_client()

    assert client.lookup(PAYLOAD) == (401, {})
    assert client.lookup(PAYLOAD) == (200, {})
    second_lookup = equifax_open.call_args_list[3].args[0]
    assert headers_of(second_lookup)["authorization"] == "Bearer second-token"


def test_lookup_sends_token_using_any_rfc_6750_characters(equifax_open: Mock) -> None:
    equifax_open.side_effect = [token_reply("aZ09-._~+/=="), reply(200, {})]

    make_client().lookup(PAYLOAD)

    lookup_request = equifax_open.call_args_list[1].args[0]
    assert headers_of(lookup_request)["authorization"] == "Bearer aZ09-._~+/=="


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
    equifax_open: Mock, status: int, body: bytes, expected_body: dict[str, object] | None
) -> None:
    equifax_open.side_effect = [token_reply(), reply(status, body)]

    assert make_client().lookup(PAYLOAD) == (status, expected_body)


def test_lookup_refuses_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    assert any(
        isinstance(handler, transport._NoRedirect)
        for handler in vars(transport._opener)["handlers"]
    )
    equifax = RedirectingEquifax()
    monkeypatch.setattr(transport, "_opener", build_opener(transport._NoRedirect(), equifax))

    assert make_client().lookup(PAYLOAD) == (302, None)
    assert equifax.urls == [OAUTH_URL, ELIGIBILITY_URL]


@pytest.mark.parametrize("failing_request", ["token", "eligibility"])
@pytest.mark.parametrize(
    ("error", "expected_type", "outcome", "exception_name"),
    [
        (URLError(TimeoutError("equifax.example")), SourceTimeout, "timed out", "TimeoutError"),
        (TimeoutError("equifax.example"), SourceTimeout, "timed out", "TimeoutError"),
        (URLError(socket.gaierror(-2, "equifax.example")), SourceUnavailable, "failed", "gaierror"),
        (
            URLError(SSLCertVerificationError("equifax.example")),
            SourceUnavailable,
            "failed",
            "SSLCertVerificationError",
        ),
        (URLError("equifax.example"), SourceUnavailable, "failed", "URLError"),
        (
            ConnectionResetError("equifax.example"),
            SourceUnavailable,
            "failed",
            "ConnectionResetError",
        ),
        (IncompleteRead(b"equifax.example"), SourceUnavailable, "failed", "IncompleteRead"),
    ],
)
def test_transport_failure_raises_source_error_without_cause(
    equifax_open: Mock,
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
    equifax_open.side_effect = [error] if failing_request == "token" else [token_reply(), error]

    with pytest.raises(expected_type) as raised:
        make_client().lookup(PAYLOAD)

    assert str(raised.value) == f"Equifax {failing_request} request {outcome}."
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__
    assert raised.value.source_stage == failing_request
    assert raised.value.source_http_status is None
    (failure,) = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.http.transport_failed"
    ]
    assert getattr(failure, "exception.type") == exception_name
    assert f"Equifax {failing_request} request" in failure.getMessage()
    assert "equifax.example" not in caplog.text


@pytest.mark.parametrize(
    ("error", "expected_type"),
    [(TimeoutError(), SourceTimeout), (IncompleteRead(b""), SourceUnavailable)],
)
def test_unreadable_lookup_response_raises_source_error(
    equifax_open: Mock, error: Exception, expected_type: type[IncomeSourceError]
) -> None:
    unreadable = addinfourl(UnreadableBody(error), Message(), ELIGIBILITY_URL, code=200)
    equifax_open.side_effect = [token_reply(), unreadable]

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
    equifax_open: Mock, status: int, expected_type: type[IncomeSourceError]
) -> None:
    equifax_open.side_effect = [reply(status, {"error": "invalid_client"})]

    with pytest.raises(IncomeSourceError) as raised:
        make_client().lookup(PAYLOAD)

    assert type(raised.value) is expected_type
    assert str(raised.value) == f"Equifax token request returned HTTP {status}."
    assert equifax_open.call_count == 1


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
    equifax_open: Mock,
    body: bytes,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger(oauth.__name__)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    equifax_open.side_effect = [reply(200, body)]

    with pytest.raises(
        SourceResponseInvalid, match=r"^Equifax token response had no usable access token\.$"
    ):
        make_client().lookup(PAYLOAD)

    assert equifax_open.call_count == 1
    (failure,) = [
        record
        for record in caplog.records
        if getattr(record, "event.name", None) == "equifax.oauth.token_fetch_failed"
    ]
    assert getattr(failure, "http.response.status_code") == 200
