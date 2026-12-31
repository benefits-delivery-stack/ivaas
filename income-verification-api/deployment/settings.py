"""Program and adapter declarations for this deployment."""

from collections.abc import Mapping

import environ

env = environ.Env()

# Program-specific configuration. Program IDs are stable machine and human identifiers.
# The presence of an adapter subkey implies integration with the corresponding adapter.
PROGRAMS: Mapping[str, Mapping[str, Mapping[str, object]]] = {
    "cobees": {
        "dpw_vmi": {
            "webhook_url": env("COBEES_VMI_WEBHOOK_URL", default=None),
            "webhook_signing_key": env("COBEES_VMI_WEBHOOK_SIGNING_KEY", default=None),
            "invitations_enabled": env.bool("COBEES_VMI_INVITATIONS_ENABLED", default=False),
            "invitation_base_url": env.str("COBEES_VMI_INVITATION_BASE_URL", default=""),
            "invitation_api_key": env.str("COBEES_VMI_INVITATION_API_KEY", default=""),
            "managed_vmi_file_delivery_enabled": env.bool(
                "COBEES_VMI_MANAGED_FILE_DELIVERY_ENABLED", default=False
            ),
            "s3_destination_bucket": env.str("COBEES_VMI_S3_DESTINATION_BUCKET", default=""),
            "s3_destination_region": env.str("COBEES_VMI_S3_DESTINATION_REGION", default=""),
            "s3_destination_prefix": env.str("COBEES_VMI_S3_DESTINATION_PREFIX", default=""),
        },
    },
}

# Adapter configurations
# Each key is a Django app module.
# Enabled adapters join INSTALLED_APPS, expose their urls module under /api/, and log via the
# application handler.
ADAPTERS: Mapping[str, Mapping[str, object]] = {
    "cdle_adapter": {
        "enabled": env.bool("CDLE_ADAPTER_ENABLED", default=False),
        "config": {
            "account_url": env("CDLE_ACCOUNT_URL", default=None),
            "account_identifier": env("CDLE_ACCOUNT_IDENTIFIER", default=None),
            "user": env("CDLE_USER", default=None),
            "private_key": env("CDLE_PRIVATE_KEY", default=None),
            "environment": env("CDLE_ENVIRONMENT", default=None),
            "timeout_seconds": env.int("CDLE_TIMEOUT_SECONDS", default=5),
        },
        "retry_policy": {
            "max_attempts": env.int("CDLE_RETRY_POLICY_MAX_ATTEMPTS", default=3),
            "backoff": {
                "strategy": "exponential",
                "initial_seconds": env.float(
                    "CDLE_RETRY_POLICY_BACKOFF_INITIAL_SECONDS", default=0.5
                ),
                "max_seconds": env.float("CDLE_RETRY_POLICY_BACKOFF_MAX_SECONDS", default=5),
            },
        },
        "circuit_breaker": {
            "failure_threshold": env.int("CDLE_CIRCUIT_BREAKER_FAILURE_THRESHOLD", default=5),
            "reset_timeout_seconds": env.float(
                "CDLE_CIRCUIT_BREAKER_RESET_TIMEOUT_SECONDS", default=30
            ),
        },
    },
    "dpw_vmi_adapter": {
        "enabled": env.bool("DPW_VMI_ADAPTER_ENABLED", default=True),
        "config": {
            "webhook_path": env.str("DPW_VMI_WEBHOOK_PATH", default="/dpw-vmi/v1/income-report"),
            "webhook_api_key": env.str("DPW_VMI_WEBHOOK_API_KEY", default=""),
            "invitation_timeout_seconds": env.int("DPW_VMI_INVITATION_TIMEOUT_SECONDS", default=10),
            "webhook_timestamp_max_age_seconds": env.int(
                "DPW_VMI_WEBHOOK_TIMESTAMP_MAX_AGE_SECONDS", default=300
            ),
            "program_timeout_seconds": env.int("DPW_VMI_PROGRAM_TIMEOUT_SECONDS", default=30),
            "s3_inbox_prefix": env.str("DPW_VMI_S3_INBOX_PREFIX", default=""),
            "s3_inbox_bucket": env.str("DPW_VMI_S3_INBOX_BUCKET", default=""),
            "s3_endpoint_url": env.str("DPW_VMI_S3_ENDPOINT_URL", default=""),
        },
    },
}
