"""Mount the Equifax API for isolated endpoint tests."""

from django.urls import include, path

urlpatterns = [path("api/", include("equifax_instant_client_insights_adapter.urls"))]
