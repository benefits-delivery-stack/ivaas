import logging
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from django.test import override_settings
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
from ivaas_core.resilience import Resilience

from adapter_engine.engine import AdapterEngine, engine
from adapter_engine.registry import (
    INCOME_SOURCE_ADAPTERS,
    AdapterRegistry,
    InitializedAdapter,
    registry,
)
from income_verification.schemas import SourceResult


class ScriptedAdapter(IncomeSourceAdapter):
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


def _ok(income: SourceIncome) -> SourceResult:
    return SourceResult(
        source_id=ScriptedAdapter.source_id,
        status=SourceStatus.OK,
        retrieved_at=income.retrieved_at,
        raw_income=income.raw_income,
    )


def _resilience(name: str = "stub") -> Resilience:
    return Resilience.from_declaration(
        name,
        {"retry_policy": None, "circuit_breaker": None},
    )


def _engine(
    outcomes: list[SourceIncome | IncomeSourceError],
    *,
    retry_policy: object = None,
    circuit_breaker: object = None,
) -> tuple[AdapterEngine, ScriptedAdapter, InitializedAdapter]:
    adapter = ScriptedAdapter(outcomes)
    initialized_adapter = InitializedAdapter(
        adapter,
        Resilience.from_declaration(
            "stub",
            {
                "retry_policy": retry_policy,
                "circuit_breaker": circuit_breaker,
            },
        ),
    )
    registry_mock = MagicMock(spec=AdapterRegistry)
    registry_mock.adapters = {"stub": initialized_adapter}
    return AdapterEngine(registry_mock), adapter, initialized_adapter


def _only_status(
    adapter_engine: AdapterEngine, request: VerificationRequest, context: VerificationContext
) -> SourceStatus:
    [result] = adapter_engine.verify(request, context)
    return result.status


def test_without_policies_calls_adapter_once(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("adapter_engine.engine.logger", mock_logger)
    expected = _source_income()
    adapter_engine, adapter, _initialized_adapter = _engine([expected])

    assert adapter_engine.verify(verification_request, verification_context) == [_ok(expected)]
    assert adapter.call_count == 1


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
    monkeypatch.setattr("adapter_engine.engine.logger", mock_logger)
    adapter_engine, adapter, _initialized_adapter = _engine([error])

    [result] = adapter_engine.verify(verification_request, verification_context)

    assert result.source_id == ScriptedAdapter.source_id
    assert result.status is status
    assert result.raw_income is None
    assert result.retrieved_at is None
    assert adapter.call_count == 1
    mock_logger.log.assert_called_once()
    assert mock_logger.log.call_args.args[0] == level


def test_non_contract_exception_propagates(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter_engine, adapter, _initialized_adapter = _engine([])
    monkeypatch.setattr(adapter, "verify", MagicMock(side_effect=RuntimeError("adapter bug")))

    with pytest.raises(RuntimeError, match="adapter bug"):
        adapter_engine.verify(verification_request, verification_context)


def test_open_breaker_stops_retry_without_calling_adapter(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
) -> None:
    adapter_engine, adapter, _initialized_adapter = _engine(
        [SourceUnavailable("failure")],
        retry_policy={
            "max_attempts": 3,
            "backoff": {"strategy": "fixed", "seconds": 0},
        },
        circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30},
    )

    assert (
        _only_status(adapter_engine, verification_request, verification_context)
        is SourceStatus.UNAVAILABLE
    )
    assert (
        _only_status(adapter_engine, verification_request, verification_context)
        is SourceStatus.UNAVAILABLE
    )
    assert adapter.call_count == 1


def test_django_engine_uses_refreshed_registry(
    verification_request: VerificationRequest,
    verification_context: VerificationContext,
) -> None:
    declarations = {
        "stub": {
            "class": "tests.adapter_engine.fixtures.StubSource",
            "enabled": True,
            "retry_policy": None,
            "circuit_breaker": None,
        }
    }
    with override_settings(**{INCOME_SOURCE_ADAPTERS: declarations}):
        registry.refresh_from_settings()
        [result] = engine.verify(verification_request, verification_context)

    assert result.source_id == "STUB_1_0"
    assert result.status is SourceStatus.NO_DATA


def test_uses_the_first_enabled_adapter(
    verification_request: VerificationRequest, verification_context: VerificationContext
) -> None:
    expected = _source_income()
    first_adapter = ScriptedAdapter([expected])
    second_adapter = ScriptedAdapter([_source_income()])
    registry_mock = MagicMock(spec=AdapterRegistry)
    registry_mock.adapters = {
        "first": InitializedAdapter(first_adapter, _resilience("first")),
        "second": InitializedAdapter(second_adapter, _resilience("second")),
    }

    assert AdapterEngine(registry_mock).verify(verification_request, verification_context) == [
        _ok(expected)
    ]
    assert first_adapter.call_count == 1
    assert second_adapter.call_count == 0


def test_no_enabled_adapters_is_an_error(
    verification_request: VerificationRequest, verification_context: VerificationContext
) -> None:
    with pytest.raises(LookupError, match="no income source adapters are enabled"):
        engine.verify(verification_request, verification_context)
