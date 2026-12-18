"""Expose the DPW VMI webhook endpoint."""

import json
import logging
from collections.abc import Mapping
from enum import StrEnum
from typing import cast
from uuid import UUID, uuid4

from django.apps import apps
from django.conf import settings
from django.db import Error as DjangoDatabaseError
from django.http import HttpRequest, HttpResponse
from ivaas_core.api import (
    CORRELATION_ID_HEADER_NAME,
    CorrelationId,
    Error,
    LogField,
    get_api_authentication,
    get_authenticated_program,
    get_oauth2_openapi_security_requirement,
    register_exception_handlers,
    set_webhook_request_id,
)
from ninja import Body, Field, NinjaAPI, Schema
from ninja.errors import HttpError

from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.forwarding import forward_webhook
from dpw_vmi_adapter.invitations import InvitationError
from dpw_vmi_adapter.invitations import create_invitation as send_invitation
from dpw_vmi_adapter.programs import DpwVmiProgram
from dpw_vmi_adapter.security import DpwVmiAuthenticationError, DpwVmiSignature
from dpw_vmi_adapter.services import (
    DeliveryAcceptance,
    accept_document_delivery,
    program_for_confirmation_code,
    record_invitation,
    record_report_program,
)
from dpw_vmi_adapter.transport import (
    CLIENT_INFORMATION_PROGRAM_ID_FIELD,
    CLIENT_INFORMATION_VERIFICATION_ID_FIELD,
    VMI_CONFIRMATION_CODE_HEADER,
    VMI_TIMESTAMP_HEADER,
    reject_non_json_constant,
)

logger = logging.getLogger(__name__)
api_authentication = get_api_authentication()
api = NinjaAPI(urls_namespace="dpw_vmi", docs_url=None, openapi_url="/dpw-vmi/v1/openapi.json")
register_exception_handlers(api)
config = cast(Mapping[str, str], settings.ADAPTERS["dpw_vmi_adapter"]["config"])


class InvitationResponse(Schema):
    """DPW's invitation link response with IVaaS's tracking identifier."""

    tokenized_url: str
    expiration_date: str
    language: str
    verification_id: UUID = Field(description="IVaaS identifier for this invitation link.")


class InvitationRequest(Schema):
    """Accept program attributes for DPW to validate."""

    custom_attributes: dict[str, str | None] = Field(
        description=(
            "Program attributes forwarded to DPW. IVaaS adds program_id, "
            "correlation_id, and verification_id."
        )
    )
    metrics_attributes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Optional program metrics forwarded to DPW. Names configured by IVaaS "
            "are reserved and cause a 400 response if supplied."
        ),
        examples=[{"applicant-age": "50", "applicant-jurisdiction": "San Bello"}],
    )


class DpwVmiEventType(StrEnum):
    """DPW VMI webhook event types handled by IVaaS."""

    REPORT_SUBMISSION = "ReportSubmission"
    TRANSMISSION_COMPLETE = "TransmissionComplete"


def _empty_response(*, status: int = 200) -> HttpResponse:
    response = HttpResponse(status=status)
    del response.headers["Content-Type"]
    return response


def _return_response_to_vmi(response: HttpResponse) -> HttpResponse:
    logger.info(
        "Returning DPW VMI webhook response.",
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.webhook.response_returned",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: response.status_code,
        },
    )
    return response


@api.exception_handler(DpwVmiAuthenticationError)
def authentication_error(request: HttpRequest, exc: DpwVmiAuthenticationError) -> HttpResponse:
    return api.create_response(
        request,
        {
            "error_code": "WEBHOOK_AUTHENTICATION_FAILED",
            "message": "Webhook authentication failed. Check headers, timestamp, and signature.",
        },
        status=401,
    )


def _validation_error(request: HttpRequest, field: str, reason: str) -> HttpResponse:
    logger.error(
        "DPW VMI webhook body validation failed: %s: %s",
        field,
        reason,
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.webhook.body_validation_failed",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 400,
        },
    )
    return api.create_response(
        request,
        {
            "error_code": "VALIDATION_ERROR",
            "message": "The request body failed validation.",
            "errors": [{"field": field, "reason": reason}],
        },
        status=400,
    )


