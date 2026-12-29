from __future__ import annotations

from datetime import timedelta

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from capacity.analytics import evaluate_standby_resources, get_top_consumers
from capacity.service import get_growth_series
from core.backup import export_backup_str
from core.models import (
    ActionLog,
    AuditLog,
    GlobalRule,
    Resource,
    ResourceRuleOverride,
    ResourceSpecChange,
    ScheduledDeletion,
    TemporaryHold,
    WhitelistEntry,
)
from proxmox.client import ProxmoxAPIError
from proxmox.collector import build_client_from_settings, run_collection
from proxmox.config_service import get_or_create_proxmox_config, test_proxmox_connection
from rules.engine import evaluate_all_resources, get_or_create_global_rule
from rules.executor import execute_rule_cycle
from rules.whitelist_io import export_whitelist_data, import_whitelist_data

from .permissions import IsAdminOrReadOnly, IsAdminRole, IsOperatorOrAdmin, IsOperatorOrReadOnly
from .serializers import (
    ActionLogSerializer,
    AuditLogSerializer,
    GlobalRuleSerializer,
    ResourceRuleOverrideSerializer,
    ResourceSerializer,
    TemporaryHoldSerializer,
    WhitelistEntrySerializer,
)


def _client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


class DashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rule = get_or_create_global_rule()
        evals = evaluate_all_resources(rule=rule)
        qs = Resource.objects.filter(present_in_cluster=True)
        eligible = [ev for ev in evals if ev.eligible]
        upcoming = [ev for ev in evals if ev.notify_due]
        return Response(
            {
                "total": qs.count(),
                "running": qs.filter(status=Resource.Status.RUNNING).count(),
                "stopped": qs.filter(status=Resource.Status.STOPPED).count(),
                "paused": qs.filter(status=Resource.Status.PAUSED).count(),
                "templates": qs.filter(is_template=True).count(),
                "eligible_count": len(eligible),
                "notify_due_count": len(upcoming),
                "dry_run": rule.dry_run,
                "eligible": [
                    {
                        "vmid": ev.resource.vmid,
                        "name": ev.resource.name,
                        "status": ev.resource.status,
                        "owner": ev.resource.owner,
                        "reason": ev.reason,
                    }
                    for ev in eligible[:25]
                ],
            }
        )


class ResourceListAPIView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ResourceSerializer

    def get_queryset(self):
        qs = Resource.objects.select_related("counter").filter(present_in_cluster=True)
        status_filter = self.request.query_params.get("status")
        type_filter = self.request.query_params.get("type")
        search = self.request.query_params.get("q")
        if status_filter:
            qs = qs.filter(status=status_filter)
        if type_filter:
            qs = qs.filter(resource_type=type_filter)
        if search:
            qs = qs.filter(name__icontains=search) | qs.filter(owner__icontains=search)
        return qs.order_by("vmid")


class ResourceDetailAPIView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsOperatorOrReadOnly]
    serializer_class = ResourceSerializer
    lookup_field = "vmid"
    queryset = Resource.objects.select_related("counter").all()

    def perform_update(self, serializer):
        instance = self.get_object()
        old_owner = instance.owner
        new_owner = serializer.validated_data.get("owner", old_owner)
        if new_owner != old_owner:
            serializer.save(owner_manual=True)
            AuditLog.objects.create(
                actor=self.request.user.username,
                action="update_owner",
                entity=instance.proxmox_id,
                before_state={"owner": old_owner},
                after_state={"owner": new_owner, "owner_manual": True},
                ip_address=_client_ip(self.request),
            )
        else:
            serializer.save()


