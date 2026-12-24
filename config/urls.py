from django.contrib import admin
from django.urls import include, path

from core.metrics import metrics_view

urlpatterns = [
    path("admin/", admin.site.urls),
    path("i18n/", include("django.conf.urls.i18n")),
    path("metrics", metrics_view, name="prometheus-metrics"),
    path("api/", include("api.urls")),
    path("", include("web.urls")),
]
