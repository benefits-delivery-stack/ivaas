# DPW VMI adapter

Public webhook adapter for Digital Public Works Verify My Income (VMI).

## Configuration

### Adapter

| Field                               | Description                                                                                           | Type / expected value                                  |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `enabled`                           | Whether or not the adapter is enabled                                                                 | Boolean, e.g. `True`                                   |
| `webhook_path`                      | The URL where the adapter expects to reveive webhook events                                           | URL path string, e.g. `/dpw-vmi/v1/income-report`      |
| `legacy_webhook_program_id`         | Temporary flag for webhook-only pilot routing                                                         | Program ID or empty string                             |
| `invitation_timeout_seconds`        | Maximum time to wait for DPW's invitation API                                                         | Positive integer, default `10`                         |
| `metrics_attributes`                | IVaaS metrics added to every DPW invitation                                                           | Optional JSON object with string values, default `{}`  |
| `webhook_timestamp_max_age_seconds` | The maximum allowed age for a webhook event                                                           | Positive integer, e.g. `300`                           |
| `program_timeout_seconds`           | The maximum time IVaaS will wait for a program's response to a forwarded webhook                      | Positive integer, e.g. `30`                            |
| `s3_inbox_prefix`                   | The configured directory prefix that must correspond to the DPW directory configuration at onboarding | String, e.g. `incoming/`                               |
| `s3_inbox_bucket`                   | IVaaS-owned bucket where DPW uploads files for managed delivery                                       | Non-empty bucket name when managed delivery is enabled |
| `s3_endpoint_url`                   | Optional S3 endpoint override for local FakeCloud testing; leave empty for AWS                        | URL or empty string                                    |

### Program

| Field                               | Description                                                                                               | Type / expected value                                                                                  |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `webhook_url`                       | The URL where the program expects to receive webhook events                                               | HTTPS URL, e.g. `https://program.example/vmi-webhooks`; HTTP allowed when Django debug mode is enabled |
| `webhook_api_key`                   | DPW key used to verify incoming webhook signatures for this program                                       | Non-empty string                                                                                       |
| `webhook_signing_key`               | The key used to sign webhook events sent from IVaaS to the program                                        | Non-empty string                                                                                       |
| `invitations_enabled`               | Whether this program may create DPW invitation links through IVaaS                                        | Boolean, default `False`                                                                               |
| `invitation_base_url`               | DPW API base URL for this program                                                                         | HTTPS URL when invitations are enabled; HTTP allowed in debug mode                                     |
| `invitation_api_key`                | DPW API key held by IVaaS for this program                                                                | Non-empty string when invitations are enabled                                                          |
| `managed_vmi_file_delivery_enabled` | Whether IVaaS acts as an intermediary for file delivery, or if DPW delivers files directly to the program | Boolean, e.g. `False`                                                                                  |
| `s3_destination_bucket`             | Program bucket receiving files copied from the IVaaS inbox                                                | Non-empty bucket name when managed delivery is enabled                                                 |
| `s3_destination_region`             | AWS region of the program bucket                                                                          | Non-empty region when managed delivery is enabled                                                      |
| `s3_destination_prefix`             | Object-key prefix allowed in the program bucket                                                           | Non-empty prefix when managed delivery is enabled                                                      |

The adapter settings use `DPW_VMI_S3_INBOX_PREFIX`, `DPW_VMI_S3_INBOX_BUCKET`, and
`DPW_VMI_S3_ENDPOINT_URL`.

Set `DPW_VMI_LEGACY_WEBHOOK_PROGRAM_ID` to the pilot program ID for webhook-only routing.
Clear it when moving that program to full integration; this flag can be removed after the pilot.

With managed delivery enabled, IVaaS acknowledges a valid `TransmissionComplete` after storing a
delivery row. A separate worker copies the file to the program bucket under the same object key,
then forwards the original webhook body to the program. Each external stage has its own retry count.

## Webhook URL

When installed, the adapter is enabled by default. Set `DPW_VMI_ADAPTER_ENABLED=False` to remove
its endpoint.
`DPW_VMI_WEBHOOK_PATH` sets the route beneath IVaaS's `/api` prefix and defaults to
`/dpw-vmi/v1/income-report`.

See the [data flow](docs/data-flow.md) for the planned integration.

## Invitation endpoint