def _validate_webhook_body(
    request: HttpRequest, body: dict[str, object], event_type: DpwVmiEventType
) -> HttpResponse | None:
    """Validate only the fields IVaaS reads for supported events."""
    if event_type is DpwVmiEventType.REPORT_SUBMISSION:
        metadata = body.get("report_metadata")
        if not isinstance(metadata, dict):
            return _validation_error(request, "report_metadata", "Must be a JSON object.")
        field = "report_metadata.confirmation_code"
        confirmation_code = metadata.get("confirmation_code")
    else:
        field = "confirmation_code"
        confirmation_code = body.get("confirmation_code")

    if not isinstance(confirmation_code, str) or not confirmation_code:
        return _validation_error(request, field, "Must be a non-empty string.")
    if confirmation_code != request.headers.get(VMI_CONFIRMATION_CODE_HEADER):
        return _validation_error(request, field, "Must match X-VMI-Confirmation-Code.")
    return None


def _forward_to_program(
    request: HttpRequest, *, program: DpwVmiProgram, webhook_request_id: str
) -> HttpResponse:
    configuration = cast(DpwVmiAdapterConfig, apps.get_app_config("dpw_vmi_adapter"))
    program_response = forward_webhook(
        request.body,
        program=program,
        timeout_seconds=configuration.program_timeout_seconds,
        vmi_timestamp=request.headers[VMI_TIMESTAMP_HEADER],
        confirmation_code=request.headers.get(VMI_CONFIRMATION_CODE_HEADER),
        webhook_request_id=webhook_request_id,
    )
    response = HttpResponse(program_response.body, status=program_response.status_code)
    if program_response.content_type is None:
        del response.headers["Content-Type"]
    else:
        response.headers["Content-Type"] = program_response.content_type
    return response


def _routing_error(request: HttpRequest, *, field: str, status: int) -> HttpResponse:
    logger.warning(
        "DPW VMI webhook could not be routed.",
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.webhook.routing_failed",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: status,
        },
    )
    return api.create_response(
        request,
        {
            "error_code": "ROUTING_ERROR",
            "message": "Webhook could not be routed.",
            "errors": [{"field": field, "reason": "Unknown or conflicting routing identifier."}],
        },
        status=status,
    )


def _report_program(
    request: HttpRequest, body: dict[str, object], configuration: DpwVmiAdapterConfig
) -> DpwVmiProgram | HttpResponse:
    authenticated_programs = cast(frozenset[str], request.auth)  # type: ignore[attr-defined]
    legacy_program_id = configuration.legacy_webhook_program_id
    client_information = body.get("client_information")
    if (
        legacy_program_id is not None
        and authenticated_programs == frozenset({legacy_program_id})
        and (
            client_information is None
            or (isinstance(client_information, dict) and "program_id" not in client_information)
        )
    ):
        return configuration.programs_by_id[legacy_program_id]
    if not isinstance(client_information, dict):
        return _validation_error(request, "client_information", "Must be a JSON object.")
    program_id = client_information.get("program_id")
    verification_id = client_information.get("verification_id")
    if not isinstance(program_id, str) or not program_id:
        return _validation_error(
            request, CLIENT_INFORMATION_PROGRAM_ID_FIELD, "Must be a non-empty string."
        )
    program = configuration.programs_by_id.get(program_id)
    if program is None:
        return _routing_error(request, field=CLIENT_INFORMATION_PROGRAM_ID_FIELD, status=422)
    if program_id not in authenticated_programs:
        return _routing_error(request, field=CLIENT_INFORMATION_PROGRAM_ID_FIELD, status=422)
    if (
        authenticated_programs == frozenset({program_id})
        and program_id == configuration.legacy_webhook_program_id
    ):
        return program
    if not isinstance(verification_id, str):
        return _validation_error(
            request, CLIENT_INFORMATION_VERIFICATION_ID_FIELD, "Must be a UUID."
        )
    try:
        invitation_id = UUID(verification_id)
    except ValueError:
        return _validation_error(
            request, CLIENT_INFORMATION_VERIFICATION_ID_FIELD, "Must be a UUID."
        )
    metadata = cast(dict[str, object], body["report_metadata"])
    try:
        accepted = record_report_program(
            confirmation_code=cast(str, metadata["confirmation_code"]),
            verification_id=invitation_id,
            program_id=program_id,
        )
    except DjangoDatabaseError:
        logger.exception("Failed to store DPW VMI report routing.")
        return _empty_response(status=503)
    if not accepted:
        return _routing_error(request, field=CLIENT_INFORMATION_VERIFICATION_ID_FIELD, status=422)
    return program


