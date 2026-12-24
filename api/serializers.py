from rest_framework import serializers

from core.models import (
    ActionLog,
    AuditLog,
    Counter,
    GlobalRule,
    Resource,
    ResourceRuleOverride,
    TemporaryHold,
    WhitelistEntry,
)


class CounterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Counter
        fields = ("count_start", "count_pause", "count_shutdown", "count_stop", "updated_at")


class ResourceSerializer(serializers.ModelSerializer):
    counter = CounterSerializer(read_only=True)

    class Meta:
        model = Resource
        fields = (
            "id",
            "vmid",
            "proxmox_id",
            "resource_type",
            "node",
            "name",
            "tags",
            "is_template",
            "owner",
            "owner_manual",
            "changed_by",
            "last_action",
            "last_action_at",
            "status",
            "uptime_sec",
            "downtime_sec",
            "born_at",
            "maxcpu",
            "maxmem",
            "maxdisk",
            "present_in_cluster",
            "last_seen_at",
            "counter",
        )
        read_only_fields = (
            "id",
            "vmid",
            "proxmox_id",
            "resource_type",
            "node",
            "name",
            "tags",
            "is_template",
            "owner_manual",
            "changed_by",
            "last_action",
            "last_action_at",
            "status",
            "uptime_sec",
            "downtime_sec",
            "born_at",
            "maxcpu",
            "maxmem",
            "maxdisk",
            "present_in_cluster",
            "last_seen_at",
            "counter",
        )


class GlobalRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = GlobalRule
        fields = (
            "id",
            "default_max_days",
            "schedule_mode",
            "schedule_time",
            "checks_per_day",
            "window_start",
            "window_end",
            "collector_interval_min",
            "shutdown_timeout_sec",
            "notify_before_hours",
            "retry_max_attempts",
            "retry_interval_min",
            "dry_run",
            "updated_at",
        )
        read_only_fields = ("id", "updated_at")


class ResourceRuleOverrideSerializer(serializers.ModelSerializer):
    vmid = serializers.IntegerField(source="resource.vmid", read_only=True)

    class Meta:
        model = ResourceRuleOverride
        fields = ("id", "resource", "vmid", "max_days_override", "note", "updated_by", "updated_at")
        read_only_fields = ("id", "vmid", "updated_by", "updated_at")


class WhitelistEntrySerializer(serializers.ModelSerializer):
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = WhitelistEntry
        fields = (
            "id",
            "scope",
            "vmid_start",
            "vmid_end",
            "justification",
            "expires_at",
            "created_by",
            "created_at",
            "is_active",
        )
        read_only_fields = ("id", "created_by", "created_at", "is_active")

    def get_is_active(self, obj: WhitelistEntry) -> bool:
        return obj.is_active()


class TemporaryHoldSerializer(serializers.ModelSerializer):
    vmid = serializers.IntegerField(source="resource.vmid", read_only=True)
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = TemporaryHold
        fields = ("id", "resource", "vmid", "until", "reason", "created_by", "created_at", "is_active")
        read_only_fields = ("id", "vmid", "created_by", "created_at", "is_active")

    def get_is_active(self, obj: TemporaryHold) -> bool:
        return obj.is_active()


class ActionLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = ActionLog
        fields = (
            "id",
            "vmid",
            "action",
            "actor",
            "tokenid",
            "is_service_token",
            "source",
            "reason",
            "status",
            "upid",
            "timestamp",
        )


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ("id", "actor", "action", "entity", "before_state", "after_state", "ip_address", "timestamp")
