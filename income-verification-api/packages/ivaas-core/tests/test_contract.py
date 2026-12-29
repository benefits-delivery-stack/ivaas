"""Contract tests for the ivaas-core package.

Exercises contract the way the application will use it.
"""

import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from ivaas_core import (
    LAST4_SSN_PATTERN,
    NAME_MAX_LENGTH,
    NAME_MIN_LENGTH,
    NAME_PATTERN,
    SSN_PATTERN,
    IncomeSourceAdapter,
    IncomeSourceError,
    LookbackPeriod,
    SourceIncome,
    SourceResponseInvalid,
    SourceStatus,
    SourceTimeout,
    SourceUnavailable,
    SubjectNotFound,
    VerificationContext,
)


def test_root_import_does_not_load_dependency_bearing_submodules() -> None:
    code = """
import sys
from ivaas_core import LogField

unexpected = {
    "django",
    "ninja",
    "pybreaker",
    "tenacity",
    "ivaas_core.api",
    "ivaas_core.resilience",
}.intersection(sys.modules)
assert not unexpected, unexpected
"""

    result = subprocess.run(  # noqa: S603 - fixed interpreter and source owned by this test
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


def test_portable_validation_constraints_are_public() -> None:
    assert NAME_MIN_LENGTH == 1
    assert NAME_MAX_LENGTH == 256
    assert NAME_PATTERN == r"^[^\x00-\x1F\x7F]+$"
    assert SSN_PATTERN == r"^[0-9]{9}$"
    assert LAST4_SSN_PATTERN == r"^[0-9]{4}$"


class StubSource(IncomeSourceAdapter[str, VerificationContext]):
    source_id = "STUB_1_0"

    def __init__(self, *, subject_exists: bool = True, times_out: bool = False) -> None:
        self.subject_exists = subject_exists
        self.times_out = times_out

    def verify(self, request: str, context: VerificationContext) -> SourceIncome:
        if self.times_out:
            raise SourceTimeout("stub timed out")
        if not self.subject_exists:
            raise SubjectNotFound("stub holds no records")
        return SourceIncome(
            retrieved_at=datetime(2026, 8, 19, tzinfo=UTC),
            raw_income={"entries": [{"employer_name": "Food and Stuff", "gross_wages": "1300.00"}]},
        )


class TestIncomeSourceAdapterInterface:
    def test_conforming_adapter_is_an_income_source(self) -> None:
        assert isinstance(StubSource(), IncomeSourceAdapter)

    def test_interface_cannot_be_instantiated(self) -> None:
        with pytest.raises(TypeError):
            IncomeSourceAdapter()  # type: ignore[abstract]

    def test_verify_returns_source_income(self, verification_context: VerificationContext) -> None:
        result = StubSource().verify("test-request", verification_context)

        assert isinstance(result, SourceIncome)
        assert result.raw_income["entries"] == [
            {"employer_name": "Food and Stuff", "gross_wages": "1300.00"}
        ]

    def test_contract_exceptions_are_caught_by_identity(
        self, verification_context: VerificationContext
    ) -> None:
        with pytest.raises(SubjectNotFound):
            StubSource(subject_exists=False).verify("test-request", verification_context)
        with pytest.raises(SourceTimeout):
            StubSource(times_out=True).verify("test-request", verification_context)

    def test_contract_exceptions_share_a_base(
        self, verification_context: VerificationContext
    ) -> None:
        with pytest.raises(IncomeSourceError):
            StubSource(times_out=True).verify("test-request", verification_context)

    @pytest.mark.parametrize(
        ("exception_type", "status"),
        [
            (IncomeSourceError, SourceStatus.ERROR),
            (SourceResponseInvalid, SourceStatus.ERROR),
            (SourceTimeout, SourceStatus.UNAVAILABLE),
            (SourceUnavailable, SourceStatus.UNAVAILABLE),
            (SubjectNotFound, SourceStatus.NO_DATA),
        ],
    )
    def test_each_exception_declares_its_source_outcome(
        self, exception_type: type[IncomeSourceError], status: SourceStatus
    ) -> None:
        assert exception_type.status is status
        assert exception_type("").status is status

    def test_status_values_include_internal_source_outcomes(self) -> None:
        assert [status.value for status in SourceStatus] == [
            "OK",
            "NO_DATA",
            "UNAVAILABLE",
            "ERROR",
        ]


class TestVerificationContext:
    @pytest.mark.parametrize("field_name", ["correlation_id", "program_id"])
    def test_rejects_empty_identifiers(self, field_name: str) -> None:
        fields = {
            "verification_id": uuid4(),
            "correlation_id": "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:APP-2026-004471",
            "program_id": "TEST_PROGRAM",
            field_name: "",
        }
        with pytest.raises(ValueError, match=f"{field_name} must not be empty"):
            VerificationContext(**fields)  # type: ignore[arg-type]


class TestLookbackPeriod:
    def test_rejects_end_before_start(self) -> None:
        with pytest.raises(ValueError, match="must not precede"):
            LookbackPeriod(start_date=date(2026, 6, 30), end_date=date(2026, 1, 1))

    def test_single_day_window_is_valid(self) -> None:
        day = date(2026, 3, 15)

        assert LookbackPeriod(start_date=day, end_date=day).start_date == day


class TestSourceIncome:
    def test_rejects_naive_retrieved_at(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            SourceIncome(retrieved_at=datetime(2026, 8, 19), raw_income={})

    def test_raw_income_is_required(self) -> None:
        with pytest.raises(TypeError):
            SourceIncome(retrieved_at=datetime(2026, 8, 19, tzinfo=UTC))  # type: ignore[call-arg]

    def test_raw_income_defensively_copies_the_input_mapping(self) -> None:
        source_dict: dict[str, object] = {"quarters": (1, 2)}
        result = SourceIncome(
            retrieved_at=datetime(2026, 8, 19, tzinfo=UTC),
            raw_income=source_dict,
        )
        source_dict["quarters"] = (1, 2, 3)
        source_dict["extra"] = True

        assert result.raw_income["quarters"] == (1, 2)
        assert "extra" not in result.raw_income

    def test_dtos_serialize_with_dataclasses_asdict(self) -> None:
        result = SourceIncome(
            retrieved_at=datetime(2026, 8, 19, tzinfo=UTC),
            raw_income={"entries": []},
        )

        assert asdict(result)["raw_income"] == {"entries": []}