def _managed_object_key(
    request: HttpRequest, body: dict[str, object], *, allowed_prefix: str
) -> str | HttpResponse:
    value = body.get("uri")
    if not isinstance(value, str) or not value:
        return _validation_error(request, "uri", "Must be a non-empty string.")
    if "://" in value:
        return _validation_error(request, "uri", "Must be an S3 object key, not a URL.")
    try:
        encoded_value = value.encode()
    except UnicodeEncodeError:
        return _validation_error(request, "uri", "Must be valid UTF-8.")
    if len(encoded_value) > 1024:
        return _validation_error(request, "uri", "Must be at most 1024 bytes.")
    if value.endswith(".tar.gz.gpg"):
        return _validation_error(request, "uri", "Must identify an unencrypted .tar.gz file.")
    if not value.endswith(".tar.gz"):
        return _validation_error(request, "uri", "Must end in .tar.gz.")
    if not value.startswith(allowed_prefix):
        return _validation_error(request, "uri", "Must be under the configured inbox prefix.")
    return value


def _delivery_conflict(request: HttpRequest, *, delivery_id: int) -> HttpResponse:
    logger.error(
        "Rejected conflicting DPW VMI document delivery for DpwVmiDocumentDelivery id %s.",
        delivery_id,
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.delivery.conflict",
            LogField.ERROR_TYPE.value: "delivery_identity_conflict",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 422,
        },
    )
    return api.create_response(
        request,
        {
            "error_code": "DELIVERY_CONFLICT",
            "message": "A different object was already accepted for this transmission.",
            "errors": [{"field": "uri", "reason": "Conflicts with the accepted object key."}],
        },
        status=422,
    )


def _unsupported_transmission_method(
    request: HttpRequest, transmission_method: str
) -> HttpResponse:
    logger.error(
        "Rejected unsupported transmission method for IVaaS-managed delivery: %r.",
        transmission_method[:100],
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.delivery.unsupported_transmission_method",
            LogField.ERROR_TYPE.value: "unsupported_transmission_method",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 422,
        },
    )
    return api.create_response(
        request,
        {
            "error_code": "UNSUPPORTED_TRANSMISSION_METHOD",
            "message": "The transmission method is not supported for IVaaS-managed delivery.",
            "errors": [{"field": "transmission_method", "reason": "Must be s3."}],
        },
        status=422,
    )


def _handle_managed_transmission_complete(
    request: HttpRequest,
    body: dict[str, object],
    *,
    configuration: DpwVmiAdapterConfig,
    program: DpwVmiProgram,
) -> HttpResponse:
    transmission_method = body.get("transmission_method")
    if not isinstance(transmission_method, str) or not transmission_method:
        return _validation_error(request, "transmission_method", "Must be a non-empty string.")
    if transmission_method != "s3":
        return _unsupported_transmission_method(request, transmission_method)

    object_key = _managed_object_key(
        request,
        body,
        allowed_prefix=configuration.s3_inbox_prefix,
    )
    if isinstance(object_key, HttpResponse):
        return object_key
    if not object_key.startswith(program.s3_destination_prefix):
        return _validation_error(request, "uri", "Must be under the program destination prefix.")

    try:
        delivery, acceptance = accept_document_delivery(
            program_id=program.program_id,
            confirmation_code=cast(str, body["confirmation_code"]),
            source_object_key=object_key,
            raw_body=request.body,
            vmi_timestamp=request.headers[VMI_TIMESTAMP_HEADER],
        )
    except DjangoDatabaseError:
        logger.exception(
            "Failed to store DPW VMI document delivery.",
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.delivery.store_failed",
                LogField.ERROR_TYPE.value: "database_error",
                LogField.HTTP_RESPONSE_STATUS_CODE.value: 503,
            },
        )
        return _empty_response(status=503)

    if acceptance is DeliveryAcceptance.CONFLICT:
        return _delivery_conflict(request, delivery_id=delivery.pk)

    event_name = (
        "dpw_vmi.delivery.created"
        if acceptance is DeliveryAcceptance.CREATED
        else "dpw_vmi.delivery.duplicate"
    )
    logger.info(
        "DPW VMI document delivery %s with DpwVmiDocumentDelivery id %s.",
        acceptance,
        delivery.pk,
        extra={
            LogField.EVENT_NAME.value: event_name,
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 200,
        },
    )
    return _empty_response()


