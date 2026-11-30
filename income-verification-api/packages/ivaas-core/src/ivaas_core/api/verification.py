"""Shared contract and execution support for program-facing verification APIs."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Annotated, Self
from uuid import UUID, uuid4

from ninja import Field, Header, Schema
from pydantic import ConfigDict, model_validator
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError

from ivaas_core.api.authentication import ProgramOAuth2ClientCredentials
from ivaas_core.api.configuration import get_api_authentication
from ivaas_core.api.correlation_id import (
    CORRELATION_ID_HEADER_NAME,
    CORRELATION_ID_MAX_LENGTH,
    CORRELATION_ID_PATTERN,
)
from ivaas_core.api.error_codes import ERRORS, ErrorCode
from ivaas_core.api.request_context import LogField
from ivaas_core.constraints import (
    LAST4_SSN_PATTERN,
    NAME_MAX_LENGTH,
    NAME_MIN_LENGTH,
    NAME_PATTERN,
    SSN_PATTERN,
)
from ivaas_core.exceptions import IncomeSourceError
from ivaas_core.models import LookbackPeriod as CoreLookbackPeriod
from ivaas_core.models import SourceIncome, SourceStatus, VerificationContext
from ivaas_core.models import VerificationRequest as CoreVerificationRequest
from ivaas_core.resilience import Resilience

__all__ = [
    "ERROR_RESPONSE_MODELS",
    "CorrelationId",
    "Error",
    "SourceResult",
    "VerificationRequest",
    "VerificationRequestEnvelope",
    "VerificationResponse",
    "get_oauth2_openapi_security_requirement",
    "invoke_income_source",
    "openapi_responses",
]

# shortcut: preserve the existing logger field until the central engine is removed.
logger = logging.getLogger("adapter_engine.engine")


@dataclass(frozen=True, slots=True)
class VerificationRequestEnvelope:
    """A validated core request plus API and application metadata."""

    request: CoreVerificationRequest
    context: VerificationContext


class _ApiSchema(Schema):
    """Accept only camel-case API aliases while exposing snake-case attributes."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
    )


