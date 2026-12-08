"""Tests for shared retry and circuit-breaker behavior."""

from collections.abc import Mapping
from unittest.mock import MagicMock

import pytest
from ivaas_core import (
    IncomeSourceError,
    SourceResponseInvalid,
    SourceTimeout,
    SourceUnavailable,
)
from ivaas_core.resilience import Resilience


def declaration(
    *,
    retry_policy: object = None,
    circuit_breaker: object = None,
) -> Mapping[str, object]:
    return {
        "retry_policy": retry_policy,
        "circuit_breaker": circuit_breaker,
    }


@pytest.mark.parametrize("policy_name", ["retry_policy", "circuit_breaker"])
def test_requires_each_policy_declaration(policy_name: str) -> None:
    settings = dict(declaration())
    del settings[policy_name]

    with pytest.raises(ValueError, match=policy_name):
        Resilience.from_declaration("stub", settings)


@pytest.mark.parametrize("raw_value", [False, {}, 0])
def test_rejects_falsy_non_null_retry_policy(raw_value: object) -> None:
    with pytest.raises(ValueError, match="retry_policy is invalid"):
        Resilience.from_declaration("stub", declaration(retry_policy=raw_value))


@pytest.mark.parametrize(
    ("raw_value", "expected_message"),
    [
        ("invalid", "mapping"),
        (
            {"max_attempts": True, "backoff": {"strategy": "fixed", "seconds": 0}},
            "max_attempts",
        ),
        (
            {"max_attempts": 0, "backoff": {"strategy": "fixed", "seconds": 0}},
            "max_attempts",
        ),
        ({"backoff": {"strategy": "fixed", "seconds": 0}}, "max_attempts"),
        ({"max_attempts": 1}, "backoff"),
        ({"max_attempts": 1, "backoff": []}, "mapping"),
        ({"max_attempts": 1, "backoff": {"strategy": "unknown"}}, "unknown"),
        ({"max_attempts": 1, "backoff": {"strategy": "fixed"}}, "seconds"),
        (
            {"max_attempts": 1, "backoff": {"strategy": "fixed", "seconds": -1}},
            "seconds",
        ),
        (
            {"max_attempts": 1, "backoff": {"strategy": "fixed", "seconds": True}},
            "seconds",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {
                    "strategy": "exponential",
                    "initial_seconds": True,
                    "max_seconds": 1,
                },
            },
            "initial_seconds",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {
                    "strategy": "exponential",
                    "initial_seconds": 0.5,
                    "max_seconds": True,
                },
            },
            "max_seconds",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {
                    "strategy": "exponential",
                    "initial_seconds": 0,
                    "max_seconds": 1,
                },
            },
            "initial_seconds",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {
                    "strategy": "exponential",
                    "initial_seconds": 2,
                    "max_seconds": 1,
                },
            },
            "max_seconds",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {"strategy": "fixed", "seconds": 0, "typo": True},
            },
            "typo",
        ),
        (
            {
                "max_attempts": 1,
                "backoff": {"strategy": "fixed", "seconds": 0},
                "typo": True,
            },
            "typo",
        ),
    ],
)
def test_rejects_invalid_retry_policy(raw_value: object, expected_message: str) -> None:
    with pytest.raises(ValueError, match=expected_message):
        Resilience.from_declaration("stub", declaration(retry_policy=raw_value))


@pytest.mark.parametrize("raw_value", [False, {}, 0])
def test_rejects_falsy_non_null_circuit_breaker(raw_value: object) -> None:
    with pytest.raises(ValueError, match="circuit_breaker is invalid"):
        Resilience.from_declaration("stub", declaration(circuit_breaker=raw_value))


@pytest.mark.parametrize(
    ("raw_value", "expected_message"),
    [
        ("invalid", "mapping"),
        ({"failure_threshold": True, "reset_timeout_seconds": 1}, "failure_threshold"),
        ({"failure_threshold": 0, "reset_timeout_seconds": 1}, "failure_threshold"),
        ({"reset_timeout_seconds": 1}, "failure_threshold"),
        ({"failure_threshold": 1}, "reset_timeout_seconds"),
        ({"failure_threshold": 1, "reset_timeout_seconds": False}, "reset_timeout_seconds"),
        ({"failure_threshold": 1, "reset_timeout_seconds": True}, "reset_timeout_seconds"),
        ({"failure_threshold": 1, "reset_timeout_seconds": 0}, "reset_timeout_seconds"),
        (
            {"failure_threshold": 1, "reset_timeout_seconds": 1, "typo": True},
            "typo",
        ),
    ],
)
def test_rejects_invalid_circuit_breaker(raw_value: object, expected_message: str) -> None:
    with pytest.raises(ValueError, match=expected_message):
        Resilience.from_declaration("stub", declaration(circuit_breaker=raw_value))


def test_without_policies_calls_once() -> None:
    function = MagicMock(return_value="income")

    result = Resilience.from_declaration("stub", declaration()).call(function, "request")

    assert result == "income"
    function.assert_called_once_with("request")


