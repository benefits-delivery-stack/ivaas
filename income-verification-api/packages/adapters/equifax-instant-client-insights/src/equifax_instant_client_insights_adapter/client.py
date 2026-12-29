"""Send eligibility lookups to Equifax Instant Client Insights for Eligibility."""

import json
import logging
import re
from collections.abc import Mapping
from http import HTTPStatus

from ivaas_core import LogField

from equifax_instant_client_insights_adapter.oauth import EquifaxOAuth
from equifax_instant_client_insights_adapter.transport import send

logger = logging.getLogger(__name__)

# Equifax specifies up to 50 alphanumeric characters and shows hyphens in its example.
_TRANSACTION_ID = re.compile(r"[A-Za-z0-9-]{1,50}")


class EquifaxClient:
    """Equifax eligibility lookups, each sent with a current OAuth access token."""

    def __init__(
        self,
        *,
        token_url: str,
        eligibility_url: str,
        client_id: str,
        client_secret: str,
        token_timeout_seconds: float,
        lookup_timeout_seconds: float,
    ) -> None:
        self._oauth = EquifaxOAuth(
            token_url=token_url,
            client_id=client_id,
            client_secret=client_secret,
            timeout_seconds=token_timeout_seconds,
        )
        self._eligibility_url = eligibility_url
        self._lookup_timeout_seconds = lookup_timeout_seconds

    def lookup(self, payload: Mapping[str, object]) -> tuple[int, dict[str, object] | None]:
        """Send one eligibility lookup and return Equifax's status and JSON object body.

        Every status is returned for the caller to classify. The body is None when it is not
        a JSON object. After a 401 the token is not reused, so the next lookup requests a new one.

        Args:
            payload: The eligibility request body, serializable as JSON.

        Raises:
            SourceTimeout: The token or lookup request timed out.
            SourceUnavailable: Equifax could not be reached, or its token service is unavailable.
            SourceResponseInvalid: The token response carried no usable access token.
            IncomeSourceError: Equifax rejected the token request.
        """
        token = self._oauth.access_token()
        logger.info(
            "Sending Equifax eligibility request",
            extra={LogField.EVENT_NAME.value: "equifax.eligibility.request_started"},
        )
        status, body = send(
            self._eligibility_url,
            content=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout_seconds=self._lookup_timeout_seconds,
            stage="eligibility",
        )
        if status == HTTPStatus.UNAUTHORIZED:
            self._oauth.discard()
        fields = {
            LogField.EVENT_NAME.value: "equifax.eligibility.response_received",
            LogField.SOURCE_HTTP_STATUS_CODE.value: status,
        }
        transaction_id = _transaction_id(body)
        if transaction_id is not None:
            fields[LogField.SOURCE_TRANSACTION_ID.value] = transaction_id
        logger.info("Received Equifax eligibility response", extra=fields)
        return status, body


def _transaction_id(body: dict[str, object] | None) -> str | None:
    """Read a transaction ID from the response or its validation errors."""
    if not body:
        return None
    value = body.get("transactionId")
    if value is None:
        details = body.get("additionalErrorDetails")
        errors = details.get("errors") if isinstance(details, dict) else None
        if isinstance(errors, list):
            value = next(
                (
                    error["transactionId"]
                    for error in errors
                    if isinstance(error, dict) and "transactionId" in error
                ),
                None,
            )
    return value if isinstance(value, str) and _TRANSACTION_ID.fullmatch(value) else None
