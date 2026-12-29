from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("whitelist", views.WhitelistViewSet, basename="whitelist")
router.register("overrides", views.OverrideViewSet, basename="overrides")
router.register("holds", views.HoldViewSet, basename="holds")

urlpatterns = [
    path("dashboard/", views.DashboardAPIView.as_view(), name="api-dashboard"),
    path("resources/", views.ResourceListAPIView.as_view(), name="api-resources"),
    path("resources/<int:vmid>/", views.ResourceDetailAPIView.as_view(), name="api-resource-detail"),
    path("resources/<int:vmid>/action/", views.ResourceActionAPIView.as_view(), name="api-resource-action"),
    path("rules/global/", views.GlobalRuleAPIView.as_view(), name="api-rules-global"),
    path("rules/run/", views.RunRulesNowAPIView.as_view(), name="api-rules-run"),
    path("collect/", views.CollectNowAPIView.as_view(), name="api-collect"),
    path("backup/export/", views.BackupExportAPIView.as_view(), name="api-backup-export"),
    path("settings/proxmox/", views.ProxmoxSettingsAPIView.as_view(), name="api-settings-proxmox"),
    path("settings/proxmox/test/", views.ProxmoxTestConnectionAPIView.as_view(), name="api-settings-proxmox-test"),
    path("actions/", views.ActionLogListAPIView.as_view(), name="api-actions"),
    path("audit/", views.AuditLogListAPIView.as_view(), name="api-audit"),
    path("capacity/growth/", views.CapacityGrowthAPIView.as_view(), name="api-capacity-growth"),
    path("capacity/changes/", views.CapacityChangesAPIView.as_view(), name="api-capacity-changes"),
    path("consumption/", views.ConsumptionAPIView.as_view(), name="api-consumption"),
    path("standby/", views.StandbyAPIView.as_view(), name="api-standby"),
    path("deletions/", views.ScheduledDeletionListAPIView.as_view(), name="api-deletions"),
    path("", include(router.urls)),
]
