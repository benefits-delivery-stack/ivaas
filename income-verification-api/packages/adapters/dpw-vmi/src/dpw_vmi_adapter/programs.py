"""Resolve the program configured to receive DPW VMI webhooks."""

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


@dataclass(frozen=True, slots=True)
class DpwVmiProgram:
    """A program enrolled in the DPW VMI adapter.

    Attributes:
        program_id: Stable IVaaS program identifier.
        webhook_url: Configured destination for forwarded VMI webhooks.
        webhook_signing_key: Secret used to sign forwarded webhook bodies.
        invitations_enabled: Whether this program may create DPW VMI invitations.
        managed_vmi_file_delivery_enabled: Whether IVaaS acts as file delivery middleware.
        s3_destination_bucket: Program bucket receiving copied files.
        s3_destination_region: AWS region of that bucket.
        s3_destination_prefix: Allowed destination object-key prefix.
    """

    program_id: str
    webhook_url: str
    webhook_signing_key: str
    managed_vmi_file_delivery_enabled: bool
    invitations_enabled: bool = False
    s3_destination_bucket: str = ""
    s3_destination_region: str = ""
    s3_destination_prefix: str = ""


def configured_programs() -> tuple[DpwVmiProgram, ...]:
    """Return the programs enrolled in DPW VMI. Rejects invalid configuration."""
    programs = []
    for program_id, program_settings in settings.PROGRAMS.items():
        if "dpw_vmi" not in program_settings:
            continue

        configuration = program_settings["dpw_vmi"]
        programs.append(
            DpwVmiProgram(
                program_id=program_id,
                webhook_url=_validated_webhook_url(program_id, configuration.get("webhook_url")),
                webhook_signing_key=_validated_webhook_signing_key(
                    program_id, configuration.get("webhook_signing_key")
                ),
                managed_vmi_file_delivery_enabled=_validated_managed_delivery_enabled(
                    program_id, configuration.get("managed_vmi_file_delivery_enabled")
                ),
                invitations_enabled=_validated_invitations_enabled(
                    program_id, configuration.get("invitations_enabled", False)
                ),
                s3_destination_bucket=_managed_setting(
                    program_id, configuration, "s3_destination_bucket"
                ),
                s3_destination_region=_managed_setting(
                    program_id, configuration, "s3_destination_region"
                ),
                s3_destination_prefix=_managed_setting(
                    program_id, configuration, "s3_destination_prefix"
                ),
            )
        )
    return tuple(programs)


def _validated_webhook_url(program_id: str, value: object) -> str:
    if not isinstance(value, str) or not _is_url(value):
        raise ImproperlyConfigured(
            f"PROGRAMS[{program_id!r}]['dpw_vmi']['webhook_url'] must be a valid URL."
        )
    return value


def _validated_webhook_signing_key(program_id: str, value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ImproperlyConfigured(
            f"PROGRAMS[{program_id!r}]['dpw_vmi']"
            "['webhook_signing_key'] must be a non-empty string."
        )
    return value


def _validated_managed_delivery_enabled(program_id: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ImproperlyConfigured(
            f"PROGRAMS[{program_id!r}]['dpw_vmi']"
            "['managed_vmi_file_delivery_enabled'] must be a boolean."
        )
    return value


def _validated_invitations_enabled(program_id: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise ImproperlyConfigured(
            f"PROGRAMS[{program_id!r}]['dpw_vmi']['invitations_enabled'] must be a boolean."
        )
    return value


def _managed_setting(program_id: str, configuration: Mapping[str, object], name: str) -> str:
    value = configuration.get(name, "")
    enabled = configuration.get("managed_vmi_file_delivery_enabled")
    if not isinstance(value, str) or (enabled and not value):
        raise ImproperlyConfigured(
            f"PROGRAMS[{program_id!r}]['dpw_vmi'][{name!r}] must be a non-empty string "
            "when managed delivery is enabled."
        )
    return value


def _is_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return False
    allowed_schemes = {"http", "https"} if settings.DEBUG else {"https"}
    return (
        parsed.scheme in allowed_schemes and parsed.hostname is not None and parsed.username is None
    )