`POST /api/dpw-vmi/v1/invitations` creates a DPW VMI invitation link on behalf of a program. It uses the same OAuth client authentication as the core IVaaS API. The authenticated program must have `invitations_enabled=True`; otherwise IVaaS returns `403`.

For each enabled program, configure its DPW API base URL and IVaaS-held API key.
`DPW_VMI_INVITATION_TIMEOUT_SECONDS` defaults to `10`.

The request must include a valid `Correlation-Id` header and a JSON `custom_attributes` object.
IVaaS forwards program attributes and adds `program_id`, `correlation_id`, and a generated
`verification_id`; callers cannot supply these three fields. A `201` response includes DPW's
`tokenized_url` and the IVaaS `verification_id`.

Programs may send `metrics_attributes` as a JSON object with string values.
IVaaS forwards these to DPW and adds the metrics in `DPW_VMI_METRICS_ATTRIBUTES` (default `{}`) to every invitation.
If a program supplies a metric name that conflicts with an IVaaS configured metric, IVaaS returns `400` without contacting DPW.

## Webhook signing key

DPW's [webhook specification](https://github.com/Digital-Public-Works/dicit-webhook-api-ref-impl/blob/main/Webhooks%20Data%20Transmission%20Spec%20v1.md)
calls for a partner-supplied GUID and distinct keys for demo and production.
The [key-generation command](../../../../docs/configuration/ivaas-configuration.md#generating-api-keys)
produces a 32-character UUIDv4 GUID in hex form. Generate a separate key for
each environment.

DPW uses this shared secret to sign webhook requests; under webhook contract
2, the key itself is not sent in `X-VMI-API-Key`. The separate invitation API
key is issued by DPW to IVaaS.

Set each program's `webhook_api_key` when the adapter is enabled. The CoBEES setting reads
`COBEES_VMI_WEBHOOK_API_KEY`; programs do not use this key to call IVaaS.
IVaaS checks the lowercase hex HMAC-SHA512 of `<X-VMI-Timestamp>:<raw body>`
before processing a webhook. `DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS` sets
how old a timestamp may be (default 300 seconds; must be positive). Timestamps
up to 5 seconds in the future are also accepted to allow minor clock drift.
Invalid headers, signatures, or timestamps return `401`
with a generic `error_code` and `message`. The specific failure is logged
without the key, signature, or body.

## Development

The DPW VMI adapter declares its own [Makefile](./Makefile) for development and testing tasks, and is included in the
root [Makefile](../../../../Makefile) for convenience.

### AWS Integration

Since the DPW VMI adapter is designed to use AWS S3 for file transfers, there are specific development and testing conveniences:

- `make vmi-s3-upload`: Upload a fake file to the S3 inbox under the provided `OBJECT_KEY`
- `make vmi-s3-head`: Show metadata for the uploaded fake file at the provided `OBJECT_KEY`
- `make vmi-process-deliveries`: Process due delivery rows and exit

These rely on the FakeCloud AWS mocking that is configured at the IVaaS repository root.

If you prefer to set up a local aws profile and run additional aws cli commands yourself, set one up as follows:

```
aws configure set aws_access_key_id test --profile ivaas-local
aws configure set aws_secret_access_key test --profile ivaas-local
aws configure set region us-east-1 --profile ivaas-local
aws configure set endpoint_url http://localhost:4566 --profile ivaas-local
```

## Testing

To smoke test legacy webhook forwarding locally, send the sample events to a [mock receiver](./scripts/mock_webhook_receiver.py).

1. Run `make migrate`, then `make fakecloud-up vmi-webhook-listener-mock`.
2. Start the API with `make run` in another terminal.
3. Set `WEBHOOK_API_KEY` to the configured CoBEES inbound key, then run
   `make vmi-webhook-events`.
4. Inspect the receiver with
   `docker compose logs --tail=20 program-webhook-mock`.

For managed delivery, run `make test-vmi-integration` against FakeCloud. A manual
`TransmissionComplete` test also needs a preceding invitation and report with the same
confirmation code, plus the matching file in the IVaaS S3 inbox.

To test the invitation-to-webhook flow locally without DPW, run `make run-vmi-invitation`
and then `make test-e2e-vmi-invitation` in another terminal. This starts mock DPW and program
endpoints and runs IVaaS on port 8001 with legacy routing cleared. It uses the committed local
env files, without optional developer secrets. The debug API listens on all host interfaces so
the Docker mock can call back; use this target on a trusted network.
