"""Durably accept DPW VMI document deliveries."""

from enum import StrEnum
from uuid import UUID

from dpw_vmi_adapter.models import (
    DpwVmiDocumentDelivery,
    DpwVmiInvitation,
    DpwVmiReportRouting,
)


class DeliveryAcceptance(StrEnum):
    """Result of accepting one managed document delivery."""

    CREATED = "created"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


def record_invitation(*, verification_id: UUID, program_id: str) -> None:
    """Remember which authenticated program created an invitation."""
    DpwVmiInvitation.objects.create(verification_id=verification_id, program_id=program_id)


def record_report_program(
    *, confirmation_code: str, verification_id: UUID, program_id: str
) -> bool:
    """Bind a report code only when its invitation belongs to the reported program."""
    if not DpwVmiInvitation.objects.filter(
        verification_id=verification_id, program_id=program_id
    ).exists():
        return False
    routing, _ = DpwVmiReportRouting.objects.get_or_create(
        confirmation_code=confirmation_code, defaults={"program_id": program_id}
    )
    return routing.program_id == program_id


def program_for_confirmation_code(confirmation_code: str) -> str | None:
    """Resolve a completion event after its matching report has arrived."""
    return (
        DpwVmiReportRouting.objects.filter(confirmation_code=confirmation_code)
        .values_list("program_id", flat=True)
        .first()
    )


def accept_document_delivery(
    *,
    program_id: str,
    confirmation_code: str,
    source_object_key: str,
    raw_body: bytes,
    vmi_timestamp: str,
) -> tuple[DpwVmiDocumentDelivery, DeliveryAcceptance]:
    """Store one delivery, preserving the first object for an idempotency identity."""
    delivery, created = DpwVmiDocumentDelivery.objects.get_or_create(
        confirmation_code=confirmation_code,
        transmission_method="s3",
        defaults={
            "program_id": program_id,
            "source_object_key": source_object_key,
            "raw_body": raw_body,
            "vmi_timestamp": vmi_timestamp,
        },
    )
    if created:
        return delivery, DeliveryAcceptance.CREATED
    if delivery.program_id != program_id or delivery.source_object_key != source_object_key:
        return delivery, DeliveryAcceptance.CONFLICT
    return delivery, DeliveryAcceptance.DUPLICATE
