"""Runs income verification calls through each adapter's retry and circuit breaker policies."""

import logging

from ivaas_core import (
    IncomeSourceError,
    SourceStatus,
    VerificationContext,
    VerificationRequest,
)

from adapter_engine.registry import AdapterRegistry, registry
from income_verification.request_context import LogField
from income_verification.schemas import SourceResult

logger = logging.getLogger(__name__)


class AdapterEngine:
    """Run adapter calls through their configured execution policies."""

    def __init__(self, registry: AdapterRegistry) -> None:
        self._registry = registry

    def verify(
        self, request: VerificationRequest, context: VerificationContext
    ) -> list[SourceResult]:
        """Verify income through adapters, retrying as configured."""
        # TODO: Call adapters via clientId configuration. For now, get the first configured adapter.
        if not self._registry.adapters:
            raise LookupError("no income source adapters are enabled")
        name, initialized_adapter = next(iter(self._registry.adapters.items()))
        source_id = initialized_adapter.adapter.source_id
        logger.info(
            "Adapter '%s' invoked to handle request",
            name,
            extra={
                LogField.EVENT_NAME.value: "adapter_engine.adapter.invoked",
                LogField.SOURCE_ID.value: source_id,
            },
        )
        try:
            income = initialized_adapter.resilience.call(
                initialized_adapter.adapter.verify, request, context
            )
        except IncomeSourceError as error:
            # No data is an ordinary answer; every other status failed the request.
            logger.log(
                logging.INFO if error.status is SourceStatus.NO_DATA else logging.ERROR,
                "income source adapter %r completed without returning income data",
                name,
                extra={
                    LogField.EVENT_NAME.value: "adapter_engine.adapter.completed",
                    LogField.EXCEPTION_TYPE.value: type(error).__name__,
                    LogField.SOURCE_ID.value: source_id,
                },
            )
            return [
                SourceResult(
                    source_id=source_id,
                    status=error.status,
                    retrieved_at=None,
                    raw_income=None,
                )
            ]
        logger.info(
            "adapter '%s' invocation completed successfully",
            name,
            extra={
                LogField.EVENT_NAME.value: "adapter_engine.adapter.completed",
                LogField.SOURCE_ID.value: source_id,
            },
        )
        return [
            SourceResult(
                source_id=source_id,
                status=SourceStatus.OK,
                retrieved_at=income.retrieved_at,
                raw_income=income.raw_income,
            )
        ]


engine = AdapterEngine(registry)
