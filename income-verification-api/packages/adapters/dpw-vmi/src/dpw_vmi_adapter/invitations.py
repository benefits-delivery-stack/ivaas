"""Create DPW VMI invitations without logging request data or tokenized links."""

import json
import logging
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from dpw_vmi_adapter.transport import NoRedirect, reject_non_json_constant

logger = logging.getLogger(__name__)
_MAX_RESPONSE_BYTES = 64 * 1024


class InvitationError(Exception):
    """A safe failure category and status for invitation error handling."""

    def __init__(self, status_code: int, category: str) -> None:
        super().__init__(category)
        self.status_code = status_code
        self.category = category


_opener = build_opener(NoRedirect())


def create_invitation(body: bytes, *, base_url: str, api_key: str, timeout_seconds: int) -> bytes:
    """Forward the original JSON body and return DPW's successful JSON unchanged."""
    request = Request(  # noqa: S310 - the configured base URL is validated at startup.
        f"{base_url.rstrip('/')}/api/v1/invitations",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        response = _opener.open(request, timeout=timeout_seconds)
    except HTTPError as error:
        response = error
    except (HTTPException, OSError) as error:
        cause = (
            error.reason
            if isinstance(error, URLError) and isinstance(error.reason, OSError)
            else error
        )
        logger.error(
            "DPW VMI invitation transport failed: %s.",
            type(cause).__name__,
            extra={
                "event.name": "dpw_vmi.invitation.transport_failed",
                "error.type": "network_failure",
            },
        )
        raise InvitationError(503, "network_failure") from None

    with response:
        if response.status != 201:
            raise InvitationError(response.status, "upstream_rejection")
        try:
            response_body: bytes = response.read(_MAX_RESPONSE_BYTES + 1)
        except TimeoutError:
            raise InvitationError(503, "network_failure") from None
        except HTTPException, OSError:
            raise InvitationError(502, "response_read_failed") from None

    if len(response_body) > _MAX_RESPONSE_BYTES:
        raise InvitationError(502, "response_too_large")
    try:
        decoded_body = json.loads(response_body, parse_constant=reject_non_json_constant)
    except ValueError, UnicodeDecodeError, RecursionError:
        raise InvitationError(502, "invalid_response") from None
    if not isinstance(decoded_body, dict) or not all(
        isinstance(decoded_body.get(field), str) and decoded_body[field]
        for field in ("tokenized_url", "expiration_date", "language")
    ):
        raise InvitationError(502, "invalid_response")
    return response_body
