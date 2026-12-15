"""Expose the program-facing eligibility operation for Equifax."""

import logging
from typing import cast
from uuid import uuid4

from django.apps import apps
from django.http import HttpRequest, HttpResponse
from ivaas_core import VerificationContext
from ivaas_core.api import (
    CORRELATION_ID_HEADER_NAME,
    ERRORS,
    CorrelationId,
    Error,
    ErrorCode,
    LogField,
    VerificationResponse,
    get_api_authentication,
    get_authenticated_program,
    get_oauth2_openapi_security_requirement,
    openapi_responses,
    register_exception_handlers,
    set_verification_id,
)
from ninja import Field, NinjaAPI

from equifax_instant_client_insights_adapter.adapter import EquifaxAdapter
from equifax_instant_client_insights_adapter.apps import EquifaxAdapterConfig
from equifax_instant_client_insights_adapter.results import EquifaxRawIncome
from equifax_instant_client_insights_adapter.schemas import EligibilityRequest

logger = logging.getLogger(__name__)
api = NinjaAPI(
    title="Equifax Instant Client Insights for Eligibility",
    version="v1",
    urls_namespace="equifax_instant_client_insights",
    docs_url="/docs",
    openapi_url="/openapi.json",
    auth=get_api_authentication(),
)
register_exception_handlers(api)

_ERROR_CODES = (
    ErrorCode.INVALID_REQUEST,
    ErrorCode.MISSING_CORRELATION_ID,
    ErrorCode.INVALID_CORRELATION_ID,
    ErrorCode.AUTHENTICATION_REQUIRED,
    ErrorCode.ACCESS_TOKEN_EXPIRED,
    ErrorCode.INVALID_AUTHENTICATION,
    ErrorCode.FORBIDDEN,
    ErrorCode.INTERNAL_ERROR,
    ErrorCode.SERVICE_UNAVAILABLE,
    ErrorCode.INVALID_SOURCE_RESPONSE,
    ErrorCode.SOURCE_UNAVAILABLE,
    ErrorCode.SOURCE_TIMEOUT,
)


class EquifaxVerificationResponse(VerificationResponse):
    """The selected SSV result in the IVaaS verification envelope."""

    source_id: str = Field(
        description="Source identifier for Equifax Instant Client Insights for Eligibility.",
        json_schema_extra={"const": EquifaxAdapter.source_id},
    )
    raw_income: EquifaxRawIncome | None = Field(
        description="Selected Equifax SSV income and employment data. Present when status is OK.",
    )


class EquifaxError(Error):
    """A stable IVaaS error from this operation."""

    code: str = Field(
        description="Machine-readable error code documented by HTTP status.",
        json_schema_extra={"enum": [code.value for code in _ERROR_CODES]},
    )


@api.post(
    "/eligibility",
    tags=["Income verification"],
    response={
        200: EquifaxVerificationResponse,
        **dict.fromkeys({ERRORS[code].status_code.value for code in _ERROR_CODES}, EquifaxError),
    },
    summary="Verify income and employment through Equifax.",
    description=(
        "Looks up Social Service Verification records and returns the verification in the same "
        "request. Provide full SSN or the subject's name and address. Include date of birth "
        "when available for a name and address lookup. A definitive no-match returns NO_DATA."
    ),
    by_alias=True,
    openapi_extra={
        "security": get_oauth2_openapi_security_requirement(),
        "responses": openapi_responses(
            "Verification completed.", include_source_errors=True, error_codes=_ERROR_CODES
        ),
    },
)
def eligibility(
    request: HttpRequest,
    response: HttpResponse,
    payload: EligibilityRequest,
    correlation_id: CorrelationId,
) -> VerificationResponse:
    """Verify income and employment for one subject."""
    program = get_authenticated_program(request)
    context = VerificationContext(
        verification_id=uuid4(),
        correlation_id=correlation_id,
        program_id=program.program_id,
    )
    response[CORRELATION_ID_HEADER_NAME] = correlation_id
    set_verification_id(str(context.verification_id))
    logger.info(
        "income verification request accepted",
        extra={
            LogField.EVENT_NAME.value: "income_verification.request.accepted",
            LogField.HTTP_REQUEST_METHOD.value: request.method or "UNKNOWN",
            LogField.URL_PATH.value: request.path,
        },
    )

    configuration = cast(EquifaxAdapterConfig, apps.get_app_config(EquifaxAdapterConfig.name))
    return configuration.adapter.verify_with_resilience(payload, context, configuration.resilience)
