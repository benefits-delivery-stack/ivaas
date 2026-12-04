"""Configure the example income-verification app."""

from collections.abc import Mapping
from typing import override

from django.apps import AppConfig
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from ivaas_core.resilience import Resilience

from example_adapter import ExampleAdapter


class ExampleAdapterConfig(AppConfig):
    """Build the example adapter's offline startup state."""

    name = "example_adapter"

    @override
    def ready(self) -> None:
        declaration = settings.ADAPTERS[self.name]
        if not isinstance(declaration, Mapping):
            raise ImproperlyConfigured(f"{self.name!r} adapter settings must be a mapping")

        config = declaration.get("config")
        if config is None:
            config = {}
        if not isinstance(config, Mapping):
            raise ImproperlyConfigured(f"{self.name!r} adapter settings 'config' must be a mapping")

        missing = sorted(key for key, value in config.items() if value is None)
        if missing:
            raise ImproperlyConfigured(
                f"income source adapter {self.name!r} is enabled but missing configuration for: "
                f"{', '.join(missing)} (check the corresponding environment variables)"
            )

        try:
            self.adapter = ExampleAdapter(**config)
        except (TypeError, ValueError) as error:
            raise ImproperlyConfigured(
                f"income source adapter {self.name!r} rejected its configuration: {error}"
            ) from error

        try:
            self.resilience = Resilience.from_declaration(self.name, declaration)
        except ValueError as error:
            raise ImproperlyConfigured(str(error)) from error
