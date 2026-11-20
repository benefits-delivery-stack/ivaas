from django.urls import include, path

urlpatterns = [path("api/", include("example_adapter.urls"))]