class ResourceActionAPIView(APIView):
    permission_classes = [IsOperatorOrAdmin]

    def post(self, request, vmid: int):
        resource = get_object_or_404(Resource, vmid=vmid)
        act = str(request.data.get("action") or "").strip().lower()
        now = timezone.now()

        if act == "hold":
            hours = int(request.data.get("hours") or 24)
            reason = str(request.data.get("reason") or "Hold manual via API").strip()
            hold = TemporaryHold.objects.create(
                resource=resource,
                until=now + timedelta(hours=max(1, hours)),
                reason=reason,
                created_by=request.user.username,
            )
            AuditLog.objects.create(
                actor=request.user.username,
                action="manual_hold",
                entity=resource.proxmox_id,
                after_state={"until": hold.until.isoformat(), "reason": reason},
                ip_address=_client_ip(request),
            )
            return Response({"status": "ok", "hold_id": hold.id, "until": hold.until.isoformat()})

        if act not in ("start", "shutdown", "stop"):
            return Response(
                {"detail": "Invalid action. Use: start, shutdown, stop, hold."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            client = build_client_from_settings()
            if act == "start":
                upid = client.start_resource(resource.node, resource.resource_type, resource.vmid)
            elif act == "shutdown":
                rule = get_or_create_global_rule()
                upid = client.shutdown_resource(
                    resource.node,
                    resource.resource_type,
                    resource.vmid,
                    timeout=rule.shutdown_timeout_sec,
                )
            else:
                upid = client.stop_resource(resource.node, resource.resource_type, resource.vmid)
        except ProxmoxAPIError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        ActionLog.objects.create(
            resource=resource,
            vmid=resource.vmid,
            action=act,
            actor=request.user.username,
            source=ActionLog.Source.MANUAL,
            reason=str(request.data.get("reason") or "Ação manual via API"),
            status="OK",
            upid=upid,
            timestamp=now,
        )
        AuditLog.objects.create(
            actor=request.user.username,
            action=f"manual_{act}",
            entity=resource.proxmox_id,
            after_state={"upid": upid},
            ip_address=_client_ip(request),
        )
        return Response({"status": "ok", "action": act, "upid": upid})


class GlobalRuleAPIView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAdminOrReadOnly]
    serializer_class = GlobalRuleSerializer

    def get_object(self) -> GlobalRule:
        return get_or_create_global_rule()

    def perform_update(self, serializer):
        before = GlobalRuleSerializer(self.get_object()).data
        instance = serializer.save()
        after = GlobalRuleSerializer(instance).data
        AuditLog.objects.create(
            actor=self.request.user.username,
            action="update_global_rule",
            entity="global_rule",
            before_state=before,
            after_state=after,
            ip_address=_client_ip(self.request),
        )


class WhitelistViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAdminOrReadOnly]
    serializer_class = WhitelistEntrySerializer
    queryset = WhitelistEntry.objects.all().order_by("vmid_start", "-expires_at")

    def perform_create(self, serializer):
        entry = serializer.save(created_by=self.request.user.username)
        AuditLog.objects.create(
            actor=self.request.user.username,
            action="create_whitelist",
            entity=f"whitelist:{entry.id}",
            after_state=WhitelistEntrySerializer(entry).data,
            ip_address=_client_ip(self.request),
        )

    def perform_destroy(self, instance):
        before = WhitelistEntrySerializer(instance).data
        entity = f"whitelist:{instance.id}"
        instance.delete()
        AuditLog.objects.create(
            actor=self.request.user.username,
            action="delete_whitelist",
            entity=entity,
            before_state=before,
            ip_address=_client_ip(self.request),
        )

    @action(detail=False, methods=["get"], url_path="export")
    def export_entries(self, request):
        fmt = request.query_params.get("format", "yaml")
        payload = export_whitelist_data(fmt=fmt)
        content_type = "application/json" if fmt.lower() == "json" else "application/x-yaml"
        return HttpResponse(payload, content_type=content_type)

    @action(detail=False, methods=["post"], url_path="import", permission_classes=[IsAdminRole])
    def import_entries(self, request):
        content = request.data.get("content", "")
        fmt = request.data.get("format", "auto")
        try:
            created = import_whitelist_data(content, fmt=fmt, created_by=request.user.username)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"created": len(created)}, status=status.HTTP_201_CREATED)


class OverrideViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAdminOrReadOnly]
    serializer_class = ResourceRuleOverrideSerializer
    queryset = ResourceRuleOverride.objects.select_related("resource").all().order_by("resource__vmid")

    def perform_create(self, serializer):
        obj = serializer.save(updated_by=self.request.user.username)
        AuditLog.objects.create(
            actor=self.request.user.username,
            action="create_override",
            entity=obj.resource.proxmox_id,
            after_state={"max_days_override": obj.max_days_override, "note": obj.note},
            ip_address=_client_ip(self.request),
        )


class HoldViewSet(viewsets.ModelViewSet):
    permission_classes = [IsOperatorOrReadOnly]
    serializer_class = TemporaryHoldSerializer
    queryset = TemporaryHold.objects.select_related("resource").all().order_by("-until")

    def perform_create(self, serializer):
        obj = serializer.save(created_by=self.request.user.username)
        AuditLog.objects.create(
            actor=self.request.user.username,
            action="create_hold",
            entity=obj.resource.proxmox_id,
            after_state={"until": obj.until.isoformat(), "reason": obj.reason},
            ip_address=_client_ip(self.request),
        )


class ActionLogListAPIView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ActionLogSerializer
    queryset = ActionLog.objects.all().order_by("-timestamp")[:200]


class AuditLogListAPIView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.all().order_by("-timestamp")[:200]


class CollectNowAPIView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        try:
            res = run_collection()
        except ProxmoxAPIError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(res.__dict__)


class RunRulesNowAPIView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        dry_run = bool(request.data.get("dry_run", True))
        force = bool(request.data.get("force", True))
        summary = execute_rule_cycle(dry_run=dry_run, force=force)
        return Response(summary.__dict__)


class BackupExportAPIView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        fmt = request.query_params.get("format", "json")
        data = export_backup_str(fmt=fmt)
        content_type = "application/x-yaml" if fmt.lower() in ("yaml", "yml") else "application/json"
        return HttpResponse(data, content_type=content_type)


