"""Shared DPW VMI transport names and checks."""

from email.message import Message
from typing import IO, NoReturn, override
from urllib.request import HTTPRedirectHandler, Request

VMI_CONFIRMATION_CODE_HEADER = "X-VMI-Confirmation-Code"
VMI_TIMESTAMP_HEADER = "X-VMI-Timestamp"

CLIENT_INFORMATION_PROGRAM_ID_FIELD = "client_information.program_id"
CLIENT_INFORMATION_VERIFICATION_ID_FIELD = "client_information.verification_id"


class NoRedirect(HTTPRedirectHandler):
    """Keep sensitive outbound requests at their configured destination."""

    @override
    def redirect_request(
        self,
        request: Request,
        file_pointer: IO[bytes],
        status_code: int,
        message: str,
        headers: Message,
        new_url: str,
    ) -> None:
        return None


def reject_non_json_constant(_: str) -> NoReturn:
    """Make json.loads reject NaN and Infinity."""
    raise ValueError("Invalid JSON constant.")
