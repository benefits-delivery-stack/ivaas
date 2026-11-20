"""Django and Ninja support for program-facing IVaaS adapter APIs.

The host supplies ``API_AUTHENTICATION`` in Django settings. Adapter applications
own and validate any entries they consume from the host's ``PROGRAMS`` setting.
"""

from ivaas_core.api.authentication import (
    AuthenticatedProgram,
    AuthenticationFailure,
    AuthenticationInfrastructureFailure,
    AuthFailureReason,
    AuthorizationFailure,
    ProgramOAuth2ClientCredentials,
    get_authenticated_program,
)
from ivaas_core.api.configuration import get_api_authentication
from ivaas_core.api.correlation_id import (
    CORRELATION_ID_HEADER_NAME,
    CORRELATION_ID_MAX_LENGTH,
    CORRELATION_ID_PATTERN,
)
from ivaas_core.api.error_codes import (
    ERRORS,
    ErrorCode,
)
from ivaas_core.api.errors import register_exception_handlers
from ivaas_core.api.request_context import (
    LogField,
    RequestContextFilter,
    RequestContextMiddleware,
    set_verification_log_context,
    set_webhook_request_id,
)

__all__ = [
    "CORRELATION_ID_HEADER_NAME",
    "CORRELATION_ID_MAX_LENGTH",
    "CORRELATION_ID_PATTERN",
    "ERRORS",
    "AuthFailureReason",
    "AuthenticatedProgram",
    "AuthenticationFailure",
    "AuthenticationInfrastructureFailure",
    "AuthorizationFailure",
    "ErrorCode",
    "LogField",
    "ProgramOAuth2ClientCredentials",
    "RequestContextFilter",
    "RequestContextMiddleware",
    "get_api_authentication",
    "get_authenticated_program",
    "register_exception_handlers",
    "set_verification_log_context",
    "set_webhook_request_id",
]
