"""Route requests to the example adapter API."""

from django.urls import path

from example_adapter.api import api

urlpatterns = [path("example/v1/", api.urls)]