class ProxmoxSettingsAPIView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        cfg = get_or_create_proxmox_config()
        return Response(
            {
                "host": cfg.host,
                "port": cfg.port,
                "token_id": cfg.token_id,
                "has_secret": bool(cfg.token_secret),
                "verify_ssl": cfg.verify_ssl,
                "timeout_sec": cfg.timeout_sec,
                "last_test_ok": cfg.last_test_ok,
                "last_test_at": cfg.last_test_at,
                "last_test_message": cfg.last_test_message,
            }
        )

    def patch(self, request):
        cfg = get_or_create_proxmox_config()
        if "host" in request.data:
            cfg.host = str(request.data["host"]).strip()
        if "port" in request.data:
            cfg.port = max(1, int(request.data["port"]))
        if "token_id" in request.data:
            cfg.token_id = str(request.data["token_id"]).strip()
        if request.data.get("token_secret"):
            cfg.token_secret = str(request.data["token_secret"]).strip()
        if "verify_ssl" in request.data:
            cfg.verify_ssl = bool(request.data["verify_ssl"])
        if "timeout_sec" in request.data:
            cfg.timeout_sec = max(2.0, float(request.data["timeout_sec"]))
        cfg.save()
        AuditLog.objects.create(
            actor=request.user.username,
            action="update_proxmox_config",
            entity="proxmox_config",
            after_state={"host": cfg.host, "port": cfg.port, "token_id": cfg.token_id},
            ip_address=_client_ip(request),
        )
        return self.get(request)


class ProxmoxTestConnectionAPIView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        res = test_proxmox_connection()
        return Response(
            {
                "ok": res.ok,
                "message": res.message,
                "version": res.version,
                "nodes_count": res.nodes_count,
                "nodes_online": res.nodes_online,
                "resources_count": res.resources_count,
            },
            status=status.HTTP_200_OK if res.ok else status.HTTP_502_BAD_GATEWAY,
        )


class CapacityGrowthAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            days = int(request.query_params.get("days", 30))
        except ValueError:
            days = 30
        node = request.query_params.get("node", "__cluster__").strip() or "__cluster__"
        return Response({"node": node, "days": days, "series": get_growth_series(days=days, node=node)})


class CapacityChangesAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = ResourceSpecChange.objects.all()
        if request.query_params.get("alerts_only") == "1":
            qs = qs.filter(alert_triggered=True)
        items = [
            {
                "id": ch.id,
                "vmid": ch.vmid,
                "resource_name": ch.resource_name,
                "node": ch.node,
                "change_type": ch.change_type,
                "actor": ch.actor,
                "old_maxcpu": ch.old_maxcpu,
                "new_maxcpu": ch.new_maxcpu,
                "old_maxmem": ch.old_maxmem,
                "new_maxmem": ch.new_maxmem,
                "old_maxdisk": ch.old_maxdisk,
                "new_maxdisk": ch.new_maxdisk,
                "alert_triggered": ch.alert_triggered,
                "alert_details": ch.alert_details,
                "collected_at": ch.collected_at.isoformat(),
            }
            for ch in qs[:100]
        ]
        return Response({"count": len(items), "results": items})


class ConsumptionAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        group_by = request.query_params.get("group_by", "node").strip().lower()
        groups = get_top_consumers(group_by=group_by)
        serialized = []
        for g in groups:
            serialized.append(
                {
                    **{k: v for k, v in g.items() if k != "items"},
                    "items": [{k: v for k, v in it.items() if k != "resource"} for it in g["items"]],
                }
            )
        return Response({"group_by": group_by, "groups": serialized})


class StandbyAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rule = get_or_create_global_rule()
        st_map = evaluate_standby_resources(rule=rule)
        items = [
            {
                "vmid": s.resource.vmid,
                "name": s.resource.name,
                "node": s.resource.node,
                "owner": s.resource.owner,
                "in_standby": s.in_standby,
                "avg_cpu_pct": s.avg_cpu_pct,
                "avg_mem_pct": s.avg_mem_pct,
                "samples": s.samples,
                "hours_observed": s.hours_observed,
                "guest_agent_warning": s.guest_agent_warning,
                "reason": s.reason,
            }
            for s in st_map.values()
        ]
        return Response({"count": len(items), "results": items})


class ScheduledDeletionListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = ScheduledDeletion.objects.all().order_by("scheduled_for")[:100]
        items = [
            {
                "id": d.id,
                "vmid": d.vmid,
                "resource_name": d.resource_name,
                "node": d.node,
                "owner": d.owner,
                "source": d.source,
                "status": d.status,
                "scheduled_for": d.scheduled_for.isoformat(),
                "reason": d.reason,
                "created_by": d.created_by,
            }
            for d in qs
        ]
        return Response({"count": len(items), "results": items})
