"""Request Equifax OAuth access tokens and reuse each until shortly before expiry."""

import logging
import re
import time
from urllib.parse import urlencode

from ivaas_core import LogField, SourceResponseInvalid

from equifax_instant_client_insights_adapter.outcomes import token_status_error
from equifax_instant_client_insights_adapter.transport import send

logger = logging.getLogger(__name__)

# Equifax documents this one scope for its Sandbox, Test and Production environments.
_SCOPE = "https://api.equifax.com/business/instantclientinsights/v3"
# Token characters RFC 6750 allows; others could corrupt the Authorization header.
_BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")
# Stop reusing a token this long before Equifax says it expires, so it cannot lapse mid-lookup.
_EXPIRY_MARGIN_SECONDS = 60
# Reuse a token for at most an hour, whatever lifetime Equifax states.
_MAX_LIFETIME_SECONDS = 3600
_LIFETIME_DIGITS = re.compile(r"[0-9]{1,9}")


class EquifaxOAuth:
    """The Equifax OAuth client-credentials grant used before each eligibility lookup.

    Callers that need a new token at the same moment may each request one; the last is kept.
    """

    def __init__(
        self, *, token_url: str, client_id: str, client_secret: str, timeout_seconds: float
    ) -> None:
        self._token_url = token_url
        self._form = urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
                "scope": _SCOPE,
            }
        ).encode()
        self._timeout_seconds = timeout_seconds
        # The token and the monotonic time until which it may be reused, replaced as one value.
        self._cached: tuple[str, float] | None = None

    def access_token(self) -> str:
        """Return the current access token, requesting a new one when none can be reused.

        Raises:
            SourceTimeout: The token request timed out, or Equifax answered 408 or 504.
            SourceUnavailable: Equifax could not be reached, or answered 429 or another 5xx.
            SourceResponseInvalid: A successful response carried no usable access token.
            IncomeSourceError: Equifax rejected the token request, so a retry would not help.
        """
        cached = self._cached
        if cached is not None and time.monotonic() < cached[1]:
            logger.info(
                "Reusing cached Equifax access token",
                extra={LogField.EVENT_NAME.value: "equifax.oauth.token_reused"},
            )
            return cached[0]

        started_ns = time.monotonic_ns()
        logger.info(
            "Fetching Equifax access token",
            extra={LogField.EVENT_NAME.value: "equifax.oauth.token_fetch_started"},
        )
        status, body = send(
            self._token_url,
            content=self._form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout_seconds=self._timeout_seconds,
            stage="token",
        )
        if error := token_status_error(status):
            logger.warning(
                "Equifax token endpoint returned an error status",
                extra={
                    LogField.EVENT_NAME.value: "equifax.oauth.token_fetch_failed",
                    LogField.SOURCE_HTTP_STATUS_CODE.value: status,
                },
            )
            raise error

        body = body or {}
        token = body.get("access_token")
        if not (isinstance(token, str) and _BEARER_TOKEN.fullmatch(token)):
            logger.warning(
                "Equifax token response had no usable access token",
                extra={
                    LogField.EVENT_NAME.value: "equifax.oauth.token_fetch_failed",
                    LogField.SOURCE_HTTP_STATUS_CODE.value: status,
                },
            )
            raise SourceResponseInvalid(
                "Equifax token response had no usable access token.",
                source_stage="token",
                source_http_status=status,
            )
        lifetime = _lifetime_seconds(body.get("expires_in"))
        self._cached = (token, time.monotonic() + lifetime - _EXPIRY_MARGIN_SECONDS)
        logger.info(
            "Fetched Equifax access token",
            extra={
                LogField.EVENT_NAME.value: "equifax.oauth.token_fetched",
                LogField.DURATION_MS.value: (time.monotonic_ns() - started_ns) // 1_000_000,
            },
        )
        return token

    def discard(self) -> None:
        """Stop reusing the current token, for example after Equifax rejects it."""
        self._cached = None


def _lifetime_seconds(expires_in: object) -> int:
    """Return the token lifetime in seconds, capped at an hour, or 0 when unstated.

    Equifax may state it as a number or as a numeric string. Other values count as unstated.
    """
    if isinstance(expires_in, str) and _LIFETIME_DIGITS.fullmatch(expires_in):
        expires_in = int(expires_in)
    return min(expires_in, _MAX_LIFETIME_SECONDS) if isinstance(expires_in, int) else 0