def _handle_transmission_complete(
    request: HttpRequest,
    body: dict[str, object],
    *,
    webhook_request_id: str,
) -> HttpResponse:
    configuration = cast(DpwVmiAdapterConfig, apps.get_app_config("dpw_vmi_adapter"))
    authenticated_programs = cast(frozenset[str], request.auth)  # type: ignore[attr-defined]
    legacy_program_id = configuration.legacy_webhook_program_id
    if legacy_program_id is not None and authenticated_programs == frozenset({legacy_program_id}):
        legacy_program = configuration.programs_by_id[legacy_program_id]
        return _forward_to_program(
            request, program=legacy_program, webhook_request_id=webhook_request_id
        )
    # DPW transmits reports and files in separate jobs, so completion can arrive before
    # the report creates this code-to-program mapping. A 503 requests a retry, but
    # delivery still depends on the report arriving before DPW exhausts its retries.
    try:
        program_id = program_for_confirmation_code(cast(str, body["confirmation_code"]))
    except DjangoDatabaseError:
        logger.exception("Failed to read DPW VMI report routing.")
        return _empty_response(status=503)
    if program_id is None:
        return _routing_error(request, field="confirmation_code", status=503)
    program = configuration.programs_by_id.get(program_id)
    if program is None:
        return _routing_error(request, field="confirmation_code", status=503)
    if program_id not in authenticated_programs:
        return _routing_error(request, field="confirmation_code", status=422)
    if not program.managed_vmi_file_delivery_enabled:
        return _forward_to_program(request, program=program, webhook_request_id=webhook_request_id)
    return _handle_managed_transmission_complete(
        request, body, configuration=configuration, program=program
    )


def _handle_webhook(request: HttpRequest, *, webhook_request_id: str) -> HttpResponse:
    try:
        body = json.loads(request.body, parse_constant=reject_non_json_constant)
    except ValueError, RecursionError:
        return _validation_error(request, "body", "Must be valid JSON.")
    if not isinstance(body, dict):
        return _validation_error(request, "body", "Must be a JSON object.")

    raw_event_type = body.get("event_type", DpwVmiEventType.REPORT_SUBMISSION)
    try:
        event_type = DpwVmiEventType(raw_event_type)
    except ValueError, TypeError:
        event_type = None
    if event_type is None:
        logger.warning(
            "Ignored unsupported DPW VMI webhook event type: %s.",
            raw_event_type,
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.webhook.unsupported_event_type",
                LogField.ERROR_TYPE.value: "unsupported_event_type",
                LogField.HTTP_RESPONSE_STATUS_CODE.value: 200,
            },
        )
        return _empty_response()

    error = _validate_webhook_body(request, body, event_type)
    if error is not None:
        return error
    logger.info(
        "Handling DPW VMI webhook event type: %s.",
        event_type,
        extra={LogField.EVENT_NAME.value: "dpw_vmi.webhook.event_handling"},
    )
    match event_type:
        case DpwVmiEventType.REPORT_SUBMISSION:
            configuration = cast(DpwVmiAdapterConfig, apps.get_app_config("dpw_vmi_adapter"))
            program = _report_program(request, body, configuration)
            if isinstance(program, HttpResponse):
                return program
            return _forward_to_program(
                request, program=program, webhook_request_id=webhook_request_id
            )
        case DpwVmiEventType.TRANSMISSION_COMPLETE:
            return _handle_transmission_complete(
                request,
                body,
                webhook_request_id=webhook_request_id,
            )


