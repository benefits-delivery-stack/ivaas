"""Shared contract and execution support for program-facing verification APIs."""

from collections.abc import Mapping
from datetime import datetime
from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from ninja import Field, Header, Schema
from pydantic import ConfigDict
from pydantic.alias_generators import to_camel

from ivaas_core.api.authentication import ProgramOAuth2ClientCredentials
from ivaas_core.api.configuration import get_api_authentication
from ivaas_core.api.correlation_id import (
    CORRELATION_ID_HEADER_NAME,
    CORRELATION_ID_MAX_LENGTH,
    CORRELATION_ID_PATTERN,
)
from ivaas_core.api.error_codes import ERRORS, ErrorCode
from ivaas_core.models import SourceStatus

__all__ = [
    "ERROR_RESPONSE_MODELS",
    "CorrelationId",
    "Error",
    "VerificationResponse",
    "get_oauth2_openapi_security_requirement",
    "openapi_responses",
]


class _ApiSchema(Schema):
    """Accept only camel-case API aliases while exposing snake-case attributes."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
    )


class VerificationResponse(_ApiSchema):
    """The result reported by one income source for a verification."""

    model_config = ConfigDict(validate_by_name=True)

    verification_id: UUID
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
