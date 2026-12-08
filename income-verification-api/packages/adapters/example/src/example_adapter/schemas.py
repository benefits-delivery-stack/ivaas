"""Request schema for the example income verification adapter."""

from ivaas_core import SSN_PATTERN, LookbackPeriod
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class VerificationRequest(BaseModel):
    """Example lookup inputs."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
    )

    ssn: str = Field(
        pattern=SSN_PATTERN,
        repr=False,
        description="Nine-digit SSN without separators. Use synthetic values for the example.",
        examples=["000000000"],
    )
    lookback_period: LookbackPeriod = Field(
        description="Inclusive date window. The end date must not precede the start date.",
    )
