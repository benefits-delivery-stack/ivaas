from collections.abc import Iterator

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.test import override_settings

from tests.income_verification.security.authentication_test_support import public_jwk


@pytest.fixture
def example_adapter_api() -> Iterator[None]:
    """Install only the public example adapter and expose its API."""
    installed_apps = [app for app in settings.INSTALLED_APPS if app not in settings.ADAPTERS]
    with (
        override_settings(
            ROOT_URLCONF="tests.income_verification.urls",
            ADAPTERS={
                "example_adapter": {
                    "enabled": True,
                    "config": {"timeout_seconds": 5},
                    "retry_policy": None,
                    "circuit_breaker": None,
                }
            },
        ),
        override_settings(INSTALLED_APPS=[*installed_apps, "example_adapter"]),
    ):
        yield


@pytest.fixture
def rsa_keys() -> tuple[rsa.RSAPrivateKey, jwt.PyJWK]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signing_key = jwt.PyJWK.from_dict(public_jwk(private_key))
    return private_key, signing_key
