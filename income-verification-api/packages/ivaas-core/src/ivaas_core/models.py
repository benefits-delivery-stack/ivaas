"""Shared verification context and income result types.

Adapters define and validate their request payloads.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID


@dataclass(frozen=True, slots=True)
class LookbackPeriod:
    """The window of time to return income for, both bounds inclusive.

    An adapter that cannot reach back to `start_date` should raise, so that returned data is
    unambiguously representative of the whole period
    """

    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        if self.end_date < self.start_date:
            raise ValueError("end_date must not precede start_date")


class SourceStatus(StrEnum):
    """The outcome of one datasource lookup, in the API's per-source `status` vocabulary.

    ivaas reports it on the verification response. Each contract exception declares the
    status it maps to, so an adapter that records outcomes at the datasource
    reports the same status ivaas will.
    """

    OK = "OK"
    NO_DATA = "NO_DATA"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class VerificationContext:
    """Identifiers shared by all accepted verifications."""

    verification_id: UUID
    correlation_id: str
    program_id: str

    def __post_init__(self) -> None:
        if not self.correlation_id:
            raise ValueError("correlation_id must not be empty")
        if not self.program_id:
            raise ValueError("program_id must not be empty")


@dataclass(frozen=True, slots=True)
class SourceIncome:
    """What an adapter returns for a successful lookup.

    The application must wrap this in the API's per-source envelope (source id,
    status). `retrieved_at` is an instant and must be timezone-aware.
    The adapter defines `raw_income`'s shape and contents, and
    documents them alongside the adapter.
    """

    retrieved_at: datetime
    raw_income: Mapping[str, object]

    def __post_init__(self) -> None:
        if self.retrieved_at.utcoffset() is None:
            raise ValueError("retrieved_at must be timezone-aware")
        object.__setattr__(self, "raw_income", dict(self.raw_income))
