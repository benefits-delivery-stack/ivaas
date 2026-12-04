"""Shared test fixtures for all test suites in this project."""

from uuid import uuid4

import pytest
from ivaas_core import VerificationContext


@pytest.fixture
def verification_context() -> VerificationContext:
    """The identifiers that travel with any request in the suite."""
    return VerificationContext(
        verification_id=uuid4(),
        correlation_id="8c3d1e90-5a27-4b6f-9e14-2f7b0c9a5d31:APP-2026-004471",
        program_id="TEST_PROGRAM",
    )
