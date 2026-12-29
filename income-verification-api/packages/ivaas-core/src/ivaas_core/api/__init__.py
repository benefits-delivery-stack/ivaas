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
    RequestContextFilter,
    RequestContextMiddleware,
    set_application_id,
    set_verification_id,
    set_webhook_request_id,
)
from ivaas_core.api.verification import (
    ERROR_RESPONSE_MODELS,
    CorrelationId,
    Error,
    VerificationResponse,
    get_oauth2_openapi_security_requirement,
    openapi_responses,
)

# TODO: Migrate all adapters to `from ivaas_core import LogField`, then remove this re-export.
from ivaas_core.log_fields import LogField

__all__ = [
    "CORRELATION_ID_HEADER_NAME",
    "CORRELATION_ID_MAX_LENGTH",
    "CORRELATION_ID_PATTERN",
    "ERRORS",
    "ERROR_RESPONSE_MODELS",
    "AuthFailureReason",
    "AuthenticatedProgram",
    "AuthenticationFailure",
    "AuthenticationInfrastructureFailure",
    "AuthorizationFailure",
    "CorrelationId",
    "Error",
    "ErrorCode",
    "LogField",
    "ProgramOAuth2ClientCredentials",
    "RequestContextFilter",
    "RequestContextMiddleware",
    "VerificationResponse",
    "get_api_authentication",
    "get_authenticated_program",
    "get_oauth2_openapi_security_requirement",
    "openapi_responses",
    "register_exception_handlers",
    "set_application_id",
    "set_verification_id",
    "set_webhook_request_id",
]