class VerificationRequest(_ApiSchema):
    """Claimant and date range for an income verification.

    Exactly one of `ssn` or `last4Ssn` must have a non-null value. The unused one may be omitted
    or null.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "applicationId": "APP-2026-004471",
                    "firstName": "John",
                    "lastName": "Doe",
                    "last4Ssn": "1234",
                    "lookbackPeriod": {
                        "startDate": "2026-01-01",
                        "endDate": "2026-06-30",
                    },
                },
                {
                    "applicationId": "APP-2026-004471",
                    "firstName": "John",
                    "lastName": "Doe",
                    "ssn": "123001234",
                    "lookbackPeriod": {
                        "startDate": "2026-01-01",
                        "endDate": "2026-06-30",
                    },
                },
            ],
            "oneOf": [
                {
                    "required": ["ssn"],
                    "properties": {"ssn": {"type": "string"}},
                },
                {
                    "required": ["last4Ssn"],
                    "properties": {"last4Ssn": {"type": "string"}},
                },
            ],
        }
    )

    application_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[\x20-\x7E]+$",
        description=(
            "The program's identifier for the benefits application this verification supports. "
            "It is opaque to IVaaS, and one application may have many verifications. IVaaS logs "
            "it and passes it to income sources; it is not returned in the response. Must not "
            "contain claimant PII."
        ),
    )
    first_name: str = Field(
        min_length=NAME_MIN_LENGTH,
        max_length=NAME_MAX_LENGTH,
        pattern=NAME_PATTERN,
        description="Claimant's legal first name.",
    )
    last_name: str = Field(
        min_length=NAME_MIN_LENGTH,
        max_length=NAME_MAX_LENGTH,
        pattern=NAME_PATTERN,
        description="Claimant's legal last name.",
    )
    ssn: str | None = Field(
        default=None,
        pattern=SSN_PATTERN,
        repr=False,
        description="The claimant's full nine-digit SSN, digits only, without separators.",
    )
    last4_ssn: str | None = Field(
        default=None,
        pattern=LAST4_SSN_PATTERN,
        repr=False,
        description="The last four digits of the claimant's SSN.",
    )
    lookback_period: CoreLookbackPeriod = Field(
        description=(
            "The date window to return income for. Both bounds are inclusive, and endDate must "
            "not precede startDate."
        ),
    )

    @model_validator(mode="after")
    def request_must_be_valid(self) -> Self:
        if self.ssn is None and self.last4_ssn is None:
            code = ErrorCode.MISSING_IDENTITY_IDENTIFIER
            raise PydanticCustomError(code.value, ERRORS[code].message)

        if self.ssn is not None and self.last4_ssn is not None:
            code = ErrorCode.MULTIPLE_IDENTITY_IDENTIFIERS
            raise PydanticCustomError(code.value, ERRORS[code].message)

        return self

    def _to_core_request(self) -> CoreVerificationRequest:
        return CoreVerificationRequest(
            first_name=self.first_name,
            last_name=self.last_name,
            ssn=self.ssn,
            last4_ssn=self.last4_ssn,
            lookback_period=self.lookback_period,
        )

    def to_envelope(self, correlation_id: str, *, program_id: str) -> VerificationRequestEnvelope:
        """Issue this verification its id and build what the income source receives."""
        return VerificationRequestEnvelope(
            request=self._to_core_request(),
            context=VerificationContext(
                verification_id=uuid4(),
                correlation_id=correlation_id,
                program_id=program_id,
                application_id=self.application_id,
            ),
        )


class SourceResult(_ApiSchema):
    """What one income source reported for the verification."""

    model_config = ConfigDict(validate_by_name=True)

    source_id: str = Field(
        min_length=1,
        description="Identifier declared by the income source adapter.",
    )
    status: SourceStatus = Field(
        description=(
            "OK: the source answered with rawIncome. NO_DATA: the source holds nothing for the "
            "subject. UNAVAILABLE: the source could not be reached, timed out, or is being "
            "given time to recover. ERROR: any other failure at the source."
        ),
    )
    retrieved_at: datetime | None = Field(
        description="When the source answered. Only with OK.",
    )
    raw_income: Mapping[str, object] | None = Field(
        description=(
            "The raw income the source reported, as returned by its adapter. Shape and contents "
            "are adapter-specific; IVaaS passes them through unchanged. Null unless status is OK."
        ),
    )


class VerificationResponse(_ApiSchema):
    verification_id: UUID
    sources: list[SourceResult] = Field(
        description="One result per income source consulted for this verification.",
    )


class Error(_ApiSchema):
    code: ErrorCode = Field(
        description=(
            "Stable machine-readable code documented on each operation's error response. New "
            "codes may be added; handle unrecognized values according to the HTTP status."
        )
    )
    message: str


CORRELATION_ID_RESPONSE_HEADER = {
    "description": "Echo of a valid request Correlation-Id header.",
    "required": True,
    "schema": {
        "type": "string",
        "maxLength": CORRELATION_ID_MAX_LENGTH,
        "pattern": CORRELATION_ID_PATTERN,
    },
}
# Error responses cannot echo an ID when the request omitted it or supplied a malformed one.
_OPTIONAL_CORRELATION_ID_RESPONSE_HEADER = {
    **CORRELATION_ID_RESPONSE_HEADER,
    "required": False,
}
_ERROR_RESPONSE_SUMMARIES = {
    HTTPStatus.BAD_REQUEST: "Request validation failed.",
    HTTPStatus.UNAUTHORIZED: (
        "Authentication failed because the Bearer token is missing, expired, malformed, or "
        "fails verification."
    ),
    HTTPStatus.FORBIDDEN: (
        "The authenticated token lacks the required scope, or its verified client identity is "
        "not mapped to an IVaaS program."
    ),
    HTTPStatus.INTERNAL_SERVER_ERROR: "An unexpected internal server error occurred.",
    HTTPStatus.SERVICE_UNAVAILABLE: (
        "Authentication could not proceed because trusted token-signing keys were unavailable."
    ),
}
ERROR_RESPONSE_MODELS = {status.value: Error for status in _ERROR_RESPONSE_SUMMARIES}


def _error_response_description(status: HTTPStatus, summary: str) -> str:
    codes = "\n".join(
        f"- `{code.value}`: {definition.message}"
        for code, definition in ERRORS.items()
        if definition.status_code == status
    )
    return (
        f"{summary}\n\nError codes defined for this HTTP status "
        f"(not every operation produces every code):\n{codes}"
    )


_ERROR_OPENAPI_RESPONSES: dict[int, dict[str, object]] = {
    status.value: {
        "description": _error_response_description(status, summary),
        "headers": {CORRELATION_ID_HEADER_NAME: _OPTIONAL_CORRELATION_ID_RESPONSE_HEADER},
    }
    for status, summary in _ERROR_RESPONSE_SUMMARIES.items()
}


def openapi_responses(success_description: str) -> dict[int, dict[str, object]]:
    """Return common response documentation plus an operation-specific success response."""
    return {
        200: {
            "description": success_description,
            "headers": {CORRELATION_ID_HEADER_NAME: CORRELATION_ID_RESPONSE_HEADER},
        },
        **_ERROR_OPENAPI_RESPONSES,
    }


def get_oauth2_openapi_security_requirement() -> tuple[dict[str, list[str]], ...]:
    """Describe the configured OAuth2 scope without reading settings at module import time."""
    # Ninja generates the scheme but leaves operation scopes empty. This metadata documents the
    # scope while runtime auth remains on the API; a tuple replaces the weaker generated entry.
    return (
        {
            ProgramOAuth2ClientCredentials.__name__: [
                get_api_authentication().required_scope,
            ]
        },
    )


CorrelationId = Annotated[
    str,
    Header(
        alias=CORRELATION_ID_HEADER_NAME,
        max_length=CORRELATION_ID_MAX_LENGTH,
        pattern=CORRELATION_ID_PATTERN,
        description=(
            "A version-4 UUID, optionally followed by `:` and a program reference using letters, "
            "digits, `.`, `_`, `~`, `/`, or `-`, with at most 128 characters in total. IVaaS "
            "logs it and echoes it on the response; error responses echo it only when it is "
            "valid. It may be reused across retries of the same request, is distinct from the "
            "access token's `jti`, and must not contain PII or credentials. Authentication is "
            "evaluated first: when both authentication and this header are invalid, the "
            "authentication error is returned and the invalid identifier is discarded."
        ),
    ),
]


def invoke_income_source(
    name: str,
    source_id: str,
    verify: Callable[[CoreVerificationRequest, VerificationContext], SourceIncome],
    resilience: Resilience,
    request: CoreVerificationRequest,
    context: VerificationContext,
) -> SourceResult:
    """Invoke one source through its resilience policy and map its result to the API contract."""
    logger.info(
        "Adapter '%s' invoked to handle request",
        name,
        extra={
            LogField.EVENT_NAME.value: "adapter_engine.adapter.invoked",
            LogField.SOURCE_ID.value: source_id,
        },
    )
    try:
        income = resilience.call(verify, request, context)
    except IncomeSourceError as error:
        logger.log(
            logging.INFO if error.status is SourceStatus.NO_DATA else logging.ERROR,
            "income source adapter %r completed without returning income data",
            name,
            extra={
                LogField.EVENT_NAME.value: "adapter_engine.adapter.completed",
                LogField.EXCEPTION_TYPE.value: type(error).__name__,
                LogField.SOURCE_ID.value: source_id,
            },
        )
        return SourceResult(
            source_id=source_id,
            status=error.status,
            retrieved_at=None,
            raw_income=None,
        )

    logger.info(
        "adapter '%s' invocation completed successfully",
        name,
        extra={
            LogField.EVENT_NAME.value: "adapter_engine.adapter.completed",
            LogField.SOURCE_ID.value: source_id,
        },
    )
    return SourceResult(
        source_id=source_id,
        status=SourceStatus.OK,
        retrieved_at=income.retrieved_at,
        raw_income=income.raw_income,
    )
