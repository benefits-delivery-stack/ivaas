"""Mount the versioned Equifax adapter API."""

from django.urls import path

from equifax_instant_client_insights_adapter.api import api

urlpatterns = [path("equifax-instant-client-insights/v1/", api.urls)]
