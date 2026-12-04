"""Claim due VMI deliveries and advance each stage after its external call."""

import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from django.apps import apps
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.forwarding import forward_webhook
from dpw_vmi_adapter.models import DeliveryStatus, DpwVmiDocumentDelivery
from dpw_vmi_adapter.s3_delivery import CopyFailure, copy_document
from income_verification.request_context import LogField

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 6
RETRY_DELAY = timedelta(minutes=2)
CLAIM_DEADLINE = timedelta(minutes=2)


@dataclass(frozen=True, slots=True)
class Claim:
    """The row generation owned by one worker attempt."""

    delivery_id: int
    status: str
    attempt: int


def claim_due_delivery() -> tuple[Claim | None, bool]:
    """Claim one eligible row, or terminalize an expired final claim."""
    now = timezone.now()
    with transaction.atomic():
        delivery = (
            DpwVmiDocumentDelivery.objects.select_for_update(skip_locked=True)
            .filter(status__in=(DeliveryStatus.PENDING_FILE, DeliveryStatus.PENDING_WEBHOOK))
            .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
            .order_by("next_attempt_at", "id")
            .first()
        )
        if delivery is None:
            return None, False
        file_stage = delivery.status == DeliveryStatus.PENDING_FILE
        count_field = "file_attempts" if file_stage else "webhook_attempts"
        attempts = getattr(delivery, count_field)
        if attempts >= MAX_ATTEMPTS:
            delivery.status = (
                DeliveryStatus.FAILED_FILE if file_stage else DeliveryStatus.FAILED_WEBHOOK
            )
            delivery.next_attempt_at = None
            delivery.last_error_category = "claim_expired"
            delivery.last_error_status = ""
            delivery.save()
            transaction.on_commit(lambda: _log_terminal(delivery, attempts))
            return None, True
        attempt = attempts + 1
        setattr(delivery, count_field, attempt)
        delivery.next_attempt_at = now + CLAIM_DEADLINE
        delivery.save(update_fields=(count_field, "next_attempt_at", "updated_at"))
        return Claim(delivery.pk, delivery.status, attempt), True


