"""Perform one Equifax eligibility lookup through the shared adapter contract."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, override

from ivaas_core import IncomeSourceAdapter, SourceIncome, VerificationContext

from equifax_instant_client_insights_adapter.client import EquifaxClient
from equifax_instant_client_insights_adapter.results import select_income

if TYPE_CHECKING:
    from equifax_instant_client_insights_adapter.schemas import EligibilityRequest


class EquifaxAdapter(IncomeSourceAdapter["EligibilityRequest", VerificationContext]):
    """Build the vendor request and return one selected SSV result."""

    source_id = "equifax-instant-client-insights"

    def __init__(self, client: EquifaxClient, *, organization_id: str, programs: list[str]) -> None:
        self._client = client
        self._organization_id = organization_id
        self._programs = programs

    @override
    def verify(self, request: EligibilityRequest, context: VerificationContext) -> SourceIncome:
        """Verify the subject's income and employment for the requested reporting window."""
        status, body = self._client.lookup(
            {
                "identity": {
                    **request.identity.model_dump(by_alias=True, exclude_none=True),
                    "clientTrackingId": str(context.verification_id),
                },
                "organizationId": self._organization_id,
                "programs": self._programs,
                "productCodes": request.product_codes,
            },
        )
        return SourceIncome(retrieved_at=datetime.now(UTC), raw_income=select_income(status, body))
