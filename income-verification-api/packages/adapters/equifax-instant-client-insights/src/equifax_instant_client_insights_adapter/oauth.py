"""Request Equifax OAuth access tokens and reuse each until shortly before expiry."""

import re
import time
from http import HTTPStatus
from urllib.parse import urlencode
from urllib.request import Request

from ivaas_core import IncomeSourceError, SourceResponseInvalid, SourceTimeout, SourceUnavailable

from equifax_instant_client_insights_adapter.transport import send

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
            return cached[0]

        # Safe for S310: startup validation accepts only HTTPS URLs, and redirects are refused.
        request = Request(  # noqa: S310
            self._token_url,
            data=self._form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        status, body = send(
            request,
            timeout_seconds=self._timeout_seconds,
            description="Equifax token request",
        )
        if not 200 <= status < 300:
            raise _token_status_error(status)

        body = body or {}
        token = body.get("access_token")
        if not (isinstance(token, str) and _BEARER_TOKEN.fullmatch(token)):
            raise SourceResponseInvalid("Equifax token response had no usable access token.")
        lifetime = _lifetime_seconds(body.get("expires_in"))
        self._cached = (token, time.monotonic() + lifetime - _EXPIRY_MARGIN_SECONDS)
        return token

    def discard(self) -> None:
        """Stop reusing the current token, for example after Equifax rejects it."""
        self._cached = None


def _token_status_error(status: int) -> IncomeSourceError:
    message = f"Equifax token request returned HTTP {status}."
    if status in (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT):
        return SourceTimeout(message)
    if status == HTTPStatus.TOO_MANY_REQUESTS or status >= 500:
        return SourceUnavailable(message)
    # Credential or request problems: the base class keeps them out of retries.
    return IncomeSourceError(message)


def _lifetime_seconds(expires_in: object) -> int:
    """Return the token lifetime in seconds, capped at an hour, or 0 when unstated.

    Equifax may state it as a number or as a numeric string. Other values count as unstated.
    """
    if isinstance(expires_in, str) and _LIFETIME_DIGITS.fullmatch(expires_in):
        expires_in = int(expires_in)
    return min(expires_in, _MAX_LIFETIME_SECONDS) if isinstance(expires_in, int) else 0
