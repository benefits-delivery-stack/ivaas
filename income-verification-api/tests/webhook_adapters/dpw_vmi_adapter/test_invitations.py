"""Check DPW invitation transport without making external requests."""

from email.message import Message
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, Request
from urllib.response import addinfourl

import pytest
from dpw_vmi_adapter import invitations
from dpw_vmi_adapter.invitations import InvitationError, create_invitation


class RedirectingHttpsHandler:
    """Return a redirect, then a success if the opener follows it."""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def https_open(self, request: Request) -> addinfourl:
        self.requests.append(request.full_url)
        headers = Message()
        if len(self.requests) == 1:
            headers["Location"] = "https://another.example/invitations"
            status = 302
        else:
            status = 201
        body = BytesIO(b"")
        body.msg = "Found" if status == 302 else "Created"  # type: ignore[attr-defined]
        return addinfourl(body, headers, request.full_url, code=status)


def test_invitation_opener_refuses_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = RedirectingHttpsHandler()
    monkeypatch.setattr(
        HTTPSHandler, "https_open", lambda _self, request: handler.https_open(request)
    )

    with pytest.raises(InvitationError) as raised:
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 302
    assert handler.requests == ["https://dpw.example/api/v1/invitations"]


def test_sends_bearer_key_and_returns_dpw_json_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    body = b'{"custom_attributes":{"application_id":"case-1"}}'
    dpw_body = b'{"tokenized_url":"https://dpw.example/link-token","expiration_date":"2026-12-14","language":"en"}'
    response = MagicMock(status=201)
    response.read.return_value = dpw_body
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    response_body = create_invitation(
        body, base_url="https://dpw.example", api_key="private-test-key", timeout_seconds=7
    )

    assert response_body == dpw_body
    request = opener.open.call_args.args[0]
    assert request.full_url == "https://dpw.example/api/v1/invitations"
    assert request.data == body
    assert request.get_header("Authorization") == "Bearer private-test-key"
    assert request.get_header("Content-type") == "application/json"
    assert opener.open.call_args.kwargs == {"timeout": 7}


def test_upstream_error_body_is_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    response = HTTPError("https://dpw.example/api/v1/invitations", 422, "rejected", Message(), None)
    opener = MagicMock()
    opener.open.side_effect = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with (
        patch.object(response, "read", return_value=b"sensitive upstream error") as read_mock,
        pytest.raises(InvitationError) as raised,
    ):
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 422
    assert raised.value.category == "upstream_rejection"
    read_mock.assert_not_called()


def test_network_failure_has_safe_category(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    opener = MagicMock()
    opener.open.side_effect = TimeoutError("private URL and key")
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with (
        caplog.at_level("ERROR", logger="dpw_vmi_adapter.invitations"),
        pytest.raises(InvitationError) as raised,
    ):
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 503
    assert raised.value.category == "network_failure"
    assert "private URL and key" not in str(raised.value)
    assert "TimeoutError" in caplog.text
    assert "private URL and key" not in caplog.text


def test_response_read_timeout_is_network_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock(status=201)
    response.read.side_effect = TimeoutError("private URL and key")
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with pytest.raises(InvitationError) as raised:
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 503
    assert raised.value.category == "network_failure"
    assert "private URL and key" not in str(raised.value)


def test_success_response_above_size_limit_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    too_many_bytes = invitations._MAX_RESPONSE_BYTES + 1
    response = MagicMock(status=201)
    response.read.return_value = b" " * too_many_bytes
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with pytest.raises(InvitationError) as raised:
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    response.read.assert_called_once_with(too_many_bytes)
    assert raised.value.status_code == 502
    assert raised.value.category == "response_too_large"


def test_incomplete_success_response_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock(status=201)
    response.read.return_value = b"{}"
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with pytest.raises(InvitationError) as raised:
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 502
    assert raised.value.category == "invalid_response"


def test_non_json_constant_in_success_response_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    response = MagicMock(status=201)
    response.read.return_value = (
        b'{"tokenized_url":"https://dpw.example/link","expiration_date":"2026-12-14",'
        b'"language":"en","extra":NaN}'
    )
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("dpw_vmi_adapter.invitations._opener", opener)

    with pytest.raises(InvitationError) as raised:
        create_invitation(b"{}", base_url="https://dpw.example", api_key="key", timeout_seconds=7)

    assert raised.value.status_code == 502
    assert raised.value.category == "invalid_response"
