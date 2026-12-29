"""Structured log fields shared by IVaaS and its adapters."""

from enum import StrEnum


class LogField(StrEnum):
    """The only structured `extra` keys emitted by the JSON formatter."""

    EVENT_NAME = "event.name"
    ERROR_TYPE = "error.type"
    ERROR_CODE = "error.code"
    VALIDATION_ERROR_COUNT = "validation.error.count"
    VALIDATION_ERRORS = "validation.errors"
    AUTH_FAILURE_REASON = "auth.failure.reason"
    AUTH_CLIENT_ID = "auth.client.id"
    HTTP_REQUEST_METHOD = "http.request.method"
    HTTP_RESPONSE_STATUS_CODE = "http.response.status_code"
    URL_PATH = "url.path"
    EXCEPTION_TYPE = "exception.type"
    EXCEPTION_ORIGIN_MODULE = "exception.origin.module"
    EXCEPTION_ORIGIN_FUNCTION = "exception.origin.function"
    EXCEPTION_ORIGIN_LINE = "exception.origin.line"
    CORRELATION_ID = "ivaas.correlation.id"
    # Ephemeral ID for tracing one webhook request across network hops.
    WEBHOOK_REQUEST_ID = "webhook_request_id"
    PROGRAM_ID = "ivaas.program.id"
    DELIVERY_ID = "delivery.id"
    DELIVERY_STAGE = "delivery.stage"
    DELIVERY_ATTEMPT = "delivery.attempt"
    APPLICATION_ID = "ivaas.application.id"
    VERIFICATION_ID = "ivaas.verification.id"
    REQUEST_DURATION_MS = "ivaas.request.duration_ms"
    DURATION_MS = "duration_ms"
    SOURCE_ID = "ivaas.source.id"
    # External Datasource ID for triage (e.g. Equifax's transactionId)
    SOURCE_TRANSACTION_ID = "ivaas.source.transaction.id"
    SOURCE_STATUS = "ivaas.source.status"
    SOURCE_STAGE = "ivaas.source.stage"
    SOURCE_HTTP_STATUS_CODE = "ivaas.source.http.status_code"
