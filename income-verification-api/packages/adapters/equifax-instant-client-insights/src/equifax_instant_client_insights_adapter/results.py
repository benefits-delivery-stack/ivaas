"""Select the SSV income and employment fields that IVaaS returns."""

from typing import Annotated, NotRequired, TypedDict

from ivaas_core import SourceResponseInvalid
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


def project_income(body: dict[str, object]) -> EquifaxRawIncome:
    """Validate employer records and keep only the fields in the SSV response contract."""
    try:
        income = _RAW_INCOME.validate_python(body, strict=True)
    except ValidationError:
        raise SourceResponseInvalid(
            "Equifax eligibility returned invalid income or employment fields."
        ) from None
    for record in income["socialServiceTransactionResponse"]["socialServiceResponses"]:
        if not any(_has_reported_value(value) for key, value in record.items() if key != "fcra"):
            raise SourceResponseInvalid("Equifax returned an employer record without usable data.")
    return income


def _has_reported_value(value: object) -> bool:
    if isinstance(value, dict):
        return any(_has_reported_value(child) for child in value.values())
    if isinstance(value, list):
        return any(_has_reported_value(child) for child in value)
    return isinstance(value, str) and bool(value.strip())
