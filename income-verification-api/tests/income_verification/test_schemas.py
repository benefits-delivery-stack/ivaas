import pytest
from ivaas_core import SourceStatus
from ivaas_core.api import SourceResult
from pydantic import ValidationError


def test_source_result_requires_nullable_fields() -> None:
    with pytest.raises(ValidationError) as error:
        SourceResult.model_validate({"sourceId": "test-source", "status": SourceStatus.NO_DATA})

    assert {detail["loc"] for detail in error.value.errors()} == {
        ("retrievedAt",),
        ("rawIncome",),
    }