@api.post(config["webhook_path"], auth=DpwVmiSignature(), include_in_schema=False)
def receive_income_report(request: HttpRequest) -> HttpResponse:
    """Forward a direct webhook response or durably accept managed file delivery."""
    webhook_request_id = str(uuid4())
    set_webhook_request_id(webhook_request_id)
    logger.info(
        "Authenticated DPW VMI webhook received.",
        extra={LogField.EVENT_NAME.value: "dpw_vmi.webhook.received"},
    )
    return _return_response_to_vmi(_handle_webhook(request, webhook_request_id=webhook_request_id))


@api.post(
    "/dpw-vmi/v1/invitations",
    auth=api_authentication,
    response={
        201: InvitationResponse,
        **dict.fromkeys((400, 401, 403, 500, 502, 503), Error),
    },
    summary="Create a DPW VMI invitation.",
    openapi_extra={
        "security": get_oauth2_openapi_security_requirement(),
        "responses": {
            201: {
                "headers": {
                    CORRELATION_ID_HEADER_NAME: {
                        "description": "Echo of the valid request Correlation-Id header.",
                        "schema": {"type": "string"},
                    }
                }
            }
        },
    },
)
def create_invitation(
    request: HttpRequest,
    payload: Body[InvitationRequest],
    correlation_id: CorrelationId,
) -> HttpResponse:
    """Add trusted invitation identifiers and return DPW's created link."""

    # Look up the configuration by the authenticated program and validate that invitations
    # are enabled.
    configuration = cast(DpwVmiAdapterConfig, apps.get_app_config("dpw_vmi_adapter"))
    program_id = get_authenticated_program(request).program_id
    program = configuration.programs_by_id.get(program_id)
    if program is None or not program.invitations_enabled:
        raise HttpError(403, "Program is not enabled for DPW VMI invitations.")

    # Caller-provided values cannot override identifiers IVaaS uses to route later reports.
    supplied = payload.custom_attributes
    if supplied.keys() & {"program_id", "correlation_id", "verification_id"}:
        raise HttpError(400, "Invitation custom attributes contain a reserved name.")

    adapter_metrics = configuration.metrics_attributes
    if payload.metrics_attributes.keys() & adapter_metrics.keys():
        raise HttpError(400, "Invitation metrics contain a reserved name.")

    # Extend the caller's attributes with the IVaaS-owned identifiers to route later reports.
    verification_id = uuid4()
    invitation_body = json.loads(request.body)
    invitation_body["custom_attributes"] = {
        **{name: value for name, value in supplied.items() if value is not None},
        "program_id": program_id,
        "correlation_id": correlation_id,
        "verification_id": str(verification_id),
    }

    if adapter_metrics:
        invitation_body["metrics_attributes"] = payload.metrics_attributes | adapter_metrics

    # Store the identifiers in IVaaS and forward the request to DPW, returning their response with
    # our tracking ID.
    try:
        record_invitation(verification_id=verification_id, program_id=program_id)
    except DjangoDatabaseError:
        logger.exception("Failed to store DPW VMI invitation routing.")
        raise HttpError(503, "Invitation request failed.") from None
    try:
        response_body = send_invitation(
            json.dumps(invitation_body).encode(),
            base_url=program.invitation_base_url,
            api_key=program.invitation_api_key,
            timeout_seconds=configuration.invitation_timeout_seconds,
        )
    except InvitationError as error:
        client_status = {400: 400, 401: 500, 503: 503}.get(error.status_code, 502)
        logger.error(
            "DPW VMI invitation request failed with status %s.",
            error.status_code,
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.invitation.failed",
                LogField.ERROR_TYPE.value: error.category,
                LogField.HTTP_RESPONSE_STATUS_CODE.value: client_status,
            },
        )
        raise HttpError(client_status, "Invitation request failed.") from None

    logger.info(
        "DPW VMI invitation created.",
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.invitation.created",
            LogField.HTTP_RESPONSE_STATUS_CODE.value: 201,
        },
    )
    # Return DPW's link fields with the IVaaS ID used to match later reports.
    response = HttpResponse(
        json.dumps({**json.loads(response_body), "verification_id": str(verification_id)}),
        status=201,
        content_type="application/json",
    )
    response[CORRELATION_ID_HEADER_NAME] = correlation_id
    return response
