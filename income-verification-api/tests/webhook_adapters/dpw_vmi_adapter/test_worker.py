"""Check durable claims, retries, and stage transitions for VMI delivery."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from io import StringIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.apps import apps
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.utils import timezone
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.forwarding import ProgramResponse
from dpw_vmi_adapter.models import DeliveryStatus, DpwVmiDocumentDelivery
from dpw_vmi_adapter.s3_delivery import CopyFailure
from dpw_vmi_adapter.worker import Claim, claim_due_delivery, process_due_deliveries
from ivaas_core.api import LogField

from income_verification.log_redaction import JsonLogFormatter


@pytest.fixture
def configured_worker(monkeypatch: pytest.MonkeyPatch) -> DpwVmiAdapterConfig:
    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    monkeypatch.setattr(configuration, "s3_inbox_bucket", "source-bucket")
    monkeypatch.setattr(configuration, "s3_endpoint_url", "http://localhost:4566")
    monkeypatch.setattr(
        configuration,
        "program",
        replace(
            configuration.program,
            program_id="test-program",
            s3_destination_bucket="destination-bucket",
            s3_destination_region="us-east-1",
            s3_destination_prefix="VMI_",
        ),
    )
    return configuration


def delivery(**overrides: object) -> DpwVmiDocumentDelivery:
    values: dict[str, object] = {
        "program_id": "test-program",
        "confirmation_code": "confirmation-123",
        "transmission_method": "s3",
        "source_object_key": "VMI_document.tar.gz",
        "raw_body": b'{"event_type":"TransmissionComplete"}',
        "vmi_timestamp": "1700000000",
    }
    values.update(overrides)
    return DpwVmiDocumentDelivery.objects.create(**values)


def test_batch_and_claim_logs_are_filterable(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    claim = Claim(42, DeliveryStatus.PENDING_FILE, 2, uuid4())
    claims = iter(((claim, True), (None, False)))
    monkeypatch.setattr("dpw_vmi_adapter.worker.claim_due_delivery", lambda: next(claims))
    monkeypatch.setattr("dpw_vmi_adapter.worker._process_claim", Mock())
    caplog.set_level(logging.INFO, logger="dpw_vmi_adapter.worker")

    assert process_due_deliveries(batch_size=3) == 1

    logs = {
        record.__dict__.get(LogField.EVENT_NAME.value): json.loads(
            JsonLogFormatter().format(record)
        )
        for record in caplog.records
        if record.name == "dpw_vmi_adapter.worker"
    }
    assert logs["dpw_vmi.document_delivery.batch_started"]["message"] == (
        "Processing up to 3 due DPW VMI document deliveries."
    )
    assert logs["dpw_vmi.document_delivery.batch_finished"]["message"] == (
        "Processed 1 due DPW VMI document deliveries."
    )
    assert logs["dpw_vmi.document_delivery.claimed"][LogField.DELIVERY_ID.value] == 42
    assert logs["dpw_vmi.document_delivery.claimed"][LogField.DELIVERY_STAGE.value] == "file"
    assert logs["dpw_vmi.document_delivery.claimed"][LogField.DELIVERY_ATTEMPT.value] == 2


@pytest.mark.django_db(transaction=True)
def test_file_then_webhook_success(
    configured_worker: DpwVmiAdapterConfig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    row = delivery()
    caplog.set_level(logging.INFO, logger="dpw_vmi_adapter.worker")

    def copy(**kwargs: object) -> None:
        assert not connection.in_atomic_block
        assert connection.connection is None
        assert kwargs["source_bucket"] == "source-bucket"
        assert kwargs["object_key"] == row.source_object_key

    sender = Mock(return_value=ProgramResponse(204, b"", None))
    monkeypatch.setattr("dpw_vmi_adapter.worker.copy_document", copy)
    monkeypatch.setattr("dpw_vmi_adapter.worker.forward_webhook", sender)

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_WEBHOOK
    assert row.file_copied_at is not None
    assert row.file_attempts == 1
    assert row.claim_token is None

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.DELIVERED
    assert row.delivered_at is not None
    assert row.webhook_attempts == 1
    assert row.claim_token is None
    assert sender.call_args.args == (bytes(row.raw_body),)
    assert sender.call_args.kwargs["vmi_timestamp"] == row.vmi_timestamp
    assert sender.call_args.kwargs["webhook_request_id"]
    logs = {
        record.__dict__.get(LogField.EVENT_NAME.value): json.loads(
            JsonLogFormatter().format(record)
        )
        for record in caplog.records
        if record.name == "dpw_vmi_adapter.worker"
    }
    assert logs["dpw_vmi.document_delivery.batch_started"]["level"] == "INFO"
    assert logs["dpw_vmi.document_delivery.batch_finished"]["message"] == (
        "Processed 1 due DPW VMI document deliveries."
    )
    assert logs["dpw_vmi.document_delivery.claimed"][LogField.DELIVERY_ID.value] == row.pk
    successes = [
        json.loads(JsonLogFormatter().format(record))
        for record in caplog.records
        if record.__dict__.get(LogField.EVENT_NAME.value)
        == "dpw_vmi.document_delivery.stage_succeeded"
    ]
    assert [entry[LogField.DELIVERY_STAGE.value] for entry in successes] == ["file", "webhook"]
    assert all(entry[LogField.DELIVERY_ATTEMPT.value] == 1 for entry in successes)


@pytest.mark.django_db(transaction=True)
def test_file_failure_retries_six_times_then_stops(
    configured_worker: DpwVmiAdapterConfig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    row = delivery()
    caplog.set_level(logging.INFO, logger="dpw_vmi_adapter.worker")
    copy = Mock(side_effect=CopyFailure("s3_service", "404", retryable=True))
    monkeypatch.setattr("dpw_vmi_adapter.worker.copy_document", copy)

    for attempt in range(1, 7):
        assert process_due_deliveries(batch_size=1) == 1
        row.refresh_from_db()
        assert row.file_attempts == attempt
        assert row.claim_token is None
        assert row.status == (
            DeliveryStatus.PENDING_FILE if attempt < 6 else DeliveryStatus.FAILED_FILE
        )
        if attempt < 6:
            assert row.next_attempt_at is not None
            row.next_attempt_at = timezone.now() - timedelta(seconds=1)
            row.save(update_fields=("next_attempt_at",))

    assert process_due_deliveries(batch_size=1) == 0
    assert copy.call_count == 6
    assert row.last_error_category == "s3_service"
    assert row.last_error_status == "404"
    retries = [
        record
        for record in caplog.records
        if record.__dict__.get(LogField.EVENT_NAME.value)
        == "dpw_vmi.document_delivery.retry_scheduled"
    ]
    assert len(retries) == 5
    assert all(record.levelno == logging.WARNING for record in retries)
    terminal = next(
        record
        for record in caplog.records
        if record.__dict__.get(LogField.EVENT_NAME.value) == "dpw_vmi.document_delivery.failed"
    )
    terminal_log = json.loads(JsonLogFormatter().format(terminal))
    assert terminal_log[LogField.DELIVERY_ID.value] == row.pk
    assert terminal_log[LogField.DELIVERY_STAGE.value] == "file"
    assert terminal_log[LogField.DELIVERY_ATTEMPT.value] == 6


@pytest.mark.django_db(transaction=True)
def test_expired_sixth_claim_becomes_terminal_without_seventh_call(
    configured_worker: DpwVmiAdapterConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = delivery(
        file_attempts=6,
        claim_token=uuid4(),
        next_attempt_at=timezone.now() - timedelta(seconds=1),
    )
    copy = Mock()
    monkeypatch.setattr("dpw_vmi_adapter.worker.copy_document", copy)

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.FAILED_FILE
    assert row.file_attempts == 6
    assert row.last_error_category == "claim_expired"
    assert row.claim_token is None
    copy.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_requeue_failed_file_gives_worker_a_fresh_attempt() -> None:
    row = delivery(
        status=DeliveryStatus.FAILED_FILE,
        file_attempts=6,
        claim_token=uuid4(),
        last_error_category="s3_service",
        last_error_status="404",
    )
    output = StringIO()

    call_command("requeue_vmi_delivery", str(row.pk), stdout=output)

    assert output.getvalue() == f"Requeued VMI delivery {row.pk}.\n"
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_FILE
    assert row.file_attempts == 0
    assert row.claim_token is None
    assert row.last_error_category == row.last_error_status == ""
    with pytest.raises(CommandError, match="has FAILED_FILE status"):
        call_command("requeue_vmi_delivery", str(row.pk))

    claim, found = claim_due_delivery()
    assert found
    assert claim is not None
    assert claim.delivery_id == row.pk
    assert claim.attempt == 1
    row.refresh_from_db()
    assert row.claim_token == claim.token


@pytest.mark.django_db
@pytest.mark.parametrize("status", [DeliveryStatus.FAILED_WEBHOOK, DeliveryStatus.DELIVERED])
def test_requeue_rejects_other_terminal_states(status: DeliveryStatus) -> None:
    row = delivery(status=status, file_attempts=1)

    with pytest.raises(CommandError, match="has FAILED_FILE status"):
        call_command("requeue_vmi_delivery", str(row.pk))

    row.refresh_from_db()
    assert row.status == status
    assert row.file_attempts == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("requeue", [False, True])
def test_stale_copy_result_cannot_advance_newer_claim(
    configured_worker: DpwVmiAdapterConfig,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    requeue: bool,
) -> None:
    row = delivery()
    caplog.set_level(logging.INFO, logger="dpw_vmi_adapter.worker")

    def copy(**kwargs: object) -> None:
        row.refresh_from_db()
        old_token = row.claim_token
        assert old_token is not None
        DpwVmiDocumentDelivery.objects.filter(pk=row.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1)
        )
        if requeue:
            DpwVmiDocumentDelivery.objects.filter(pk=row.pk).update(
                status=DeliveryStatus.FAILED_FILE
            )
            call_command("requeue_vmi_delivery", str(row.pk), stdout=StringIO())
        claim, found = claim_due_delivery()
        assert found
        assert claim is not None
        assert claim.attempt == (1 if requeue else 2)
        assert claim.token != old_token

    monkeypatch.setattr("dpw_vmi_adapter.worker.copy_document", copy)

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_FILE
    assert row.file_attempts == (1 if requeue else 2)
    assert row.file_copied_at is None
    assert row.claim_token is not None
    assert any(
        record.__dict__.get(LogField.EVENT_NAME.value) == "dpw_vmi.document_delivery.stale_result"
        for record in caplog.records
    )


@pytest.mark.django_db(transaction=True)
def test_skip_locked_claims_another_due_row() -> None:
    locked = delivery()
    available = delivery(confirmation_code="confirmation-456")

    with transaction.atomic():
        DpwVmiDocumentDelivery.objects.select_for_update().get(pk=locked.pk)
        with ThreadPoolExecutor(max_workers=1) as executor:
            claim, found = executor.submit(claim_due_delivery).result(timeout=5)

    assert found
    assert claim is not None
    assert claim.delivery_id == available.pk
    locked.refresh_from_db()
    assert locked.file_attempts == 0


@pytest.mark.django_db(transaction=True)
def test_redirect_is_terminal_and_network_failure_retries(
    configured_worker: DpwVmiAdapterConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = delivery(status=DeliveryStatus.PENDING_WEBHOOK)
    sender = Mock(return_value=ProgramResponse(502, b"", None, "redirect"))
    monkeypatch.setattr("dpw_vmi_adapter.worker.forward_webhook", sender)

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.FAILED_WEBHOOK

    row.status = DeliveryStatus.PENDING_WEBHOOK
    row.next_attempt_at = timezone.now()
    row.save(update_fields=("status", "next_attempt_at"))
    sender.return_value = ProgramResponse(504, b"", None, "network_failure")
    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_WEBHOOK
    assert row.webhook_attempts == 2
    assert row.next_attempt_at is not None
    assert row.next_attempt_at > timezone.now()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("response", "expected_status"),
    [
        (ProgramResponse(429, b"", None, "response_read_failed"), DeliveryStatus.PENDING_WEBHOOK),
        (ProgramResponse(202, b"", None, "response_read_failed"), DeliveryStatus.DELIVERED),
        (ProgramResponse(200, b"", None, "response_too_large"), DeliveryStatus.DELIVERED),
        (ProgramResponse(503, b"", None, "response_too_large"), DeliveryStatus.PENDING_WEBHOOK),
    ],
)
def test_program_status_is_preserved_after_response_handling_error(
    configured_worker: DpwVmiAdapterConfig,
    monkeypatch: pytest.MonkeyPatch,
    response: ProgramResponse,
    expected_status: DeliveryStatus,
) -> None:
    row = delivery(status=DeliveryStatus.PENDING_WEBHOOK)
    monkeypatch.setattr("dpw_vmi_adapter.worker.forward_webhook", Mock(return_value=response))

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == expected_status


@pytest.mark.django_db(transaction=True)
def test_webhook_retry_uses_fresh_request_id_and_exact_body(
    configured_worker: DpwVmiAdapterConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = delivery(status=DeliveryStatus.PENDING_WEBHOOK)
    sender = Mock(side_effect=[ProgramResponse(503, b"", None), ProgramResponse(204, b"", None)])
    monkeypatch.setattr("dpw_vmi_adapter.worker.forward_webhook", sender)

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_WEBHOOK
    row.next_attempt_at = timezone.now() - timedelta(seconds=1)
    row.save(update_fields=("next_attempt_at",))
    assert process_due_deliveries(batch_size=1) == 1

    first, second = sender.call_args_list
    assert first.args == second.args == (bytes(row.raw_body),)
    assert first.kwargs["webhook_request_id"] != second.kwargs["webhook_request_id"]
    row.refresh_from_db()
    assert row.status == DeliveryStatus.DELIVERED
