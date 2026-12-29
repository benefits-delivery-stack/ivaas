"""Shared DPW VMI HTTP and JSON transport checks."""

from email.message import Message
from typing import IO, NoReturn, override
from urllib.request import HTTPRedirectHandler, Request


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
