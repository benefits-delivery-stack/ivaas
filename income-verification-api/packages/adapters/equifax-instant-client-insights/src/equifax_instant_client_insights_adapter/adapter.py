"""Perform one Equifax eligibility lookup through the shared adapter contract."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, override

from ivaas_core import (
    IncomeSourceAdapter,
    SourceIncome,
    SourceResponseInvalid,
    SourceTimeout,
    SourceUnavailable,
    VerificationContext,
)

from equifax_instant_client_insights_adapter.client import EquifaxClient
from equifax_instant_client_insights_adapter.outcomes import eligibility_result

if TYPE_CHECKING:
    from equifax_instant_client_insights_adapter.schemas import EligibilityRequest

logger = logging.getLogger(__name__)


class EquifaxAdapter(IncomeSourceAdapter["EligibilityRequest", VerificationContext]):
    """Build the vendor request and return one selected SSV result."""

    source_id = "equifax-instant-client-insights-v3"

    def __init__(
        self, client: EquifaxClient, *, organization_id: str, programs: list[str], environment: str
    ) -> None:
        self._client = client
        self._organization_id = organization_id
        self._programs = programs
        self._environment = environment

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
        retrieved_at = datetime.now(UTC)
        try:
            income = eligibility_result(status, body, environment=self._environment)
        except (SourceResponseInvalid, SourceTimeout, SourceUnavailable) as error:
            error.source_stage = "eligibility"
            error.source_http_status = status
            logger.warning(
                "%s",
                error,
                extra={
                    "event.name": "equifax.eligibility.request_failed",
                    "ivaas.source.http.status_code": status,
                    "exception.type": type(error).__name__,
                },
            )
            raise
        return SourceIncome(retrieved_at=retrieved_at, raw_income=income)
