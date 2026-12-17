"""Retry and circuit-breaker behavior for adapters using income-source exceptions."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import inf
from typing import ParamSpec, Self, TypeVar, cast

import pybreaker
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
    wait_fixed,
)

from ivaas_core.exceptions import IncomeSourceError, SourceTimeout, SourceUnavailable

__all__ = ["Resilience"]

logger = logging.getLogger(__name__)

_RETRYABLE = (SourceTimeout, SourceUnavailable)
_Parameters = ParamSpec("_Parameters")
_ReturnValue = TypeVar("_ReturnValue")


@dataclass(frozen=True)
class _FixedBackoff:
    seconds: float

    def __post_init__(self) -> None:
        if type(self.seconds) not in (int, float) or self.seconds < 0:
            raise ValueError("seconds must be a number greater than or equal to 0")


@dataclass(frozen=True)
class _ExponentialBackoff:
    initial_seconds: float
    max_seconds: float

    def __post_init__(self) -> None:
        if type(self.initial_seconds) not in (int, float) or not 0 < self.initial_seconds < inf:
            raise ValueError("initial_seconds must be a finite number greater than 0")
        if (
            type(self.max_seconds) not in (int, float)
            or not self.initial_seconds <= self.max_seconds < inf
        ):
            raise ValueError(
                "max_seconds must be a finite number greater than or equal to initial_seconds"
            )


@dataclass(frozen=True)
class _RetryPolicy:
    max_attempts: int
    backoff: _FixedBackoff | _ExponentialBackoff

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("max_attempts must be an integer greater than or equal to 1")

    def build(self, name: str) -> Retrying:
        def log_failed_attempt(retry_state: RetryCallState) -> None:
            failure = retry_state.outcome.exception() if retry_state.outcome is not None else None
            logger.warning(
                "income source adapter %r attempt %d of %d failed: %s: %s",
                name,
                retry_state.attempt_number,
                self.max_attempts,
                type(failure).__name__,
                failure,
            )

        wait = (
            wait_fixed(self.backoff.seconds)
            if isinstance(self.backoff, _FixedBackoff)
            else wait_exponential_jitter(
                initial=self.backoff.initial_seconds,
                max=self.backoff.max_seconds,
            )
        )
        return Retrying(
            stop=stop_after_attempt(self.max_attempts),
            wait=wait,
            retry=retry_if_exception_type(_RETRYABLE),
            reraise=True,
            after=log_failed_attempt,
        )


@dataclass(frozen=True)
class _CircuitBreakerPolicy:
    failure_threshold: int
    reset_timeout_seconds: float

    def __post_init__(self) -> None:
        if type(self.failure_threshold) is not int or self.failure_threshold < 1:
            raise ValueError("failure_threshold must be an integer greater than or equal to 1")
        if (
            type(self.reset_timeout_seconds) not in (int, float)
            or not 0 < self.reset_timeout_seconds < inf
        ):
            raise ValueError("reset_timeout_seconds must be a finite number greater than 0")

    def build(self) -> pybreaker.CircuitBreaker:
        return pybreaker.CircuitBreaker(
            fail_max=self.failure_threshold,
            reset_timeout=self.reset_timeout_seconds,
            exclude=[lambda error: not isinstance(error, _RETRYABLE)],
        )


_BACKOFF_TYPES: dict[str, Callable[..., _FixedBackoff | _ExponentialBackoff]] = {
    "fixed": _FixedBackoff,
    "exponential": _ExponentialBackoff,
}


def _parse_retry_policy(name: str, raw_value: object) -> _RetryPolicy | None:
    if raw_value is None:
        return None
    try:
        values = {**cast(Mapping[str, object], raw_value)}
        backoff_values = {**cast(Mapping[str, object], values.pop("backoff"))}
        backoff_type = _BACKOFF_TYPES[cast(str, backoff_values.pop("strategy"))]
        backoff = backoff_type(**backoff_values)
        return _RetryPolicy(backoff=backoff, **values)  # type: ignore[arg-type]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            f"income source adapter {name!r} retry_policy is invalid: {error}"
        ) from error


def _parse_circuit_breaker_policy(name: str, raw_value: object) -> _CircuitBreakerPolicy | None:
    if raw_value is None:
        return None
    try:
        values = {**cast(Mapping[str, object], raw_value)}
        return _CircuitBreakerPolicy(**values)  # type: ignore[arg-type]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(
            f"income source adapter {name!r} circuit_breaker is invalid: {error}"
        ) from error


@dataclass(frozen=True)
class Resilience:
    """Apply policies to calls that use the income-source exception vocabulary."""

    name: str
    _retrying: Retrying | None
    _circuit_breaker: pybreaker.CircuitBreaker | None

    @classmethod
    def from_declaration(cls, name: str, declaration: Mapping[str, object]) -> Self:
        """Build policies, raising ValueError when a required declaration is invalid."""
        for policy_name in ("retry_policy", "circuit_breaker"):
            if policy_name not in declaration:
                raise ValueError(
                    f"income source adapter {name!r} settings must declare {policy_name!r}"
                )
        retry_policy = _parse_retry_policy(name, declaration["retry_policy"])
        circuit_breaker = _parse_circuit_breaker_policy(name, declaration["circuit_breaker"])
        return cls(
            name=name,
            _retrying=retry_policy.build(name) if retry_policy else None,
            _circuit_breaker=circuit_breaker.build() if circuit_breaker else None,
        )

    def call(
        self,
        function: Callable[_Parameters, _ReturnValue],
        /,
        *args: _Parameters.args,
        **kwargs: _Parameters.kwargs,
    ) -> _ReturnValue:
        """Call with retry outside the breaker, raising SourceUnavailable while it is open."""

        def call_with_breaker() -> _ReturnValue:
            if self._circuit_breaker is None:
                return function(*args, **kwargs)
            # PyBreaker holds its lock for the whole call, so concurrent calls through one breaker
            # run one at a time.
            return self._circuit_breaker.call(function, *args, **kwargs)

        try:
            if self._retrying is not None:
                return self._retrying(call_with_breaker)
            return call_with_breaker()
        except pybreaker.CircuitBreakerError as error:
            # The tripping call has the integration error as context; an already-open call does not.
            cause = error.__context__
            if cause is not None:
                # TODO: use a static message with structured keys for dynamic context.
                logger.warning(
                    "income source adapter %r circuit breaker opened by %s: %s",
                    self.name,
                    type(cause).__name__,
                    cause,
                )
            failure = SourceUnavailable(
                f"income source adapter {self.name!r} circuit breaker is open"
            )
            if isinstance(cause, IncomeSourceError):
                failure.source_stage = cause.source_stage
                failure.source_http_status = cause.source_http_status
            raise failure from cause
