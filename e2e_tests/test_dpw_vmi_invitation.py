"""Exercise a local DPW VMI invitation through both webhook deliveries."""

import json
from urllib.parse import quote
from uuid import UUID, uuid4

from e2e_test_client import request_json, required_env


def test_mock_dpw_invitation_round_trip(base_url: str, access_token: str) -> None:
    correlation_id = f"{uuid4()}:vmi-e2e"
    application_id = f"VMI-E2E-{uuid4()}"
    metrics = {"applicant-age": "50", "applicant-jurisdiction": "San Bello"}
    program_id = required_env("E2E_VMI_PROGRAM_ID")
    connection_status, _, connection = request_json(
        f"{base_url}/api/v1/test-connection",
        endpoint="VMI mock client connection",
        headers={"Authorization": f"Bearer {access_token}", "Correlation-Id": str(uuid4())},
    )
    assert connection_status == 200, f"VMI mock client returned HTTP {connection_status}."
    assert isinstance(connection, dict)
    assert connection.get("authenticatedAs") == program_id, (
        "VMI mock client must be mapped to the expected program in IVaaS."
    )
    status, headers, invitation = request_json(
        f"{base_url}/api/dpw-vmi/v1/invitations",
        endpoint="VMI invitation endpoint",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Correlation-Id": correlation_id,
        },
        data=json.dumps(
            {
                "custom_attributes": {"application_id": application_id},
                "metrics_attributes": metrics,
            }
        ).encode(),
    )
    assert status == 201, f"VMI invitation returned HTTP {status}; expected 201."
    assert headers.get("Correlation-Id") == correlation_id
    assert isinstance(invitation, dict)
    verification_id = str(UUID(invitation["verification_id"]))
    assert isinstance(invitation.get("tokenized_url"), str)

    link_status, _, completed = request_json(
        invitation["tokenized_url"], endpoint="Mock DPW invitation link"
    )
    assert link_status == 200, "Mock DPW did not complete the invitation."
    assert isinstance(completed, dict)
    assert completed["custom_attributes"] == {
        "application_id": application_id,
        "program_id": program_id,
        "correlation_id": correlation_id,
        "verification_id": verification_id,
    }
    assert completed["metrics_attributes"] == {**metrics, "source": "vmi-e2e"}
    assert completed["report_status"] == 200
    assert completed["completion_status"] == 200

    confirmation_code = completed["confirmation_code"]
    assert isinstance(confirmation_code, str)
    assert confirmation_code
    receiver_url = required_env("E2E_VMI_RECEIVER_URL").rstrip("/")
    receiver_status, _, received = request_json(
        f"{receiver_url}/{quote(confirmation_code, safe='')}",
        endpoint="Mock program webhook receiver",
    )
    assert receiver_status == 200
    assert received == {"events": ["ReportSubmission", "TransmissionComplete"]}
