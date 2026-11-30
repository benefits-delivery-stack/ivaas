"""Runs income verification calls through each adapter's retry and circuit breaker policies."""

from ivaas_core import VerificationContext, VerificationRequest
from ivaas_core.api import SourceResult, invoke_income_source

from adapter_engine.registry import AdapterRegistry, registry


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
        return [
            invoke_income_source(
                name,
                initialized_adapter.adapter.source_id,
                initialized_adapter.adapter.verify,
                initialized_adapter.resilience,
                request,
                context,
            )
        ]


engine = AdapterEngine(registry)
