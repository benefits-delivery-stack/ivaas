"""Validate settings and construct the Equifax adapter offline."""

from collections.abc import Mapping
from math import isfinite
from typing import cast, override

from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from ivaas_core.resilience import Resilience

from equifax_instant_client_insights_adapter.adapter import EquifaxAdapter
from equifax_instant_client_insights_adapter.client import EquifaxClient

_HOSTS = {
    "sandbox": "api.sandbox.equifax.com",
    "test": "api.uat.equifax.com",
    "production": "api.equifax.com",
}
_PROGRAM_CODES = frozenset(
    {
        "TANF",
        "NDNH",
        "HUD",
        "PHA",
        "QC",
        "QA",
        "Fraud Determination",
        "CHIP",
        "Workforce/Employment",
        "UIB",
        "Section 8",
        "LIHTC",
        "Medicaid",
        "Child Care",
        "SNAP",
        "LIHEAP",
        "Child Support",
        "ACA",
    }
)


class EquifaxAdapterConfig(AppConfig):
    """Build process-local Equifax client and resilience state at startup."""

    name = "equifax_instant_client_insights_adapter"

    @override
    def ready(self) -> None:
        declaration = settings.ADAPTERS[self.name]
        configuration = declaration["config"]
        if not isinstance(configuration, Mapping):
            raise ImproperlyConfigured("Equifax adapter config must be a mapping.")

        environment = _required_text(configuration, "environment")
        if environment not in _HOSTS:
            raise ImproperlyConfigured("Equifax environment must be sandbox, test or production.")
        root_url = f"https://{_HOSTS[environment]}"
        programs = configuration.get("programs")
        if (
            not isinstance(programs, list)
            or not programs
            or not all(isinstance(code, str) and code in _PROGRAM_CODES for code in programs)
        ):
            raise ImproperlyConfigured("Equifax programs must contain documented program codes.")
        organization_id = _required_text(configuration, "organization_id")

        # TODO: Confirm whether to retry Equifax lookup timeouts.
        #       Currently defaulting to retrying timeouts. However, if each timeout actually
        #       completes later on, this could result in duplicate charges for requests that the
        #       API is not able to wait for.
        #       For now, it seems reasonable that a timeout is rare and warrants a retry, since the
        #       Equifax API should be significantly faster than reasonable timeout settings.
        try:
            self.resilience = Resilience.from_declaration(self.name, declaration)
        except ValueError:
            raise ImproperlyConfigured(
                "Equifax retry or circuit-breaker settings are invalid."
            ) from None

        client = EquifaxClient(
            token_url=f"{root_url}/v1/oauth/token",
            eligibility_url=f"{root_url}/business/instantclientinsights/v3/eligibility",
            client_id=_required_text(configuration, "client_id"),
            client_secret=_required_text(configuration, "client_secret"),
            token_timeout_seconds=_timeout(configuration, "token_timeout_seconds"),
            lookup_timeout_seconds=_timeout(configuration, "lookup_timeout_seconds"),
        )
        self.adapter = EquifaxAdapter(
            client,
            organization_id=organization_id,
            programs=cast("list[str]", programs),
            environment=environment,
        )


def _required_text(configuration: Mapping[str, object], key: str) -> str:
    value = configuration.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ImproperlyConfigured(f"Equifax {key} must be configured.")
    return value


def _timeout(configuration: Mapping[str, object], key: str) -> float:
    value = configuration.get(key)
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or not isfinite(value)
        or value <= 0
    ):
        raise ImproperlyConfigured(f"Equifax {key} must be a finite positive number.")
    return value
