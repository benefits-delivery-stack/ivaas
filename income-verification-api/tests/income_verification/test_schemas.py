import pytest
from ivaas_core import SourceStatus
from ivaas_core.api import VerificationResponse
from pydantic import ValidationError


def test_verification_response_requires_nullable_fields() -> None:
    with pytest.raises(ValidationError) as error:
        VerificationResponse.model_validate(
            {
                "verificationId": "8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31",
                "sourceId": "test-source",
                "status": SourceStatus.NO_DATA,
            }
        )

    assert {detail["loc"] for detail in error.value.errors()} == {
        ("retrievedAt",),
        ("rawIncome",),
    }
