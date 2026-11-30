"""Expose the example adapter's program-facing API."""

import logging
from typing import cast

from django.apps import apps
from django.http import HttpRequest, HttpResponse
from ivaas_core.api import (
    CORRELATION_ID_HEADER_NAME,
    ERROR_RESPONSE_MODELS,
    CorrelationId,
    LogField,
    VerificationRequest,
    VerificationResponse,
    get_api_authentication,
    get_authenticated_program,
    get_oauth2_openapi_security_requirement,
    invoke_income_source,
    openapi_responses,
    register_exception_handlers,
    set_verification_log_context,
)
from ninja import NinjaAPI

from example_adapter.apps import ExampleAdapterConfig

logger = logging.getLogger(__name__)
api_authentication = get_api_authentication()

api = NinjaAPI(
    title="Example Income Verification API",
    version="v1",
    urls_namespace="example",
    docs_url="/docs",
    openapi_url="/openapi.json",
    auth=api_authentication,
)
register_exception_handlers(api)


@api.post(
    "/income-verification",
    tags=["Income verification"],
    response={
        200: VerificationResponse,
        **ERROR_RESPONSE_MODELS,
    },
    summary="Verify an individual's income through the example adapter.",
    description="Creates an example verification, returning its result in the same exchange.",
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
    """Verify one claimant against the example source."""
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

    configuration = cast(ExampleAdapterConfig, apps.get_app_config("example_adapter"))
    result = invoke_income_source(
        configuration.name,
        configuration.adapter.source_id,
        configuration.adapter.verify,
        configuration.resilience,
        envelope.request,
        envelope.context,
    )
    return VerificationResponse.model_validate(
        {
            "verificationId": envelope.context.verification_id,
            "sources": [result],
        }
    )
