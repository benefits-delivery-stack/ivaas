"""Check durable invitation ownership and report routing."""

from uuid import uuid4

import pytest
from dpw_vmi_adapter.models import DpwVmiReportRouting
from dpw_vmi_adapter.services import (
    DeliveryAcceptance,
    accept_document_delivery,
    program_for_confirmation_code,
    record_invitation,
    record_report_program,
)


@pytest.mark.django_db
def test_report_code_is_bound_to_invitation_program() -> None:
    verification_id = uuid4()
    record_invitation(verification_id=verification_id, program_id="first-program")

    assert not record_report_program(
        confirmation_code="report-1",
        verification_id=verification_id,
        program_id="second-program",
    )
    assert program_for_confirmation_code("report-1") is None
    assert record_report_program(
        confirmation_code="report-1",
        verification_id=verification_id,
        program_id="first-program",
    )
    assert program_for_confirmation_code("report-1") == "first-program"
    assert DpwVmiReportRouting.objects.count() == 1


@pytest.mark.django_db
def test_managed_delivery_cannot_switch_program() -> None:
    _, first = accept_document_delivery(
        program_id="first-program",
        confirmation_code="report-1",
        source_object_key="VMI_report.tar.gz",
        raw_body=b"{}",
        vmi_timestamp="1700000000",
    )
    _, second = accept_document_delivery(
        program_id="second-program",
        confirmation_code="report-1",
        source_object_key="VMI_report.tar.gz",
        raw_body=b"{}",
        vmi_timestamp="1700000000",
    )
    assert first is DeliveryAcceptance.CREATED
    assert second is DeliveryAcceptance.CONFLICT


@pytest.mark.django_db
def test_confirmation_code_cannot_change_program() -> None:
    first_id = uuid4()
    second_id = uuid4()
    record_invitation(verification_id=first_id, program_id="first-program")
    record_invitation(verification_id=second_id, program_id="second-program")
    assert record_report_program(
        confirmation_code="report-1",
        verification_id=first_id,
        program_id="first-program",
    )

    assert not record_report_program(
        confirmation_code="report-1",
        verification_id=second_id,
        program_id="second-program",
    )
    assert program_for_confirmation_code("report-1") == "first-program"
