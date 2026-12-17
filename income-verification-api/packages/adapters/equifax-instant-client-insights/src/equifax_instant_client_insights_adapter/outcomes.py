"""Map Equifax token and eligibility responses to IVaaS outcomes.

The shared IVaaS handler turns SubjectNotFound into 200 NO_DATA,
SourceResponseInvalid into 502, SourceUnavailable into 503, and
SourceTimeout into 504. An unclassified token HTTP error becomes 500.
"""

import logging
from http import HTTPStatus

from ivaas_core import (
    IncomeSourceError,
    SourceResponseInvalid,
    SourceTimeout,
    SourceUnavailable,
    SubjectNotFound,
)

from equifax_instant_client_insights_adapter.results import EquifaxRawIncome, project_income

logger = logging.getLogger(__name__)

# Retryable timeout statuses for authentication and eligibility endpoints.
_TIMEOUT_STATUSES = (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT)

# These eligibility failures use the shared retry policy and breaker.
_ELIGIBILITY_UNAVAILABLE_STATUSES = (
    HTTPStatus.UNAUTHORIZED,
    HTTPStatus.TOO_MANY_REQUESTS,
    HTTPStatus.INTERNAL_SERVER_ERROR,
    HTTPStatus.BAD_GATEWAY,
    HTTPStatus.SERVICE_UNAVAILABLE,
)

# Only these eligibility statuses defer to error codes in the body.
_ELIGIBILITY_STATUSES_WITH_REPORT_CODES = (
    HTTPStatus.OK,
    HTTPStatus.BAD_REQUEST,
    HTTPStatus.NOT_FOUND,
)

# Equifax can encode no-match as a number or a string.
_NO_MATCH_CODES = (3001, "3001")

# Each row maps Social Service Verification codes to an IVaaS outcome and log message.
_SSV_ERRORS = (
    (_NO_MATCH_CODES, SubjectNotFound, "Equifax found no matching income and employment records."),
    ((1001, "1001"), SourceUnavailable, "Equifax reported a temporary source failure."),
    ((3002, "3002"), SourceResponseInvalid, "Equifax reported an SSV processing failure."),
)


def token_status_error(status: int) -> IncomeSourceError | None:
    """Return the error for a token HTTP status, or None for a successful status."""
    if 200 <= status < 300:
        return None
    error_type: type[IncomeSourceError] = IncomeSourceError
    if status in _TIMEOUT_STATUSES:
        error_type = SourceTimeout
    elif status == HTTPStatus.TOO_MANY_REQUESTS or status >= 500:
        error_type = SourceUnavailable
    return error_type(
        f"Equifax token request returned HTTP {status}.",
        source_stage="token",
        source_http_status=status,
    )


def eligibility_result(
    status: int, body: dict[str, object] | None, *, environment: str
) -> EquifaxRawIncome:
    """Return validated SSV income for OK or raise the corresponding IVaaS outcome."""
    body = body or {}
    result = body.get("socialServiceTransactionResponse")
    section = result if isinstance(result, dict) else {}
    records = section.get("socialServiceResponses")
    error = section.get("error")
    report_code = error.get("statusCode") if isinstance(error, dict) else None
    response_code = body.get("efxErrorCode")

    # Reject contradictory data before handling statuses that would trigger a retry.
    if records and (report_code in _NO_MATCH_CODES or response_code in _NO_MATCH_CODES):
        # Sandbox serves a canned HTTP 200 containing records and a nested 3001.
        if (
            environment == "sandbox"
            and status == HTTPStatus.OK
            and response_code is None
            and report_code in _NO_MATCH_CODES
            and isinstance(records, list)
            and section.get("statusSeverity") != "ERROR"
        ):
            income = project_income(body)
            logger.warning(
                "Accepted Equifax Sandbox employer records with no-match code 3001",
                extra={"event.name": "equifax.eligibility.sandbox_records_used"},
            )
            return income
        raise SourceResponseInvalid(
            "Equifax returned no-match code 3001 alongside employer records."
        )

    if status in _TIMEOUT_STATUSES:
        raise SourceTimeout("Equifax eligibility request timed out.")
    if status in _ELIGIBILITY_UNAVAILABLE_STATUSES:
        raise SourceUnavailable("Equifax eligibility service is temporarily unavailable.")
    if status not in _ELIGIBILITY_STATUSES_WITH_REPORT_CODES:
        raise SourceResponseInvalid("Equifax eligibility returned an unexpected HTTP status.")
    if result is not None and not isinstance(result, dict):
        raise SourceResponseInvalid("Equifax eligibility returned an invalid SSV section.")
    if records is not None and not isinstance(records, list):
        raise SourceResponseInvalid("Equifax eligibility returned an invalid employer record list.")
    if error is not None and report_code is None:
        raise SourceResponseInvalid("Equifax eligibility returned an SSV error without a code.")

    if (
        report_code is not None
        and response_code is not None
        and str(report_code) != str(response_code)
    ):
        raise SourceResponseInvalid("Equifax eligibility returned conflicting error codes.")
    code = report_code if report_code is not None else response_code
    for codes, outcome, reason in _SSV_ERRORS:
        if code in codes:
            raise outcome(reason)
    if code is not None or status != HTTPStatus.OK:
        raise SourceResponseInvalid("Equifax returned an eligibility error.")
    if not records:
        raise SourceResponseInvalid(
            "Equifax eligibility returned no employer records or no-match code."
        )
    if section.get("statusSeverity") == "ERROR":
        raise SourceResponseInvalid("Equifax eligibility marked the SSV result as an error.")

    return project_income(body)
