"""Send requests to Equifax and turn transport failures into IVaaS source errors."""

import json
import logging
from email.message import Message
from http.client import HTTPException
from typing import IO, Literal, override
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ivaas_core import SourceTimeout, SourceUnavailable

logger = logging.getLogger(__name__)


class _NoRedirect(HTTPRedirectHandler):
    """Keep credentials and identity data on the configured Equifax host."""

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


_opener = build_opener(_NoRedirect())


def send(
    request: Request, *, timeout_seconds: float, stage: Literal["token", "eligibility"]
) -> tuple[int, dict[str, object] | None]:
    """Send the request and return its status and JSON object body.

    Every HTTP status is returned for the caller to classify, including refused redirects.
    The body is None when it is not a JSON object.

    Args:
        request: The prepared Equifax request.
        timeout_seconds: Limit for each socket connect and read.
        stage: Fixed request stage used in diagnostics.

    Raises:
        SourceTimeout: Equifax did not answer within the timeout.
        SourceUnavailable: Equifax could not be reached, or the response could not be read.
    """
    status: int | None = None
    try:
        try:
            # shortcut: timeout is per socket operation, use a deadline-aware client if needed.
            response = _opener.open(request, timeout=timeout_seconds)
        except HTTPError as http_error:
            response = http_error
        with response:
            status = response.status
            body = response.read()
    except (HTTPException, OSError) as error:
        cause = error.reason if isinstance(error, URLError) else None
        description = f"Equifax {stage} request"
        logger.warning(
            "%s failed in transport",
            description,
            extra={
                "event.name": "equifax.http.transport_failed",
                "exception.type": type(
                    cause if isinstance(cause, BaseException) else error
                ).__name__,
            },
        )
        # Raised without the cause, whose text can name hosts or carry response data.
        if isinstance(error, TimeoutError) or isinstance(cause, TimeoutError):
            raise SourceTimeout(
                f"{description} timed out.", source_stage=stage, source_http_status=status
            ) from None
        raise SourceUnavailable(
            f"{description} failed.", source_stage=stage, source_http_status=status
        ) from None

    try:
        decoded = json.loads(body)
    except ValueError:
        return status, None
    return status, decoded if isinstance(decoded, dict) else None
