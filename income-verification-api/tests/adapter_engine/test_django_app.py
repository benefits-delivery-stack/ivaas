from collections.abc import Iterator
from types import ModuleType

import pytest
from django.apps import apps
from django.test import override_settings
from django.urls import get_resolver
from django.urls.resolvers import URLResolver

from adapter_engine.registry import registry

EXAMPLE_ADAPTER = {
    "example_adapter": {
        "class": "example_adapter.ExampleAdapter",
        "enabled": True,
        "retry_policy": None,
        "circuit_breaker": None,
    }
}


@pytest.fixture
def example_adapter_app() -> Iterator[None]:
    with (
        override_settings(
            ADAPTERS=EXAMPLE_ADAPTER,
            ROOT_URLCONF="tests.adapter_engine.urls",
        ),
        override_settings(
            INSTALLED_APPS=["income_verification", "adapter_engine", "example_adapter"]
        ),
    ):
        registry.refresh_from_settings()
        yield


def test_example_adapter_uses_django_and_legacy_registries(example_adapter_app: None) -> None:
    assert apps.get_app_config("example_adapter").name == "example_adapter"
    assert registry.get_adapter("example_adapter").adapter.source_id == "EXAMPLE_1_0"
    [adapter_urls] = get_resolver().url_patterns
    assert isinstance(adapter_urls, URLResolver)
    urlconf_module = adapter_urls.urlconf_module
    assert isinstance(urlconf_module, ModuleType)
    assert urlconf_module.__name__ == "example_adapter.urls"
