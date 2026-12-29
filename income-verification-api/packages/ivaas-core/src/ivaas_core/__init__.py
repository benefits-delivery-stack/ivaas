"""Shared contracts and integration support for the ivaas platform and its adapters.

Everything the application and adapters share lives here, and nothing else.
"""

from ivaas_core.adapter import IncomeSourceAdapter
from ivaas_core.constraints import (
    LAST4_SSN_PATTERN,
    NAME_MAX_LENGTH,
    NAME_MIN_LENGTH,
    NAME_PATTERN,
    SSN_PATTERN,
)
from ivaas_core.exceptions import (
    IncomeSourceError,
    SourceResponseInvalid,
    SourceTimeout,
    SourceUnavailable,
    SubjectNotFound,
    UnsupportedLookbackPeriod,
)
from ivaas_core.log_fields import LogField
from ivaas_core.models import (
    LookbackPeriod,
    SourceIncome,
    SourceStatus,
    VerificationContext,
)

__all__ = [
    "LAST4_SSN_PATTERN",
    "NAME_MAX_LENGTH",
    "NAME_MIN_LENGTH",
    "NAME_PATTERN",
    "SSN_PATTERN",
    "IncomeSourceAdapter",
    "IncomeSourceError",
    "LogField",
    "LookbackPeriod",
    "SourceIncome",
    "SourceResponseInvalid",
    "SourceStatus",
    "SourceTimeout",
    "SourceUnavailable",
    "SubjectNotFound",
    "UnsupportedLookbackPeriod",
    "VerificationContext",
]
