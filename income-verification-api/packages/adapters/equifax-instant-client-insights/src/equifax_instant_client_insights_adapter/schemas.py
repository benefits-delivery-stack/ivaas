"""Define the program-facing Equifax eligibility request."""

from datetime import date
from typing import Annotated, Literal, Self

from ivaas_core import SSN_PATTERN
from ninja import Field, Schema
from pydantic import AfterValidator, ConfigDict, model_validator
from pydantic.alias_generators import to_camel


class _RequestSchema(Schema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
        extra="forbid",
    )


def _validate_letters(value: str) -> str:
    if not any(char.isalpha() for char in value) or not all(
        char.isalpha() or char in " .'-" for char in value
    ):
        raise ValueError("Use letters, spaces, periods, apostrophes or hyphens.")
    return value


type NamePart = Annotated[str, AfterValidator(_validate_letters)]
type NameSuffix = Literal["JR", "SR", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX"]


class SubjectName(_RequestSchema):
    """Name supplied as matching criteria."""

    first_name: NamePart = Field(min_length=1, max_length=25)
    last_name: NamePart = Field(min_length=1, max_length=45)
    middle_name: NamePart | None = Field(default=None, min_length=1, max_length=25)
    suffix: NameSuffix | None = None


# USPS Publication 28, Appendix B includes three military address codes.
_USPS_STATE_PATTERN = (
    r"^(?:AA|AE|AK|AL|AP|AR|AS|AZ|CA|CO|CT|DC|DE|FL|FM|GA|GU|HI|IA|ID|IL|IN|KS|KY|LA|MA|MD|ME"
    r"|MH|MI|MN|MO|MP|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|PR|PW|RI|SC|SD|TN|TX|UT|VA"
    r"|VI|VT|WA|WI|WV|WY)$"
)


def _validate_street(value: str) -> str:
    if not any(char.isalnum() for char in value) or not all(
        char.isalnum() or char in " .',#-/" for char in value
    ):
        raise ValueError("Use a street or delivery address.")
    return value


class SubjectAddress(_RequestSchema):
    """US address supplied as matching criteria."""

    street_address: Annotated[str, AfterValidator(_validate_street)] = Field(
        min_length=1, max_length=60
    )
    city: NamePart = Field(min_length=1, max_length=25)
    state: str = Field(pattern=_USPS_STATE_PATTERN, description="Two-letter USPS address code.")
    zip: str = Field(
        pattern=r"^(?:[0-9]{5}|[0-9]{9})$", description="Five or nine ZIP code digits."
    )
    type: Literal["Current", "Former"] | None = None
    county: str | None = None


class BirthDate(_RequestSchema):
    """Calendar date in Equifax's separate day, month and year fields."""

    date: str = Field(pattern=r"^[0-9]{2}$", description="Day of the month as DD.")
    month: str = Field(pattern=r"^[0-9]{2}$", description="Month as MM.")
    year: str = Field(pattern=r"^[0-9]{4}$", description="Year as YYYY, later than 1900.")

    @model_validator(mode="after")
    def validate_calendar_date(self) -> Self:
        """Require a valid date in Equifax's supported year range."""
        year = int(self.year)
        if year <= 1900:
            raise ValueError("Date of birth must be after 1900.")
        try:
            date(year, int(self.month), int(self.date))
        except ValueError:
            raise ValueError("Date of birth must be a valid calendar date.") from None
        return self


def _validate_address_types(addresses: list[SubjectAddress]) -> list[SubjectAddress]:
    types = [address.type for address in addresses if address.type is not None]
    if len(types) != len(set(types)):
        raise ValueError("Use at most one address of each type.")
    return addresses


type Addresses = Annotated[
    list[SubjectAddress], Field(min_length=1, max_length=2), AfterValidator(_validate_address_types)
]
_BIRTH_DATE_GUIDANCE = "Include date of birth when available for a name and address lookup."


class SsnIdentity(_RequestSchema):
    """Full SSN with any additional supported matching criteria."""

    social_security_number: str = Field(
        pattern=SSN_PATTERN,
        repr=False,
        description="The subject's full nine-digit Social Security number.",
    )
    name: SubjectName | None = Field(default=None, repr=False)
    addresses: Addresses | None = Field(default=None, repr=False)
    date_of_birth: BirthDate | None = Field(default=None, repr=False)


class NameAndAddressIdentity(_RequestSchema):
    """Name and address lookup, with date of birth included when available."""

    name: SubjectName = Field(repr=False)
    addresses: Addresses = Field(repr=False)
    date_of_birth: BirthDate | None = Field(
        default=None, repr=False, description=_BIRTH_DATE_GUIDANCE
    )


type SsvProductCode = Literal["SSV03", "SSV06", "SSV12", "SSV36", "SSVSA"]


class EligibilityRequest(_RequestSchema):
    """Subject matching criteria and the selected income reporting window."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"identity": {"socialSecurityNumber": "000001234"}, "productCodes": ["SSV06"]},
                {
                    "identity": {
                        "name": {"firstName": "Example", "lastName": "Applicant"},
                        "addresses": [
                            {
                                "type": "Current",
                                "streetAddress": "1 Example Street",
                                "city": "Denver",
                                "state": "CO",
                                "zip": "80202",
                            }
                        ],
                        "dateOfBirth": {"date": "15", "month": "06", "year": "1980"},
                    },
                    "productCodes": ["SSV12"],
                },
            ],
        },
    )

    identity: SsnIdentity | NameAndAddressIdentity = Field(
        repr=False,
        description="Provide full SSN or the subject's name and address.",
    )
    product_codes: list[SsvProductCode] = Field(
        min_length=1,
        max_length=1,
        description=(
            "Choose one Social Service Verification code. SSV03, SSV06, SSV12 and SSV36 "
            "select employer records with pay dates in the preceding 3, 6, 12 or 36 full "
            "calendar months, respectively. SSVSA selects all available employer records."
        ),
    )
