# ruff: noqa: INP001
"""Simulate DPW invitations and the resulting webhooks for local development."""

import hashlib
import hmac
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID

_API_KEY = os.environ["MOCK_DPW_INVITATION_API_KEY"]
_WEBHOOK_KEY = os.environ["MOCK_DPW_WEBHOOK_API_KEY"]
_WEBHOOK_URL = os.environ["MOCK_DPW_WEBHOOK_URL"]
_LINK_BASE_URL = "http://127.0.0.1:8910"
_invitations: dict[str, dict[str, object]] = {}
_lock = threading.Lock()


def _send_webhook(body: dict[str, object], confirmation_code: str) -> int:
    raw_body = json.dumps(body, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(
        _WEBHOOK_KEY.encode(), timestamp.encode() + b":" + raw_body, hashlib.sha512
    ).hexdigest()
    request = Request(  # noqa: S310 - compose supplies the local IVaaS URL.
        _WEBHOOK_URL,
        data=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-VMI-Timestamp": timestamp,
            "X-VMI-Signature": signature,
            "X-VMI-Confirmation-Code": confirmation_code,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310 - local mock URL.
            return int(response.status)
    except HTTPError as error:
        error.close()
        return error.code
    except OSError:
        return HTTPStatus.SERVICE_UNAVAILABLE


class _InvitationHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/api/v1/invitations":
            self._respond(HTTPStatus.NOT_FOUND)
            return
        if not hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {_API_KEY}"):
            self._respond(HTTPStatus.UNAUTHORIZED)
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > 65536:
            self._respond(HTTPStatus.BAD_REQUEST)
            return
        try:
            payload = json.loads(self.rfile.read(int(length)))
            attributes = payload["custom_attributes"]
            if not isinstance(attributes, dict) or not all(
                isinstance(attributes.get(name), str) and attributes[name]
                for name in ("program_id", "correlation_id", "verification_id")
            ):
                raise ValueError
            verification_id = attributes["verification_id"]
            UUID(verification_id)
        except KeyError, TypeError, ValueError:
            self._respond(HTTPStatus.BAD_REQUEST)
            return
        with _lock:
            _invitations[verification_id] = {
                name: payload[name]
                for name in ("custom_attributes", "metrics_attributes")
                if name in payload
            }
        self._respond(
            HTTPStatus.CREATED,
            {
                "tokenized_url": f"{_LINK_BASE_URL}/invite/{verification_id}",
                "expiration_date": (datetime.now(UTC) + timedelta(days=1)).date().isoformat(),
                "language": "en",
            },
        )

    def do_GET(self) -> None:
        if not self.path.startswith("/invite/"):
            self._respond(HTTPStatus.NOT_FOUND)
            return
        verification_id = self.path.removeprefix("/invite/")
        with _lock:
            invitation = _invitations.get(verification_id)
        if invitation is None:
            self._respond(HTTPStatus.NOT_FOUND)
            return
        confirmation_code = f"MOCK{UUID(verification_id).hex}"
        report_status = _send_webhook(
            {
                "event_type": "ReportSubmission",
                "report_metadata": {"confirmation_code": confirmation_code},
                "client_information": invitation["custom_attributes"],
                "employment_records": [],
            },
            confirmation_code,
        )
        completion_status = None
        if report_status == HTTPStatus.OK:
            completion_status = _send_webhook(
                {
                    "event_type": "TransmissionComplete",
                    "confirmation_code": confirmation_code,
                    "transmission_method": "s3",
                    "uri": f"VMI_mock_Conf{confirmation_code}.tar.gz",
                    "completed_at": datetime.now(UTC).isoformat(),
                },
                confirmation_code,
            )
        self._respond(
            HTTPStatus.OK,
            {
                **invitation,
                "confirmation_code": confirmation_code,
                "report_status": report_status,
                "completion_status": completion_status,
            },
        )

    def _respond(self, status: HTTPStatus, payload: dict[str, object] | None = None) -> None:
        body = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    with ThreadingHTTPServer(("0.0.0.0", 8910), _InvitationHandler) as server:  # noqa: S104
        print("Mock DPW invitation API listening on port 8910", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
