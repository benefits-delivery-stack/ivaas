"""Tests for shared income-source invocation behavior."""

import logging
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
    VerificationRequest,
)
from ivaas_core.api import LogField, VerificationResponse, invoke_income_source
from ivaas_core.resilience import Resilience


class ScriptedAdapter(IncomeSourceAdapter):
    """Return or raise configured outcomes in order."""

    source_id = "SCRIPTED_1_0"

    def __init__(self, outcomes: list[SourceIncome | IncomeSourceError]) -> None:
        self._outcomes = iter(outcomes)
        self.call_count = 0

    def verify(self, request: VerificationRequest, context: VerificationContext) -> SourceIncome:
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


def _invoke(
    adapter: ScriptedAdapter,
    request: VerificationRequest,
    context: VerificationContext,
    *,
    resilience: Resilience | None = None,
) -> VerificationResponse:
    return invoke_income_source(
        "scripted_adapter",
        adapter.source_id,
        adapter.verify,
        resilience or _resilience(),
        request,
        context,
    )


def test_without_policies_calls_source_once(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.api.verification.logger", mock_logger)
    expected = _source_income()
    adapter = ScriptedAdapter([expected])

    assert _invoke(adapter, verification_request, verification_context) == VerificationResponse(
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


@pytest.mark.parametrize(
    ("error", "status", "level"),
    [
        (SubjectNotFound("no records"), SourceStatus.NO_DATA, logging.INFO),
        (SourceTimeout("timed out"), SourceStatus.UNAVAILABLE, logging.ERROR),
        (SourceUnavailable("refused"), SourceStatus.UNAVAILABLE, logging.ERROR),
        (SourceResponseInvalid("unparseable"), SourceStatus.ERROR, logging.ERROR),
        (IncomeSourceError("other"), SourceStatus.ERROR, logging.ERROR),
    ],
)
def test_contract_exception_becomes_the_source_status(
    error: IncomeSourceError,
    status: SourceStatus,
    level: int,
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.api.verification.logger", mock_logger)
    adapter = ScriptedAdapter([error])

    result = _invoke(adapter, verification_request, verification_context)

    assert result == VerificationResponse(
        verification_id=verification_context.verification_id,
        source_id=adapter.source_id,
        status=status,
        retrieved_at=None,
        raw_income=None,
    )
    assert adapter.call_count == 1
    mock_logger.log.assert_called_once()
    assert mock_logger.log.call_args.args[0] == level
    assert (
        mock_logger.log.call_args.kwargs["extra"][LogField.EVENT_NAME.value]
        == "income_verification.source.completed"
    )


def test_non_contract_exception_propagates(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = ScriptedAdapter([])
    monkeypatch.setattr(adapter, "verify", MagicMock(side_effect=RuntimeError("adapter bug")))

    with pytest.raises(RuntimeError, match="adapter bug"):
        _invoke(adapter, verification_request, verification_context)


def test_open_breaker_stops_retry_without_calling_source(
    verification_request: VerificationRequest,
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

    assert (
        _invoke(adapter, verification_request, verification_context, resilience=resilience).status
        is SourceStatus.UNAVAILABLE
    )
    assert (
        _invoke(adapter, verification_request, verification_context, resilience=resilience).status
        is SourceStatus.UNAVAILABLE
    )
    assert adapter.call_count == 1
