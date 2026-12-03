"""Check the single-call S3 copy and safe failure classification."""

import os
import tarfile
from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.apps import apps
from dpw_vmi_adapter.apps import DpwVmiAdapterConfig
from dpw_vmi_adapter.forwarding import ProgramResponse
from dpw_vmi_adapter.models import DeliveryStatus, DpwVmiDocumentDelivery
from dpw_vmi_adapter.programs import DpwVmiProgram
from dpw_vmi_adapter.s3_delivery import CopyFailure, copy_document
from dpw_vmi_adapter.worker import process_due_deliveries

PROGRAM = DpwVmiProgram(
    program_id="test-program",
    webhook_url="https://program.example/webhook",
    webhook_signing_key="test-key",
    managed_vmi_file_delivery_enabled=True,
    s3_destination_bucket="destination-bucket",
    s3_destination_region="us-east-1",
    s3_destination_prefix="VMI_",
)
KEY = "VMI_document.tar.gz"


def test_copy_uses_one_server_side_s3_call(monkeypatch: pytest.MonkeyPatch) -> None:
    boto3 = pytest.importorskip("boto3")
    Stubber = pytest.importorskip("botocore.stub").Stubber

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    client = boto3.client("s3", region_name="us-east-1")
    close = Mock(wraps=client.close)
    monkeypatch.setattr(client, "close", close)
    monkeypatch.setattr(boto3, "client", Mock(return_value=client))
    with Stubber(client) as stubber:
        stubber.add_response(
            "copy_object",
            {},
            {
                "Bucket": "destination-bucket",
                "Key": KEY,
                "CopySource": {"Bucket": "source-bucket", "Key": KEY},
            },
        )
        copy_document(
            source_bucket="source-bucket",
            destination=PROGRAM,
            object_key=KEY,
            endpoint_url="http://localhost:4566",
        )
        stubber.assert_no_pending_responses()
    close.assert_called_once_with()


@pytest.mark.parametrize(
    ("code", "status", "retryable"),
    [
        ("NoSuchKey", 404, True),
        ("NoSuchBucket", 404, False),
        ("SlowDown", 503, True),
        ("AccessDenied", 403, False),
        ("InvalidRequest", 400, False),
    ],
)
def test_copy_classifies_s3_errors(
    monkeypatch: pytest.MonkeyPatch, code: str, status: int, retryable: bool
) -> None:
    boto3 = pytest.importorskip("boto3")
    Stubber = pytest.importorskip("botocore.stub").Stubber

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    client = boto3.client("s3", region_name="us-east-1")
    close = Mock(wraps=client.close)
    monkeypatch.setattr(client, "close", close)
    monkeypatch.setattr(boto3, "client", Mock(return_value=client))
    with Stubber(client) as stubber:
        stubber.add_client_error("copy_object", service_error_code=code, http_status_code=status)
        with pytest.raises(CopyFailure) as failure:
            copy_document(
                source_bucket="source-bucket",
                destination=PROGRAM,
                object_key=KEY,
                endpoint_url="http://localhost:4566",
            )
    close.assert_called_once_with()
    assert failure.value.category == "s3_service"
    assert failure.value.status == str(status)
    assert failure.value.retryable is retryable


def test_copy_rejects_key_outside_program_prefix() -> None:
    with pytest.raises(CopyFailure) as failure:
        copy_document(
            source_bucket="source-bucket",
            destination=PROGRAM,
            object_key="other/document.tar.gz",
            endpoint_url="",
        )
    assert failure.value.category == "destination_prefix_mismatch"
    assert not failure.value.retryable


@pytest.mark.skipif(
    not os.environ.get("DPW_VMI_TEST_S3_ENDPOINT"), reason="FakeCloud endpoint is not configured"
)
@pytest.mark.django_db(transaction=True)
def test_fakecloud_worker_copies_exact_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    boto3 = pytest.importorskip("boto3")
    endpoint = os.environ["DPW_VMI_TEST_S3_ENDPOINT"]
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    client = boto3.client("s3", region_name="us-east-1", endpoint_url=endpoint)
    source_bucket = f"vmi-source-{uuid4().hex}"
    destination_bucket = f"vmi-destination-{uuid4().hex}"
    client.create_bucket(Bucket=source_bucket)
    client.create_bucket(Bucket=destination_bucket)
    key = f"VMI_{uuid4().hex}.tar.gz"
    archive = BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as file:
        info = tarfile.TarInfo("VMI_document.pdf")
        info.size = 0
        file.addfile(info, BytesIO())
    expected = archive.getvalue()
    client.put_object(Bucket=source_bucket, Key=key, Body=expected)

    configuration = apps.get_app_config("dpw_vmi_adapter")
    assert isinstance(configuration, DpwVmiAdapterConfig)
    monkeypatch.setattr(configuration, "s3_inbox_bucket", source_bucket)
    monkeypatch.setattr(configuration, "s3_endpoint_url", endpoint)
    monkeypatch.setattr(
        configuration,
        "program",
        replace(PROGRAM, s3_destination_bucket=destination_bucket),
    )
    sender = Mock(return_value=ProgramResponse(204, b"", None))
    monkeypatch.setattr("dpw_vmi_adapter.worker.forward_webhook", sender)
    row = DpwVmiDocumentDelivery.objects.create(
        program_id=PROGRAM.program_id,
        confirmation_code=uuid4().hex,
        transmission_method="s3",
        source_object_key=key,
        raw_body=b'{"event_type":"TransmissionComplete"}',
        vmi_timestamp="1700000000",
    )

    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.PENDING_WEBHOOK
    copied = client.get_object(Bucket=destination_bucket, Key=key)["Body"].read()
    assert copied == expected
    assert process_due_deliveries(batch_size=1) == 1
    row.refresh_from_db()
    assert row.status == DeliveryStatus.DELIVERED
    assert sender.call_args.args == (bytes(row.raw_body),)
