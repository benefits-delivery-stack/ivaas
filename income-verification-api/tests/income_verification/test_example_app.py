from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from example_adapter.apps import ExampleAdapterConfig


def test_ready_rejects_missing_configuration() -> None:
    module = ModuleType("example_adapter")
    module.__path__ = ["."]
    config = ExampleAdapterConfig("example_adapter", module)

    with (
        override_settings(ADAPTERS={"example_adapter": {"config": {"timeout_seconds": None}}}),
        pytest.raises(ImproperlyConfigured, match="missing configuration for: timeout_seconds"),
    ):
        config.ready()
