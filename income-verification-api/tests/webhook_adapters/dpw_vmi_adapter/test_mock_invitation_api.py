"""Check the local DPW invitation mock without opening network ports."""

import json
import runpy
from collections.abc import Callable
from http.client import HTTPMessage
from http.server import BaseHTTPRequestHandler
from io import BytesIO
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest

_SCRIPT = Path(__file__).parents[3] / "packages/adapters/dpw-vmi/scripts/mock_invitation_api.py"
_VERIFICATION_ID = "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31"


@pytest.fixture
def mock_api(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[type[BaseHTTPRequestHandler], list[tuple[dict[str, object], str]]]:
    monkeypatch.setenv("MOCK_DPW_INVITATION_API_KEY", "local-mock-invitation-key")
    monkeypatch.setenv("MOCK_DPW_WEBHOOK_API_KEY", "local-webhook-key")
    monkeypatch.setenv("MOCK_DPW_WEBHOOK_URL", "http://127.0.0.1:8000/webhook")
    namespace = runpy.run_path(str(_SCRIPT))
    handler = cast(type[BaseHTTPRequestHandler], namespace["_InvitationHandler"])
    sent: list[tuple[dict[str, object], str]] = []

    def send_webhook(body: dict[str, object], confirmation_code: str) -> int:
        sent.append((body, confirmation_code))
        return 200

    monkeypatch.setitem(handler.do_GET.__globals__, "_send_webhook", send_webhook)  # type: ignore[attr-defined]
    return handler, sent


def _request(
    handler_type: type[BaseHTTPRequestHandler],
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    key: str = "",
) -> tuple[int, dict[str, object] | None]:
    handler = object.__new__(handler_type)
    handler.path = path
    handler.requestline = f"{method} {path} HTTP/1.1"
    handler.request_version = "HTTP/1.1"
    handler.client_address = ("127.0.0.1", 0)
    handler.headers = HTTPMessage()
    handler.headers["Authorization"] = f"Bearer {key}"
    body = json.dumps(payload).encode() if payload is not None else b""
    handler.headers["Content-Length"] = str(len(body))
    handler.rfile = BytesIO(body)
    output = BytesIO()
    handler.wfile = output
    operation = cast(Callable[[], None], getattr(handler, f"do_{method}"))
    operation()
    response_head, response_body = output.getvalue().split(b"\r\n\r\n", 1)
    status = int(response_head.split(b" ", 2)[1])
    return status, json.loads(response_body) if response_body else None


def test_mock_invitation_and_webhook_round_trip(
    mock_api: tuple[type[BaseHTTPRequestHandler], list[tuple[dict[str, object], str]]],
) -> None:
    handler, sent = mock_api
    attributes = {
        "program_id": "test-program",
        "correlation_id": "test-correlation",
        "verification_id": _VERIFICATION_ID,
        "application_id": "application-123",
    }
    metrics = {"applicant-age": "50"}
    payload: dict[str, object] = {"custom_attributes": attributes, "metrics_attributes": metrics}

    assert _request(handler, "POST", "/api/v1/invitations", payload=payload)[0] == 401
    assert (
        _request(
            handler,
            "POST",
            "/api/v1/invitations",
            payload={"custom_attributes": {**attributes, "verification_id": None}},
            key="local-mock-invitation-key",
        )[0]
        == 400
    )
    status, invitation = _request(
        handler, "POST", "/api/v1/invitations", payload=payload, key="local-mock-invitation-key"
    )
    assert status == 201
    assert invitation is not None
    assert invitation["tokenized_url"] == f"http://127.0.0.1:8910/invite/{_VERIFICATION_ID}"

    status, result = _request(handler, "GET", f"/invite/{_VERIFICATION_ID}")
    assert status == 200
    assert result is not None
    assert result["custom_attributes"] == attributes
    assert result["metrics_attributes"] == metrics
    assert (
        UUID(str(result["confirmation_code"]).removeprefix("MOCK")).hex
        == UUID(_VERIFICATION_ID).hex
    )
    assert result["report_status"] == result["completion_status"] == 200
    assert [body["event_type"] for body, _ in sent] == [
        "ReportSubmission",
        "TransmissionComplete",
    ]
    assert sent[0][0]["client_information"] == attributes
    assert all("metrics_attributes" not in body for body, _ in sent)
    assert sent[1][0]["transmission_method"] == "s3"
    assert str(sent[1][0]["uri"]).endswith(".tar.gz")
    assert all(code == result["confirmation_code"] for _, code in sent)
