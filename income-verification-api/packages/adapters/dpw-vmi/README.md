# DPW VMI adapter

Adapter for Digital Public Works Verify My Income (VMI).

The IVaaS API receives VMI webhooks, and the [delivery worker](#delivery-worker) handles managed
document delivery.

## Configuration

### Adapter

| Field                               | Description                                                                                           | Type / expected value                                  |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `enabled`                           | Whether or not the adapter is enabled                                                                 | Boolean, e.g. `True`                                   |
| `webhook_path`                      | The URL where the adapter expects to reveive webhook events                                           | URL path string, e.g. `/dpw-vmi/v1/income-report`      |
| `webhook_api_key`                   | The API key the adapter uses to verify the signature of incoming webhook events                       | Non-empty string                                       |
| `invitation_timeout_seconds`        | Maximum time to wait for DPW's invitation API                                                         | Positive integer, default `10`                         |
| `webhook_timestamp_max_age_seconds` | The maximum allowed age for a webhook event                                                           | Positive integer, e.g. `300`                           |
| `program_timeout_seconds`           | The maximum time IVaaS will wait for a program's response to a forwarded webhook                      | Positive integer, e.g. `30`                            |
| `s3_inbox_prefix`                   | The configured directory prefix that must correspond to the DPW directory configuration at onboarding | String, e.g. `incoming/`                               |
| `s3_inbox_bucket`                   | IVaaS-owned bucket where DPW uploads files for managed delivery                                       | Non-empty bucket name when managed delivery is enabled |
| `s3_endpoint_url`                   | Optional S3 endpoint override for local FakeCloud testing; leave empty for AWS                        | URL or empty string                                    |

### Program

| Field                               | Description                                                                                               | Type / expected value                                                                                  |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `webhook_url`                       | The URL where the program expects to receive webhook events                                               | HTTPS URL, e.g. `https://program.example/vmi-webhooks`; HTTP allowed when Django debug mode is enabled |
| `webhook_signing_key`               | The key used to sign webhook events sent from IVaaS to the program                                        | Non-empty string                                                                                       |
| `invitations_enabled`               | Whether this program may create DPW invitation links through IVaaS                                        | Boolean, default `False`                                                                               |
| `invitation_base_url`               | DPW API base URL for this program                                                                         | HTTPS URL when invitations are enabled                                                                 |
| `invitation_api_key`                | DPW API key held by IVaaS for this program                                                                | Non-empty string when invitations are enabled                                                          |
| `managed_vmi_file_delivery_enabled` | Whether IVaaS acts as an intermediary for file delivery, or if DPW delivers files directly to the program | Boolean, e.g. `False`                                                                                  |
| `s3_destination_bucket`             | Program bucket receiving files copied from the IVaaS inbox                                                | Non-empty bucket name when managed delivery is enabled                                                 |
| `s3_destination_region`             | AWS region of the program bucket                                                                          | Non-empty region when managed delivery is enabled                                                      |
| `s3_destination_prefix`             | Object-key prefix allowed in the program bucket                                                           | Non-empty prefix when managed delivery is enabled                                                      |

The adapter settings use `DPW_VMI_S3_INBOX_PREFIX`, `DPW_VMI_S3_INBOX_BUCKET`, and
`DPW_VMI_S3_ENDPOINT_URL`.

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

The request must contain a JSON `custom_attributes` object. IVaaS forwards the
original request body to DPW without adding attributes and returns DPW's successful
invitation JSON unchanged with status `201`.

## Webhook signing key

DPW's [webhook specification](https://github.com/Digital-Public-Works/dicit-webhook-api-ref-impl/blob/main/Webhooks%20Data%20Transmission%20Spec%20v1.md)
calls for a partner-supplied GUID and distinct keys for demo and production.
The [key-generation command](../../../../docs/configuration/ivaas-configuration.md#generating-api-keys)
produces a 32-character UUIDv4 GUID in hex form. Generate a separate key for
each environment.

DPW uses this shared secret to sign webhook requests; under webhook contract
2, the key itself is not sent in `X-VMI-API-Key`. The separate invitation API
key is issued by DPW to IVaaS.

Set `DPW_VMI_WEBHOOK_API_KEY` in `.envs/.local/.secrets` when the adapter is enabled.
IVaaS checks the lowercase hex HMAC-SHA512 of `<X-VMI-Timestamp>:<raw body>`
before processing a webhook. `DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS` sets
how old a timestamp may be (default 300 seconds; must be positive). Timestamps
up to 5 seconds in the future are also accepted to allow minor clock drift.
Invalid headers, signatures, or timestamps return `401`
with a generic `error_code` and `message`. The specific failure is logged
without the key, signature, or body.

## Delivery Worker

The VMI adapter uses a delivery worker to manage file deliveries.

File delivery status is managed in Postgres, with possible status' enumerated by [`DeliveryStatus` in the adapter's models.py](src/dpw_vmi_adapter/models.py).

Run the worker against the same migrated PostgreSQL database as the IVaaS API. It needs read access to
the S3 inbox, write access to the program's S3 bucket, and network access to the program's
webhook endpoint.

### Worker Commands

#### process_vmi_deliveries

Processes due deliveries and exits, intended to be run on a scheduled cadence.

Usage:
```sh
python manage.py process_vmi_deliveries
```

#### requeue_vmi_delivery

Gives a `FAILED_FILE` delivery a fresh retry budget, intended to be used as an ad-hoc remediation tool once the failure cause has been resolved.

Retrieve the failed ID from the `dpw_vmi.document_delivery.failed` log.
Once requeued, the next worker run picks up the requeued row.

On success, the command prints `Requeued VMI delivery <DELIVERY_ID>.`.

Usage:
```sh
python manage.py requeue_vmi_delivery DELIVERY_ID
```

For example, on AWS with ECS, use an Exec-enabled app task and replace the example values:
```sh
aws ecs execute-command \
  --cluster CLUSTER_NAME --task TASK_ARN --container CONTAINER_NAME \
  --interactive \
  --command "/api/.venv/bin/python /api/manage.py requeue_vmi_delivery 123"
```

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

To smoke test the vmi-adapter locally, incoming webhook events can be simulated, which can be passed to a [mock receiver](./scripts/mock_webhook_receiver.py).

1. Run `make migrate`, then `make fakecloud-up vmi-webhook-listener-mock`.
2. Start the API with `make run` in another terminal.
3. Upload the file named by the sample event:
   `make vmi-s3-upload OBJECT_KEY=VMI_00012345_20260513_ConfLALDH00100001.tar.gz`.
4. Run `make vmi-transmission-complete` to store the delivery, then
   `make vmi-process-deliveries` to copy the file and forward the webhook.
5. Check for file and webhook success events in the worker logs, and inspect the receiver with
   `docker compose logs --tail=20 program-webhook-mock`.

For another run, use a new `confirmation_code` and matching `uri`/upload key in a copy of
[`transmission-complete.json`](scripts/transmission-complete.json). Reposting the unchanged sample
is treated as a duplicate and creates no new worker work.
