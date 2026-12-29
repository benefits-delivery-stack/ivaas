"""Shared verification behavior for income source adapters."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

from ivaas_core.exceptions import IncomeSourceError, SubjectNotFound, UnsupportedLookbackPeriod
from ivaas_core.log_fields import LogField
from ivaas_core.models import SourceIncome, SourceStatus, VerificationContext

if TYPE_CHECKING:
    from ivaas_core.api import VerificationResponse
    from ivaas_core.resilience import Resilience

logger = logging.getLogger(__name__)


class IncomeSourceAdapter[RequestT, ContextT: VerificationContext](ABC):
    """Base for income sources with adapter-specific requests and verification context."""

    source_id: ClassVar[str]
    """Provenance identifier for this source."""

    @abstractmethod
    def verify(self, request: RequestT, context: ContextT) -> SourceIncome:
        """Look up income for one request.

        Translate known datasource errors to the shared income-source exceptions.
        """

    def verify_with_resilience(
        self,
        request: RequestT,
        context: ContextT,
        resilience: Resilience | None = None,
    ) -> VerificationResponse:
        """Run the lookup with optional policies and return the shared API response.

        A completed lookup with no data returns NO_DATA. Failures propagate to the endpoint.
        """
        from ivaas_core.api import VerificationResponse

        name = type(self).__module__.partition(".")[0]
        source_id = self.source_id
        logger.info(
            "Adapter '%s' invoked to handle request",
            name,
            extra={
                LogField.EVENT_NAME.value: "income_verification.source.invoked",
                LogField.SOURCE_ID.value: source_id,
            },
        )
        try:
            income = (
                resilience.call(self.verify, request, context)
                if resilience is not None
                else self.verify(request, context)
            )
        except IncomeSourceError as error:
            if isinstance(error, UnsupportedLookbackPeriod):
                # The endpoint logs this as a request rejection.
                raise
            logger.log(
                logging.INFO if isinstance(error, SubjectNotFound) else logging.ERROR,
                "income source adapter %r completed without returning income data",
                name,
                extra={
                    LogField.EVENT_NAME.value: "income_verification.source.completed",
                    LogField.EXCEPTION_TYPE.value: type(error).__name__,
                    LogField.SOURCE_ID.value: source_id,
                    LogField.SOURCE_STATUS.value: error.status.value,
                },
            )
            if not isinstance(error, SubjectNotFound):
                raise
            return VerificationResponse(
                verification_id=context.verification_id,
                source_id=source_id,
                status=SourceStatus.NO_DATA,
                retrieved_at=None,
                raw_income=None,
            )

        logger.info(
            "adapter '%s' invocation completed successfully",
            name,
            extra={
                LogField.EVENT_NAME.value: "income_verification.source.completed",
                LogField.SOURCE_ID.value: source_id,
                LogField.SOURCE_STATUS.value: SourceStatus.OK.value,
            },
        )
        return VerificationResponse(
            verification_id=context.verification_id,
            source_id=source_id,
            status=SourceStatus.OK,
            retrieved_at=income.retrieved_at,
            raw_income=income.raw_income,
        )
