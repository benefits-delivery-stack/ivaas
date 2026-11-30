"""Expose the host and example-adapter APIs for verification contract tests."""

from django.urls import include, path

from income_verification.api import api

urlpatterns = [
    path("api/", api.urls),
    path("api/", include("example_adapter.urls")),
]
