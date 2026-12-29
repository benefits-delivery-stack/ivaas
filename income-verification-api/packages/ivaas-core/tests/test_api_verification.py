"""Tests for shared income-source invocation behavior."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from ivaas_core import (
    IncomeSourceAdapter,
    IncomeSourceError,
    SourceIncome,
    SourceResponseInvalid,
    SourceStatus,
    SourceTimeout,
    SourceUnavailable,
    SubjectNotFound,
    VerificationContext,
)
from ivaas_core.api import LogField, VerificationResponse
from ivaas_core.resilience import Resilience


class ScriptedAdapter(IncomeSourceAdapter[str, VerificationContext]):
    """Return or raise configured outcomes in order."""

    source_id = "SCRIPTED_1_0"

    def __init__(self, outcomes: list[SourceIncome | IncomeSourceError]) -> None:
        self._outcomes = iter(outcomes)
        self.call_count = 0

    def verify(self, request: str, context: VerificationContext) -> SourceIncome:
        self.call_count += 1
        outcome = next(self._outcomes)
        if isinstance(outcome, IncomeSourceError):
            raise outcome
        return outcome


def _source_income() -> SourceIncome:
    return SourceIncome(retrieved_at=datetime.now(tz=UTC), raw_income={"records": 1})


def _resilience(*, retry_policy: object = None, circuit_breaker: object = None) -> Resilience:
    return Resilience.from_declaration(
        "scripted_adapter",
        {
            "retry_policy": retry_policy,
            "circuit_breaker": circuit_breaker,
        },
    )


def test_without_policies_calls_source_once(
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.adapter.logger", mock_logger)
    expected = _source_income()
    adapter = ScriptedAdapter([expected])

    assert adapter.verify_with_resilience(
        "test-request", verification_context
    ) == VerificationResponse(
        verification_id=verification_context.verification_id,
        source_id=adapter.source_id,
        status=SourceStatus.OK,
        retrieved_at=expected.retrieved_at,
        raw_income=expected.raw_income,
    )
    assert adapter.call_count == 1
    event_names = [
        call.kwargs["extra"][LogField.EVENT_NAME.value] for call in mock_logger.info.call_args_list
    ]
    assert event_names == [
        "income_verification.source.invoked",
        "income_verification.source.completed",
    ]
    assert mock_logger.info.call_args.kwargs["extra"]["ivaas.source.status"] == "OK"


def test_completed_lookup_without_data_returns_success(
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.adapter.logger", mock_logger)
    adapter = ScriptedAdapter([SubjectNotFound("no records")])

    assert adapter.verify_with_resilience(
        "test-request", verification_context
    ) == VerificationResponse(
        verification_id=verification_context.verification_id,
        source_id=adapter.source_id,
        status=SourceStatus.NO_DATA,
        retrieved_at=None,
        raw_income=None,
    )
    assert adapter.call_count == 1
    assert mock_logger.log.call_args.kwargs["extra"]["ivaas.source.status"] == "NO_DATA"


@pytest.mark.parametrize(
    "failure_type",
    [SourceTimeout, SourceUnavailable, SourceResponseInvalid, IncomeSourceError],
)
def test_source_failure_propagates(
    failure_type: type[IncomeSourceError],
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.adapter.logger", mock_logger)
    failure = failure_type("source failure")
    adapter = ScriptedAdapter([failure])

    with pytest.raises(failure_type) as exc_info:
        adapter.verify_with_resilience("test-request", verification_context)

    assert exc_info.value is failure
    assert adapter.call_count == 1
    assert mock_logger.log.call_args.kwargs["extra"]["ivaas.source.status"] == failure.status.value


def test_non_contract_exception_propagates(
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = ScriptedAdapter([])
    monkeypatch.setattr(adapter, "verify", MagicMock(side_effect=RuntimeError("adapter bug")))

    with pytest.raises(RuntimeError, match="adapter bug"):
        adapter.verify_with_resilience("test-request", verification_context)


def test_open_breaker_stops_retry_without_calling_source(
    verification_context: VerificationContext,
) -> None:
    adapter = ScriptedAdapter([SourceUnavailable("failure")])
    resilience = _resilience(
        retry_policy={
            "max_attempts": 3,
            "backoff": {"strategy": "fixed", "seconds": 0},
        },
        circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30},
    )

    for _ in range(2):
        with pytest.raises(SourceUnavailable):
            adapter.verify_with_resilience("test-request", verification_context, resilience)
    assert adapter.call_count == 1
