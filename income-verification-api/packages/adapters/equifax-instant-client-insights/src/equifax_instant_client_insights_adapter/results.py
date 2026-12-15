"""Select the SSV income and employment fields that IVaaS returns."""

from http import HTTPStatus
from typing import Annotated, NotRequired, TypedDict

from ivaas_core import SourceResponseInvalid, SourceTimeout, SourceUnavailable, SubjectNotFound
from pydantic import Field, TypeAdapter, ValidationError


class Employment(TypedDict, total=False):
    """Employment details without the employee's personal identifiers."""

    positionTitle: str | None
    statusCode: str | None
    employeeStatusDataMessage: str | None
    dateOfTheMostRecentHire: str | None
    dateOfOriginalHire: str | None
    terminationDate: str | None
    totalLengthOfService: str | None
    dateInformationEffective: str | None


class Employer(TypedDict, total=False):
    """Identification and address of a reporting employer."""

    employerCode: str | None
    name1: str | None
    addr1: str | None
    addr2: str | None
    addr3: str | None
    city: str | None
    stateOrProvince: str | None
    postalCode: str | None
    isoCountryCode: str | None


class BaseCompensation(TypedDict, total=False):
    """Base pay rate and frequency."""

    rateOfPay: str | None
    payFrequencyMessage: str | None
    payFrequencyCode: str | None
    averageHoursWorked: str | None
    payPeriodFrequencyMessage: str | None
    payPeriodFrequencyCode: str | None


class AnnualCompensation(TypedDict, total=False):
    """Calendar-year earnings reported by Equifax."""

    yearCalendar: str | None
    yearToDateBase: str | None
    yearToDateOvertime: str | None
    yearToDateCommission: str | None
    yearToDateBonus: str | None
    yearToDateOther: str | None
    yearToDateTotal: str | None


class PayPeriodIncome(TypedDict, total=False):
    """Gross and net earnings for the current pay period."""

    grossEarnings: str | None
    netEarnings: str | None


class CurrentPayPeriod(TypedDict, total=False):
    """Current pay period dates, hours and earnings."""

    payPeriodIncome: PayPeriodIncome | None
    endingDate: str | None
    datePaid: str | None
    hoursWorked: str | None


class HistoricalPayPeriod(TypedDict, total=False):
    """Historical pay period dates, hours and earnings."""

    beginningDate: str | None
    datePaid: str | None
    endingDate: str | None
    grossEarnings: str | None
    hoursWorked: str | None
    netEarnings: str | None
    yearToDateGrossEarnings: str | None


class DisputeScope(TypedDict, total=False):
    """Identifies the affected year or pay period when a dispute has a scope."""

    keyName: str | None
    keyValue: str | None


class DisputeField(TypedDict, total=False):
    """Name and scope of an Equifax field under dispute."""

    fieldName: str | None
    fieldKeys: list[DisputeScope] | None


class DisputeNotice(TypedDict, total=False):
    """Equifax's notice and field names for a pending dispute."""

    fcraDisclaimer: str | None
    disputeFields: list[DisputeField] | None


class ConsumerReportNotices(TypedDict, total=False):
    """Dispute notices associated with a selected employer record."""

    disputes: list[DisputeNotice] | None


class EmployerRecord(TypedDict, total=False):
    """Selected Equifax income and employment fields for one employer."""

    employee: Employment | None
    employer: Employer | None
    fcra: ConsumerReportNotices | None
    baseCompensation: BaseCompensation | None
    annualCompensations: list[AnnualCompensation] | None
    currentPayPeriodDetail: CurrentPayPeriod | None
    historicalPayPeriodSummary: list[HistoricalPayPeriod] | None


class SocialServiceResult(TypedDict):
    """SSV records and report notices."""

    socialServiceResponses: Annotated[list[EmployerRecord], Field(min_length=1)]
    productDisclaimer: NotRequired[str | None]
    transactionPurposeCode: NotRequired[str | None]


class EquifaxRawIncome(TypedDict):
    """Selected SSV income and employment fields using Equifax's names and values."""

    socialServiceTransactionResponse: SocialServiceResult
    transactionId: NotRequired[
        Annotated[str | None, Field(description="Equifax's reference for the lookup.")]
    ]


_RAW_INCOME = TypeAdapter(EquifaxRawIncome)
_INVALID_RESULT = "Equifax returned an invalid eligibility result."


def select_income(status: int, body: dict[str, object] | None) -> EquifaxRawIncome:
    """Translate Equifax outcomes and discard fields outside the SSV response contract."""
    body = body or {}
    result = body.get("socialServiceTransactionResponse")
    section = result if isinstance(result, dict) else {}
    records = section.get("socialServiceResponses")
    error = section.get("error")
    report_code = error.get("statusCode") if isinstance(error, dict) else None
    response_code = body.get("efxErrorCode")

    # A contradictory result is invalid even when Equifax uses a retryable HTTP status.
    if records and any(code in (3001, "3001") for code in (report_code, response_code)):
        raise SourceResponseInvalid(_INVALID_RESULT)
    if status in (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT):
        raise SourceTimeout("Equifax eligibility request timed out.")
    if status in (
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.INTERNAL_SERVER_ERROR,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.SERVICE_UNAVAILABLE,
    ):
        raise SourceUnavailable("Equifax eligibility service is temporarily unavailable.")
    if status not in (HTTPStatus.OK, HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND):
        raise SourceResponseInvalid(_INVALID_RESULT)
    if result is not None and not isinstance(result, dict):
        raise SourceResponseInvalid(_INVALID_RESULT)
    if records is not None and not isinstance(records, list):
        raise SourceResponseInvalid(_INVALID_RESULT)
    if error is not None and report_code is None:
        raise SourceResponseInvalid(_INVALID_RESULT)

    if (
        report_code is not None
        and response_code is not None
        and str(report_code) != str(response_code)
    ):
        raise SourceResponseInvalid(_INVALID_RESULT)
    code = report_code if report_code is not None else response_code
    if code in (3001, "3001"):
        raise SubjectNotFound("Equifax found no matching income and employment records.")
    if code in (1001, "1001"):
        raise SourceUnavailable("Equifax reported a temporary source failure.")
    if code is not None or status != HTTPStatus.OK or not records:
        raise SourceResponseInvalid(_INVALID_RESULT)
    if section.get("statusSeverity") == "ERROR":
        raise SourceResponseInvalid(_INVALID_RESULT)

    try:
        income = _RAW_INCOME.validate_python(body, strict=True)
    except ValidationError:
        raise SourceResponseInvalid(_INVALID_RESULT) from None
    for record in income["socialServiceTransactionResponse"]["socialServiceResponses"]:
        if not any(_has_reported_value(value) for key, value in record.items() if key != "fcra"):
            raise SourceResponseInvalid(_INVALID_RESULT)
    return income


def _has_reported_value(value: object) -> bool:
    if isinstance(value, dict):
        return any(_has_reported_value(child) for child in value.values())
    if isinstance(value, list):
        return any(_has_reported_value(child) for child in value)
    return isinstance(value, str) and bool(value.strip())