@pytest.mark.parametrize("error_type", [SourceTimeout, SourceUnavailable])
def test_retries_retryable_errors_until_success(
    error_type: type[IncomeSourceError],
) -> None:
    function = MagicMock(side_effect=[error_type("first"), error_type("second"), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 3,
                "backoff": {"strategy": "fixed", "seconds": 0},
            }
        ),
    )

    assert resilience.call(function) == "income"
    assert function.call_count == 3


def test_retry_exhaustion_reraises_the_last_error() -> None:
    last_error = SourceTimeout("last")
    function = MagicMock(side_effect=[SourceTimeout("first"), last_error])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 2,
                "backoff": {"strategy": "fixed", "seconds": 0},
            }
        ),
    )

    with pytest.raises(SourceTimeout) as raised:
        resilience.call(function)

    assert raised.value is last_error
    assert function.call_count == 2


def test_non_retryable_errors_are_neither_retried_nor_counted_by_breaker() -> None:
    function = MagicMock(side_effect=[SourceResponseInvalid("bad"), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 3,
                "backoff": {"strategy": "fixed", "seconds": 0},
            },
            circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30},
        ),
    )

    with pytest.raises(SourceResponseInvalid):
        resilience.call(function)

    assert resilience.call(function) == "income"
    assert function.call_count == 2


def test_tripping_call_reports_open_breaker_with_the_adapter_error_as_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.resilience.logger", mock_logger)
    tripping_error = SourceTimeout("second")
    function = MagicMock(side_effect=[SourceTimeout("first"), tripping_error])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(circuit_breaker={"failure_threshold": 2, "reset_timeout_seconds": 30}),
    )

    with pytest.raises(SourceTimeout):
        resilience.call(function)
    with pytest.raises(SourceUnavailable, match="circuit breaker is open") as raised:
        resilience.call(function)

    assert raised.value.__cause__ is tripping_error
    assert function.call_count == 2
    mock_logger.warning.assert_called_once()


def test_open_breaker_stops_retry_without_calling_integration() -> None:
    function = MagicMock(side_effect=SourceUnavailable("failure"))
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 3,
                "backoff": {"strategy": "fixed", "seconds": 0},
            },
            circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30},
        ),
    )

    with pytest.raises(SourceUnavailable):
        resilience.call(function)
    with pytest.raises(SourceUnavailable, match="circuit breaker is open"):
        resilience.call(function)

    assert function.call_count == 1


def test_success_in_half_open_closes_breaker() -> None:
    function = MagicMock(side_effect=[SourceUnavailable("failure"), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30}),
    )
    circuit_breaker = resilience._circuit_breaker
    assert circuit_breaker is not None

    with pytest.raises(SourceUnavailable):
        resilience.call(function)
    circuit_breaker.half_open()

    assert resilience.call(function) == "income"
    assert circuit_breaker.current_state == "closed"


def test_configures_breaker_reset_timeout() -> None:
    resilience = Resilience.from_declaration(
        "stub",
        declaration(circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30}),
    )

    assert resilience._circuit_breaker is not None
    assert resilience._circuit_breaker.reset_timeout == 30


def test_failure_in_half_open_reopens_breaker() -> None:
    function = MagicMock(
        side_effect=[SourceUnavailable("failure"), SourceUnavailable("half-open failure")]
    )
    resilience = Resilience.from_declaration(
        "stub",
        declaration(circuit_breaker={"failure_threshold": 1, "reset_timeout_seconds": 30}),
    )
    circuit_breaker = resilience._circuit_breaker
    assert circuit_breaker is not None

    with pytest.raises(SourceUnavailable):
        resilience.call(function)
    circuit_breaker.half_open()
    with pytest.raises(SourceUnavailable):
        resilience.call(function)

    assert circuit_breaker.current_state == "open"


def test_fixed_backoff_sleeps_between_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    function = MagicMock(side_effect=[SourceTimeout(), SourceTimeout(), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 3,
                "backoff": {"strategy": "fixed", "seconds": 1.5},
            }
        ),
    )

    assert resilience.call(function) == "income"
    assert sleeps == [1.5, 1.5]


def test_exponential_backoff_grows_within_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    function = MagicMock(side_effect=[SourceTimeout(), SourceTimeout(), SourceTimeout(), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 4,
                "backoff": {
                    "strategy": "exponential",
                    "initial_seconds": 1,
                    "max_seconds": 3,
                },
            }
        ),
    )

    assert resilience.call(function) == "income"
    first_sleep, second_sleep, third_sleep = sleeps
    assert 1 <= first_sleep <= 2
    assert 2 <= second_sleep <= 3
    assert third_sleep == 3


def test_each_failed_retry_is_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_logger = MagicMock()
    monkeypatch.setattr("ivaas_core.resilience.logger", mock_logger)
    function = MagicMock(side_effect=[SourceTimeout("first"), "income"])
    resilience = Resilience.from_declaration(
        "stub",
        declaration(
            retry_policy={
                "max_attempts": 2,
                "backoff": {"strategy": "fixed", "seconds": 0},
            }
        ),
    )

    assert resilience.call(function) == "income"
    mock_logger.warning.assert_called_once()
