"""Version-neutral routes for the program-facing IVaaS API."""

import logging

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from ivaas_core.api import (
    CORRELATION_ID_HEADER_NAME,
    ERROR_RESPONSE_MODELS,
    CorrelationId,
    LogField,
    get_authenticated_program,
    get_oauth2_openapi_security_requirement,
    openapi_responses,
)
from ninja import Router

from income_verification.schemas import TestConnectionResponse

logger = logging.getLogger(__name__)

router = Router(tags=["Income verification"])


@router.get(
    "/test-connection",
    response={
        200: TestConnectionResponse,
        **ERROR_RESPONSE_MODELS,
    },
    summary="Verify authenticated connectivity.",
    description=(
        "Confirms authentication and environment configuration without claimant data or a "
        "verification attempt."
    ),
    by_alias=True,
    openapi_extra={
        "security": get_oauth2_openapi_security_requirement(),
        "responses": openapi_responses("Authentication and connectivity confirmed."),
    },
)
def test_connection(
    request: HttpRequest,
    response: HttpResponse,
    correlation_id: CorrelationId,
) -> TestConnectionResponse:
    principal = get_authenticated_program(request)
    response[CORRELATION_ID_HEADER_NAME] = correlation_id
    logger.info(
        "test connection request accepted",
        extra={
            LogField.EVENT_NAME.value: "test_connection.request.accepted",
            LogField.HTTP_REQUEST_METHOD.value: request.method or "UNKNOWN",
            LogField.URL_PATH.value: request.path,
        },
    )
    return TestConnectionResponse.model_validate(
        {
            "authenticatedAs": principal.program_id,
            "environment": settings.DEPLOYMENT_ENVIRONMENT,
        }
    )
