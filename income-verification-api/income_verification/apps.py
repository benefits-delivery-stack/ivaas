from django.apps import AppConfig


class IncomeVerificationConfig(AppConfig):
    name = "income_verification"

    def ready(self) -> None:
        """Register host checks and validate authentication configuration.

        Django invokes ready() after the app registry is populated. Building the cached
        authentication object here makes invalid configuration fail at startup while avoiding
        network access; JWKS retrieval remains lazy until the first authenticated request.
        """
        from django.core import checks
        from ivaas_core.api import get_api_authentication

        from income_verification.checks import unreferenced_adapter_wheels

        checks.register(unreferenced_adapter_wheels)
        get_api_authentication()
