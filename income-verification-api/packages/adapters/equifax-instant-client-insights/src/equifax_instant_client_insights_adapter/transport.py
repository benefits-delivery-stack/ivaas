"""Send requests to Equifax and turn transport failures into IVaaS source errors."""

import logging
from collections.abc import Mapping
from typing import Literal

from httpx import Client, RequestError, TimeoutException
from ivaas_core import SourceTimeout, SourceUnavailable

logger = logging.getLogger(__name__)


def send(
    url: str,
    *,
    content: bytes,
    headers: Mapping[str, str],
    timeout_seconds: float,
    stage: Literal["token", "eligibility"],
) -> tuple[int, dict[str, object] | None]:
    """Send the request and return its status and JSON object body.

    Every HTTP status is returned for the caller to classify, including refused redirects.
    The body is None when it is not a JSON object.

    Args:
        url: The configured Equifax HTTPS endpoint.
        content: The form or JSON request body.
        headers: The headers for this request.
        timeout_seconds: Timeout for each network operation.
        stage: Fixed request stage used in diagnostics.

    Raises:
        SourceTimeout: Equifax did not answer within the timeout.
        SourceUnavailable: Equifax could not be reached, or the response could not be read.
    """
    status: int | None = None
    try:
        # HTTPX uses certifi unless SSL_CERT_FILE or SSL_CERT_DIR is set.
        # shortcut: timeouts are per operation, add a deadline if a total limit is needed.
        with (
            Client(timeout=timeout_seconds, follow_redirects=False) as client,
            client.stream("POST", url, content=content, headers=headers) as response,
        ):
            status = response.status_code
            response.read()
    except RequestError as error:
        cause: BaseException = error
        while cause.__cause__ is not None:
            cause = cause.__cause__
        description = f"Equifax {stage} request"
        logger.warning(
            "%s failed in transport",
            description,
            extra={
                "event.name": "equifax.http.transport_failed",
                "exception.type": type(cause).__name__,
            },
        )
        # Raised without the cause, whose text can name hosts or carry response data.
        if isinstance(error, TimeoutException):
            raise SourceTimeout(
                f"{description} timed out.", source_stage=stage, source_http_status=status
            ) from None
        raise SourceUnavailable(
            f"{description} failed.", source_stage=stage, source_http_status=status
        ) from None

    try:
        decoded = response.json()
    except ValueError:
        return status, None
    return status, decoded if isinstance(decoded, dict) else None
