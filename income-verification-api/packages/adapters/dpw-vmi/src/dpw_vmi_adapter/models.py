"""Persist DPW VMI document deliveries for asynchronous processing."""

from typing import ClassVar

from django.db import models


class DeliveryStatus(models.TextChoices):
    """Document-delivery workflow states."""

    # The file is yet to be delivered to the program
    PENDING_FILE = "PENDING_FILE", "Pending file"
    # File is delivered. Transmission Complete webhook is yet to be delivered to the program
    PENDING_WEBHOOK = "PENDING_WEBHOOK", "Pending webhook"
    # File and Transmission Complete webhooks have been delivered to the program
    DELIVERED = "DELIVERED", "Delivered"
    # Terminal failure due to errors delivering the file to the program
    FAILED_FILE = "FAILED_FILE", "Failed file"
    # Terminal failure due to errors delivering the Transmission Complete webhook to the program
    FAILED_WEBHOOK = "FAILED_WEBHOOK", "Failed webhook"


class DpwVmiInvitation(models.Model):
    """Bind an IVaaS-issued invitation identifier to its authenticated program."""

    verification_id = models.UUIDField(primary_key=True)
    program_id = models.TextField()


class DpwVmiReportRouting(models.Model):
    """Bind a DPW report confirmation code to its verified IVaaS program."""

    confirmation_code = models.TextField(primary_key=True)
    program_id = models.TextField()


class DpwVmiDocumentDelivery(models.Model):
    """A durably accepted VMI file delivery awaiting processing."""

    id = models.BigAutoField(primary_key=True)
    program_id = models.TextField()
    confirmation_code = models.TextField()
    transmission_method = models.TextField()
    source_object_key = models.TextField()
    raw_body = models.BinaryField()
    vmi_timestamp = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=DeliveryStatus,
        default=DeliveryStatus.PENDING_FILE,
    )
    file_attempts = models.PositiveIntegerField(default=0)
    webhook_attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    file_copied_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    last_error_category = models.CharField(max_length=40, blank=True)
    last_error_status = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=("status", "next_attempt_at"), name="dpw_vmi_delivery_due_idx")
        ]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=("confirmation_code", "transmission_method"),
                name="unique_dpw_vmi_delivery_identity",
            )
        ]
