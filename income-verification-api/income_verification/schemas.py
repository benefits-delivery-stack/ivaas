"""Schemas for application-owned IVaaS routes."""

from ninja import Schema
from pydantic import ConfigDict
from pydantic.alias_generators import to_camel


class TestConnectionResponse(Schema):
    """Non-PII confirmation of the resolved caller and current environment."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=False,
    )

    authenticated_as: str
    environment: str
