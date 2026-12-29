from django.contrib import admin

from .models import (
    ActionLog,
    AuditLog,
    AuthProviderConfig,
    CapacityAlertConfig,
    ClusterDailyCapacity,
    CollectorState,
    Counter,
    ExtensionToken,
    GlobalRule,
    NodeSnapshot,
    NotificationConfig,
    NotificationLog,
    ProxmoxConfig,
    ReportSchedule,
    Resource,
    ResourceMetricSnapshot,
    ResourceRuleOverride,
    ResourceSpecChange,
    ScheduledDeletion,
    StatusSnapshot,
    StorageSnapshot,
    TemporaryHold,
    UserMFA,
    WhitelistEntry,
)


@admin.register(Resource)
class ResourceAdmin(admin.ModelAdmin):
    list_display = (
        "vmid",
        "name",
        "resource_type",
        "node",
        "status",
        "owner",
        "changed_by",
        "uptime_sec",
        "downtime_sec",
        "is_template",
        "present_in_cluster",
    )
    list_filter = ("resource_type", "status", "node", "is_template", "present_in_cluster")
    search_fields = ("vmid", "name", "owner", "changed_by")


@admin.register(Counter)
class CounterAdmin(admin.ModelAdmin):
    list_display = ("resource", "count_start", "count_pause", "count_shutdown", "count_stop", "updated_at")


@admin.register(StatusSnapshot)
class StatusSnapshotAdmin(admin.ModelAdmin):
    list_display = ("resource", "status", "uptime_sec", "downtime_sec", "granularity", "collected_at")
    list_filter = ("status", "granularity")


@admin.register(ActionLog)
class ActionLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "vmid", "action", "actor", "tokenid", "is_service_token", "source", "status")
    list_filter = ("action", "source", "is_service_token")
    search_fields = ("vmid", "actor", "upid")


admin.site.register(GlobalRule)
admin.site.register(ResourceRuleOverride)
admin.site.register(WhitelistEntry)
admin.site.register(TemporaryHold)
admin.site.register(AuditLog)
admin.site.register(CollectorState)
admin.site.register(ReportSchedule)
admin.site.register(NotificationConfig)
admin.site.register(NotificationLog)
admin.site.register(ProxmoxConfig)
admin.site.register(AuthProviderConfig)
admin.site.register(UserMFA)
admin.site.register(NodeSnapshot)
admin.site.register(StorageSnapshot)
admin.site.register(ResourceMetricSnapshot)
admin.site.register(ResourceSpecChange)
admin.site.register(ClusterDailyCapacity)
admin.site.register(CapacityAlertConfig)
admin.site.register(ScheduledDeletion)
admin.site.register(ExtensionToken)
