"""Send eligibility lookups to Equifax Instant Client Insights for Eligibility."""

import json
import logging
from collections.abc import Mapping
from http import HTTPStatus
from urllib.request import Request

from equifax_instant_client_insights_adapter.oauth import EquifaxOAuth
from equifax_instant_client_insights_adapter.transport import send

logger = logging.getLogger(__name__)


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
        # Safe for S310: startup validation accepts only HTTPS URLs, and redirects are refused.
        request = Request(  # noqa: S310
            self._eligibility_url,
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        logger.info(
            "Sending Equifax eligibility request",
            extra={"event.name": "equifax.eligibility.request_started"},
        )
        status, body = send(
            request,
            timeout_seconds=self._lookup_timeout_seconds,
            description="Equifax eligibility request",
        )
        if status == HTTPStatus.UNAUTHORIZED:
            self._oauth.discard()
        return status, body
