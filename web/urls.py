from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("", RedirectView.as_view(url="/dashboard/", permanent=False)),
    path("login/", views.login_view, name="login"),
    path("login/mfa/", views.mfa_verify_view, name="mfa-verify"),
    path("mfa/setup/", views.mfa_setup_view, name="mfa-setup"),
    path("logout/", views.logout_view, name="logout"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("resources/", views.resources_view, name="resources"),
    path("capacity/", views.capacity_view, name="capacity"),
    path("consumption/", views.consumption_view, name="consumption"),
    path("rules/", views.rules_view, name="rules"),
    path("deletions/", views.deletions_view, name="deletions"),
    path("extend/<str:token>/", views.extend_deletion_view, name="extend-deletion"),
    path("whitelist/", views.whitelist_view, name="whitelist"),
    path("whitelist/export/", views.whitelist_export_view, name="whitelist-export"),
    path("overrides/", views.overrides_view, name="overrides"),
    path("holds/", views.holds_view, name="holds"),
    path("reports/", views.reports_view, name="reports"),
    path("reports/download/", views.report_download_view, name="report-download"),
    path("users/", views.users_view, name="users"),
    path("settings/", views.settings_view, name="settings"),
    path("audit/", views.audit_view, name="audit"),
    path("audit/export/", views.audit_export_view, name="audit-export"),
    path("help/", views.help_view, name="help"),
]
