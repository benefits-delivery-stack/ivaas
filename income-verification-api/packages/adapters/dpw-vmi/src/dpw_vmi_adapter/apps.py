"""Configure the DPW VMI webhook adapter."""

from collections.abc import Mapping
from typing import override

from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from dpw_vmi_adapter.programs import DpwVmiProgram, configured_programs


class DpwVmiAdapterConfig(AppConfig):
    """Validate the DPW VMI webhook adapter when Django enables it.

    Attributes:
        webhook_timestamp_max_age_seconds: Maximum allowed age of a webhook timestamp.
        metrics_attributes: IVaaS metrics added to every invitation.
        program_timeout_seconds: Outbound program request timeout in seconds.
        s3_inbox_prefix: Optional object-key prefix accepted for managed file delivery.
        s3_inbox_bucket: Trusted source bucket for managed deliveries.
        s3_endpoint_url: Optional local S3 emulator URL.
        programs_by_id: Programs configured for VMI webhook delivery.
        legacy_webhook_program_id: Program using direct webhook routing until cutover.
    """

    name = "dpw_vmi_adapter"

    @override
    def ready(self) -> None:
        configuration = settings.ADAPTERS[self.name]["config"]
        if not isinstance(configuration, Mapping):
            raise ImproperlyConfigured("DPW VMI webhook config must be a mapping.")

        legacy_program_id = configuration.get("legacy_webhook_program_id")
        max_age = configuration.get("webhook_timestamp_max_age_seconds")
        timeout = configuration.get("program_timeout_seconds")
        s3_inbox_prefix = configuration.get("s3_inbox_prefix", "")
        if legacy_program_id is not None and (
            not isinstance(legacy_program_id, str) or not legacy_program_id
        ):
            raise ImproperlyConfigured(
                "DPW VMI legacy webhook program ID must be a non-empty string."
            )
        if not isinstance(max_age, int) or max_age <= 0:
            raise ImproperlyConfigured("DPW VMI webhook timestamp maximum age must be positive.")
        if not isinstance(timeout, int) or timeout <= 0:
            raise ImproperlyConfigured("DPW VMI program timeout must be positive.")
        if not isinstance(s3_inbox_prefix, str):
            raise ImproperlyConfigured("DPW VMI S3 inbox prefix must be a string.")
        self.legacy_webhook_program_id = legacy_program_id
        self.webhook_timestamp_max_age_seconds = max_age
        self.program_timeout_seconds = timeout
        self.s3_inbox_prefix = s3_inbox_prefix

        programs = configured_programs()
        if not programs:
            raise ImproperlyConfigured(
                "dpw_vmi_adapter requires at least one program with a 'dpw_vmi' "
                "configuration in PROGRAMS."
            )

        self.programs_by_id: dict[str, DpwVmiProgram] = {
            program.program_id: program for program in programs
        }
        if legacy_program_id is not None:
            legacy_program = self.programs_by_id.get(legacy_program_id)
            if legacy_program is None:
                raise ImproperlyConfigured(
                    "DPW VMI legacy webhook program ID must name a configured program."
                )
            if (
                legacy_program.invitations_enabled
                or legacy_program.managed_vmi_file_delivery_enabled
            ):
                raise ImproperlyConfigured(
                    "DPW VMI legacy webhook program must disable invitations and managed delivery. "
                    "Clear legacy_webhook_program_id for the cutover."
                )
            legacy_key = legacy_program.webhook_api_key
            if any(
                program.webhook_api_key == legacy_key
                for program in programs
                if program.program_id != legacy_program_id
            ):
                raise ImproperlyConfigured(
                    "DPW VMI legacy webhook program must have a unique inbound signing key."
                )
        for program in programs:
            if program.program_id != legacy_program_id and not program.invitations_enabled:
                raise ImproperlyConfigured(
                    f"PROGRAMS[{program.program_id!r}]['dpw_vmi'] must enable invitations "
                    "unless it is the legacy webhook program."
                )
        self._configure_invitations(configuration, programs)
        self.s3_inbox_bucket = configuration.get("s3_inbox_bucket", "")
        self.s3_endpoint_url = configuration.get("s3_endpoint_url", "")
        if any(program.managed_vmi_file_delivery_enabled for program in programs) and (
            not isinstance(self.s3_inbox_bucket, str) or not self.s3_inbox_bucket
        ):
            raise ImproperlyConfigured(
                "DPW VMI S3 inbox bucket must be a non-empty string "
                "when managed delivery is enabled."
            )
        if not isinstance(self.s3_endpoint_url, str):
            raise ImproperlyConfigured("DPW VMI S3 endpoint URL must be a string.")

    def _configure_invitations(
        self, configuration: Mapping[str, object], programs: tuple[DpwVmiProgram, ...]
    ) -> None:
        """Validate adapter-wide settings if any program enables invitations."""
        if any(program.invitations_enabled for program in programs):
            invitation_timeout = configuration.get("invitation_timeout_seconds", 10)
            if not isinstance(invitation_timeout, int) or invitation_timeout <= 0:
                raise ImproperlyConfigured("DPW VMI invitation timeout must be positive.")
            self.invitation_timeout_seconds = invitation_timeout
            metrics = configuration.get("metrics_attributes", {})
            if not isinstance(metrics, dict) or not all(
                isinstance(value, str) for value in metrics.values()
            ):
                raise ImproperlyConfigured("DPW VMI metrics_attributes must map names to strings.")
            self.metrics_attributes: dict[str, str] = metrics
