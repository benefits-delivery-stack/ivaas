"""Request-scoped context exposed to application logging."""

import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass, replace
from enum import StrEnum
from inspect import iscoroutinefunction, markcoroutinefunction
from time import monotonic_ns
from typing import cast

from django.http import HttpRequest, HttpResponseBase

from ivaas_core.api.correlation_id import (
    CORRELATION_ID_HEADER_NAME,
    validated_correlation_id,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RequestLogContext:
    correlation_id: str | None = None
    webhook_request_id: str | None = None
    client_id: str | None = None
    program_id: str | None = None
    application_id: str | None = None
    verification_id: str | None = None


_empty_request_log_context = RequestLogContext()
_request_log_context: ContextVar[RequestLogContext] = ContextVar(
    "ivaas_request_log_context", default=_empty_request_log_context
)

SyncGetResponse = Callable[[HttpRequest], HttpResponseBase]
AsyncGetResponse = Callable[[HttpRequest], Awaitable[HttpResponseBase]]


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
    SOURCE_ID = "ivaas.source.id"
    SOURCE_STAGE = "ivaas.source.stage"
    SOURCE_HTTP_STATUS_CODE = "ivaas.source.http.status_code"


def get_correlation_id() -> str | None:
    """Return the current request correlation ID when one was validated."""
    return _request_log_context.get().correlation_id


def _update_request_log_context(**changes: str) -> None:
    """Update context only while request middleware owns its lifecycle."""
    context = _request_log_context.get()
    if context is _empty_request_log_context:
        return
    _request_log_context.set(replace(context, **changes))


def set_verification_id(verification_id: str) -> None:
    """Correlate logs for an accepted verification."""
    _update_request_log_context(verification_id=verification_id)


def set_application_id(application_id: str) -> None:
    """Add the program's application identifier when supplied by an adapter."""
    _update_request_log_context(application_id=application_id)


def set_webhook_request_id(webhook_request_id: str) -> None:
    """Correlate logs produced while handling one inbound webhook request."""
    _update_request_log_context(webhook_request_id=webhook_request_id)


def set_client_log_context(client_id: str) -> None:
    """Add the client identity from a successfully verified access token."""
    _update_request_log_context(client_id=client_id)


def set_program_log_context(program_id: str) -> None:
    """Add the non-PII IVaaS program identity resolved during authentication."""
    _update_request_log_context(program_id=program_id)


def _bind_request_log_context(request: HttpRequest) -> Token[RequestLogContext]:
    """Start a fresh request log context; reset it with the returned token."""
    return _request_log_context.set(
        RequestLogContext(
            correlation_id=validated_correlation_id(request.headers.get(CORRELATION_ID_HEADER_NAME))
        )
    )


class RequestContextFilter(logging.Filter):
    """Add allowlisted request context to each application log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        context = _request_log_context.get()
        if context.correlation_id is not None:
            setattr(record, LogField.CORRELATION_ID.value, context.correlation_id)
        if context.webhook_request_id is not None:
            setattr(
                record,
                LogField.WEBHOOK_REQUEST_ID.value,
                context.webhook_request_id,
            )
        if context.client_id is not None:
            setattr(record, LogField.AUTH_CLIENT_ID.value, context.client_id)
        if context.program_id is not None:
            setattr(record, LogField.PROGRAM_ID.value, context.program_id)
        if context.application_id is not None:
            setattr(record, LogField.APPLICATION_ID.value, context.application_id)
        if context.verification_id is not None:
            setattr(record, LogField.VERIFICATION_ID.value, context.verification_id)
        return True


def _log_completed_request(
    request: HttpRequest, response: HttpResponseBase, started_ns: int
) -> None:
    """Log response metadata while the logging context is still bound."""
    fields = {
        LogField.HTTP_REQUEST_METHOD.value: request.method,
        LogField.HTTP_RESPONSE_STATUS_CODE.value: response.status_code,
        LogField.REQUEST_DURATION_MS.value: (monotonic_ns() - started_ns) // 1_000_000,
    }
    # Unmatched paths can contain arbitrary caller input.
    if request.resolver_match is not None:
        fields[LogField.URL_PATH.value] = request.path
    logger.info("Request completed", extra=fields)


class RequestContextMiddleware:
    """Bind request context and log each completed request.

    Duration runs from middleware entry until the response returns.
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: SyncGetResponse | AsyncGetResponse) -> None:
        self.get_response = get_response
        self.async_mode = iscoroutinefunction(get_response)
        if self.async_mode:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> HttpResponseBase | Awaitable[HttpResponseBase]:
        if self.async_mode:
            return self._async_call(request)

        started_ns = monotonic_ns()
        token = _bind_request_log_context(request)
        try:
            response = cast(SyncGetResponse, self.get_response)(request)
            _log_completed_request(request, response, started_ns)
            return response
        finally:
            _request_log_context.reset(token)

    async def _async_call(self, request: HttpRequest) -> HttpResponseBase:
        started_ns = monotonic_ns()
        token = _bind_request_log_context(request)
        try:
            response = await cast(AsyncGetResponse, self.get_response)(request)
            _log_completed_request(request, response, started_ns)
            return response
        finally:
            _request_log_context.reset(token)