def process_due_deliveries(*, batch_size: int = 20) -> int:
    """Run one batch, claiming each row just before its network call."""
    logger.info(
        "Processing up to %s due DPW VMI document deliveries.",
        batch_size,
        extra={LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.batch_started"},
    )
    processed = 0
    for _ in range(batch_size):
        claim, found = claim_due_delivery()
        if not found:
            break
        processed += 1
        if claim is not None:
            logger.info(
                "DPW VMI document delivery claimed.",
                extra={
                    LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.claimed",
                    LogField.DELIVERY_ID.value: claim.delivery_id,
                    LogField.DELIVERY_STAGE.value: _stage(claim.status),
                    LogField.DELIVERY_ATTEMPT.value: claim.attempt,
                },
            )
            _process_claim(claim)
    logger.info(
        "Processed %s due DPW VMI document deliveries.",
        processed,
        extra={LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.batch_finished"},
    )
    return processed


def _stage(status: str) -> str:
    return (
        "file" if status in (DeliveryStatus.PENDING_FILE, DeliveryStatus.FAILED_FILE) else "webhook"
    )


def _process_claim(claim: Claim) -> None:
    delivery = DpwVmiDocumentDelivery.objects.get(pk=claim.delivery_id)
    connection.close()
    configuration = apps.get_app_config("dpw_vmi_adapter")
    if not isinstance(configuration, DpwVmiAdapterConfig):
        raise RuntimeError("DPW VMI adapter configuration is unavailable")
    program = configuration.program
    if delivery.program_id != program.program_id:
        _record_result(claim, success=False, category="program_configuration")
        return
    if claim.status == DeliveryStatus.PENDING_FILE:
        try:
            copy_document(
                source_bucket=configuration.s3_inbox_bucket,
                destination=program,
                object_key=delivery.source_object_key,
                endpoint_url=configuration.s3_endpoint_url,
            )
        except CopyFailure as error:
            _record_result(
                claim,
                success=False,
                retryable=error.retryable,
                category=error.category,
                error_status=error.status,
            )
        else:
            _record_result(claim, success=True)
    else:
        _process_webhook_claim(claim, delivery, configuration)


def _process_webhook_claim(
    claim: Claim, delivery: DpwVmiDocumentDelivery, configuration: DpwVmiAdapterConfig
) -> None:
    response = forward_webhook(
        bytes(delivery.raw_body),
        program=configuration.program,
        timeout_seconds=configuration.program_timeout_seconds,
        vmi_timestamp=delivery.vmi_timestamp,
        confirmation_code=delivery.confirmation_code,
        webhook_request_id=str(uuid4()),
    )
    status = response.status_code
    category = response.error_category
    success = category not in {"network_failure", "redirect", "response_read_failed"} and (
        200 <= status < 300
    )
    retryable = (
        category == "network_failure"
        or (category != "redirect" and (status == 429 or status >= 500))
        or (category == "response_read_failed" and not 400 <= status < 500)
    )
    _record_result(
        claim,
        success=success,
        retryable=retryable,
        category=category or ("program_http" if not success else ""),
        error_status=str(status) if not success else "",
    )


def _record_result(
    claim: Claim,
    *,
    success: bool,
    retryable: bool = False,
    category: str = "",
    error_status: str = "",
) -> None:
    """Commit a result only while this attempt still owns the row."""
    with transaction.atomic():
        delivery = DpwVmiDocumentDelivery.objects.select_for_update().get(pk=claim.delivery_id)
        file_stage = claim.status == DeliveryStatus.PENDING_FILE
        if (
            delivery.status != claim.status
            or (delivery.file_attempts if file_stage else delivery.webhook_attempts)
            != claim.attempt
        ):
            logger.info(
                "Discarded stale DPW VMI document delivery result.",
                extra={
                    LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.stale_result",
                    LogField.DELIVERY_ID.value: claim.delivery_id,
                    LogField.DELIVERY_STAGE.value: _stage(claim.status),
                    LogField.DELIVERY_ATTEMPT.value: claim.attempt,
                },
            )
            return
        now = timezone.now()
        if success:
            if file_stage:
                delivery.status = DeliveryStatus.PENDING_WEBHOOK
                delivery.file_copied_at = now
                delivery.next_attempt_at = now
            else:
                delivery.status = DeliveryStatus.DELIVERED
                delivery.delivered_at = now
                delivery.next_attempt_at = None
            delivery.last_error_category = ""
            delivery.last_error_status = ""
        else:
            delivery.last_error_category = category[:40]
            delivery.last_error_status = error_status[:20]
            if retryable and claim.attempt < MAX_ATTEMPTS:
                delivery.next_attempt_at = now + RETRY_DELAY
            else:
                delivery.status = (
                    DeliveryStatus.FAILED_FILE if file_stage else DeliveryStatus.FAILED_WEBHOOK
                )
                delivery.next_attempt_at = None
        delivery.save()
    _log_result(delivery, claim, success=success, retryable=retryable)


def _log_result(
    delivery: DpwVmiDocumentDelivery, claim: Claim, *, success: bool, retryable: bool
) -> None:
    if success:
        logger.info(
            "DPW VMI document delivery stage succeeded.",
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.stage_succeeded",
                LogField.DELIVERY_ID.value: delivery.pk,
                LogField.DELIVERY_STAGE.value: _stage(claim.status),
                LogField.DELIVERY_ATTEMPT.value: claim.attempt,
            },
        )
    elif retryable and claim.attempt < MAX_ATTEMPTS:
        logger.warning(
            "DPW VMI document delivery retry scheduled for %s (status %s).",
            delivery.next_attempt_at,
            delivery.last_error_status or "unavailable",
            extra={
                LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.retry_scheduled",
                LogField.DELIVERY_ID.value: delivery.pk,
                LogField.DELIVERY_STAGE.value: _stage(claim.status),
                LogField.DELIVERY_ATTEMPT.value: claim.attempt,
                LogField.ERROR_TYPE.value: delivery.last_error_category,
            },
        )
    else:
        _log_terminal(delivery, claim.attempt)


def _log_terminal(delivery: DpwVmiDocumentDelivery, attempts: int) -> None:
    logger.error(
        "DPW VMI document delivery failed.",
        extra={
            LogField.EVENT_NAME.value: "dpw_vmi.document_delivery.failed",
            LogField.DELIVERY_ID.value: delivery.pk,
            LogField.PROGRAM_ID.value: delivery.program_id,
            LogField.DELIVERY_STAGE.value: _stage(delivery.status),
            LogField.DELIVERY_ATTEMPT.value: attempts,
            LogField.ERROR_TYPE.value: delivery.last_error_category,
        },
    )
