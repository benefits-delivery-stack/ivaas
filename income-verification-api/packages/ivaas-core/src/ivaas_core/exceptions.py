"""Exception types raised by income datasource adapters.

Adapters catch vendor errors (HTTP client errors, datasource API errors) and
re-raise these. Application code only ever catches these contract types.

Each class declares a source outcome for adapter telemetry and auditing.
The program-facing API maps failures to HTTP error responses.
"""

from typing import ClassVar

from ivaas_core.models import SourceStatus


class IncomeSourceError(Exception):
    """Base for all errors raised by an income datasource adapter."""

    status: ClassVar[SourceStatus] = SourceStatus.ERROR

    def __init__(
        self,
        *args: object,
        source_stage: str | None = None,
        source_http_status: int | None = None,
    ) -> None:
        """Accept a fixed stage label and vendor HTTP status for terminal logs.

        The log formatter emits the stage verbatim, so use a static step name.
        """
        super().__init__(*args)
        self.source_stage = source_stage
        self.source_http_status = source_http_status


class SourceTimeout(IncomeSourceError):
    """The datasource did not answer within the adapter's configured timeout bound."""

    status = SourceStatus.UNAVAILABLE


class SourceUnavailable(IncomeSourceError):
    """The datasource could not be reached or refused to serve the request."""

    status = SourceStatus.UNAVAILABLE


class SourceResponseInvalid(IncomeSourceError):
    """The datasource answered, but its response could not be parsed.

    Raise instead of letting vendor parsing errors escape, so the message
    can be sanitized at the point where the raw payload is still in hand.
    """


class UnsupportedLookbackPeriod(IncomeSourceError):
    """The requested lookback period falls outside the source's supported window."""


class SubjectNotFound(IncomeSourceError):
    """The datasource answered, but no data was found based on the request parameters."""

    status = SourceStatus.NO_DATA
