"""Version-neutral routes for the program-facing IVaaS API."""

import logging

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from ivaas_core.api import (
    CORRELATION_ID_HEADER_NAME,
    ERROR_RESPONSE_MODELS,
    CorrelationId,
    LogField,
    VerificationRequest,
    VerificationResponse,
    get_authenticated_program,
    get_oauth2_openapi_security_requirement,
    openapi_responses,
    set_verification_log_context,
)
from ninja import Router

from adapter_engine.engine import engine
from income_verification.schemas import TestConnectionResponse

logger = logging.getLogger(__name__)

router = Router(tags=["Income verification"])


@router.post(
    "/income-verification",
    response={
        200: VerificationResponse,
        **ERROR_RESPONSE_MODELS,
    },
    summary="Verify an individual's income.",
    description="Creates a verification, returning its result in the same exchange.",
    by_alias=True,
    openapi_extra={
        "security": get_oauth2_openapi_security_requirement(),
        "responses": openapi_responses("Verification completed."),
    },
)
def income_verification(
    request: HttpRequest,
    response: HttpResponse,
    payload: VerificationRequest,
    correlation_id: CorrelationId,
) -> VerificationResponse:
    program = get_authenticated_program(request)
    envelope = payload.to_envelope(correlation_id, program_id=program.program_id)
    response[CORRELATION_ID_HEADER_NAME] = envelope.context.correlation_id
    set_verification_log_context(
        application_id=envelope.context.application_id,
        verification_id=str(envelope.context.verification_id),
    )
    logger.info(
        "income verification request accepted",
        extra={
            LogField.EVENT_NAME.value: "income_verification.request.accepted",
            LogField.HTTP_REQUEST_METHOD.value: request.method or "UNKNOWN",
            LogField.URL_PATH.value: request.path,
        },
    )

    # TODO: derive the HTTP status from the overall adapter results (every source failed is an
    #       error; a fallback source succeeding after failures is a success). Always 200 for now.
    return VerificationResponse.model_validate(
        {
            "verificationId": envelope.context.verification_id,
            "sources": engine.verify(envelope.request, envelope.context),
        },
    )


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
