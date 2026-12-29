from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.db.models import Sum
from django.utils import timezone

from core.models import (
    CapacityAlertConfig,
    ClusterDailyCapacity,
    NodeSnapshot,
    Resource,
    ResourceSpecChange,
    StorageSnapshot,
)
from notifications.service import (
    get_or_create_notification_config,
    send_email_notification,
    send_webhook_notification,
)

logger = logging.getLogger(__name__)

DISK_CONFIG_KEYS = ("scsi0", "virtio0", "sata0", "ide0", "rootfs", "efidisk0")


def get_or_create_capacity_alert_config() -> CapacityAlertConfig:
    cfg, _ = CapacityAlertConfig.objects.get_or_create(pk=1)
    return cfg


def _fmt_gb(num_bytes: int) -> str:
    return f"{(num_bytes or 0) / (1024 ** 3):.1f} GB"


def extract_primary_storage(config_dict: dict[str, Any] | None) -> str:
    if not config_dict:
        return ""
    for key in DISK_CONFIG_KEYS:
        val = config_dict.get(key)
        if isinstance(val, str) and ":" in val:
            return val.split(":", 1)[0].strip()
    for key, val in config_dict.items():
        if key.startswith(("scsi", "virtio", "sata", "ide", "mp")) and isinstance(val, str) and ":" in val:
            return val.split(":", 1)[0].strip()
    return ""


def collect_nodes_and_storages(
    client: Any,
    now: datetime,
) -> tuple[dict[str, NodeSnapshot], dict[tuple[str, str], StorageSnapshot]]:
    node_map: dict[str, NodeSnapshot] = {}
    storage_map: dict[tuple[str, str], StorageSnapshot] = {}

    if hasattr(client, "get_nodes"):
        try:
            for n in client.get_nodes() or []:
                node_name = str(n.get("node") or "").strip()
                if not node_name:
                    continue
                snap = NodeSnapshot.objects.create(
                    node=node_name,
                    status=str(n.get("status") or "unknown"),
                    maxcpu=int(n.get("maxcpu") or 0),
                    maxmem=int(n.get("maxmem") or 0),
                    used_cpu_pct=round(float(n.get("cpu") or 0.0) * 100.0, 2),
                    used_mem=int(n.get("mem") or 0),
                    collected_at=now,
                )
                node_map[node_name] = snap
        except Exception as exc:
            logger.warning("Failed to collect node snapshots: %s", exc)

    if hasattr(client, "get_cluster_storages"):
        try:
            for s in client.get_cluster_storages() or []:
                node_name = str(s.get("node") or "").strip()
                st_name = str(s.get("storage") or "").strip()
                if not st_name:
                    continue
                snap = StorageSnapshot.objects.create(
                    node=node_name,
                    storage=st_name,
                    plugintype=str(s.get("plugintype") or ""),
                    shared=bool(s.get("shared")),
                    maxdisk=int(s.get("maxdisk") or 0),
                    used_disk=int(s.get("disk") or 0),
                    collected_at=now,
                )
                storage_map[(node_name, st_name)] = snap
        except Exception as exc:
            logger.warning("Failed to collect storage snapshots: %s", exc)

    return node_map, storage_map


def evaluate_spec_change_and_alert(
    resource: Resource,
    change_type: str,
    actor: str,
    old_specs: tuple[int, int, int],
    new_specs: tuple[int, int, int],
    storage_name: str,
    node_map: dict[str, NodeSnapshot],
    storage_map: dict[tuple[str, str], StorageSnapshot],
    now: datetime,
    is_initial_inventory: bool = False,
) -> ResourceSpecChange:
    old_cpu, old_mem, old_disk = old_specs
    new_cpu, new_mem, new_disk = new_specs

    cfg = get_or_create_capacity_alert_config()
    breaches: list[str] = []

    if cfg.enabled and not is_initial_inventory and not resource.is_template:
        node_snap = node_map.get(resource.node)
        if node_snap is None:
            node_snap = NodeSnapshot.objects.filter(node=resource.node).first()

        if node_snap and node_snap.maxcpu > 0:
            cpu_pct = (new_cpu / node_snap.maxcpu) * 100.0
            if cpu_pct > cfg.max_node_cpu_pct:
                breaches.append(
                    f"CPU: {new_cpu}/{node_snap.maxcpu} vCPU ({cpu_pct:.1f}% > limite {cfg.max_node_cpu_pct:.0f}% do node {resource.node})"
                )

        if node_snap and node_snap.maxmem > 0:
            ram_pct = (new_mem / node_snap.maxmem) * 100.0
            if ram_pct > cfg.max_node_ram_pct:
                breaches.append(
                    f"RAM: {_fmt_gb(new_mem)}/{_fmt_gb(node_snap.maxmem)} ({ram_pct:.1f}% > limite {cfg.max_node_ram_pct:.0f}% do node {resource.node})"
                )

        st_snap = storage_map.get((resource.node, storage_name)) if storage_name else None
        if st_snap is None and storage_name:
            st_snap = StorageSnapshot.objects.filter(storage=storage_name).first()
        if st_snap and st_snap.maxdisk > 0:
            disk_pct = (new_disk / st_snap.maxdisk) * 100.0
            if disk_pct > cfg.max_storage_pct:
                breaches.append(
                    f"Storage '{storage_name}': {_fmt_gb(new_disk)}/{_fmt_gb(st_snap.maxdisk)} ({disk_pct:.1f}% > limite {cfg.max_storage_pct:.0f}%)"
                )

    alert_triggered = bool(breaches)
    alert_details = "; ".join(breaches)

    record = ResourceSpecChange.objects.create(
        resource=resource,
        vmid=resource.vmid,
        resource_name=resource.name or resource.proxmox_id,
        node=resource.node,
        storage_name=storage_name,
        change_type=change_type,
        actor=actor or "desconhecido",
        old_maxcpu=old_cpu,
        new_maxcpu=new_cpu,
        old_maxmem=old_mem,
        new_maxmem=new_mem,
        old_maxdisk=old_disk,
        new_maxdisk=new_disk,
        alert_triggered=alert_triggered,
        alert_details=alert_details,
        collected_at=now,
    )

    if alert_triggered:
        _dispatch_overallocation_alert(record, breaches)

    return record


def _dispatch_overallocation_alert(record: ResourceSpecChange, breaches: list[str]) -> None:
    notif_cfg = get_or_create_notification_config()
    if record.change_type == ResourceSpecChange.ChangeType.CREATED:
        diff_summary = (
            f"Recursos aplicados: {record.new_maxcpu} vCPU, "
            f"{_fmt_gb(record.new_maxmem)} RAM, {_fmt_gb(record.new_maxdisk)} Disco"
        )
        action_verb = "criado"
    else:
        diff_summary = (
            f"Antes -> Depois: "
            f"vCPU {record.old_maxcpu} -> {record.new_maxcpu} | "
            f"RAM {_fmt_gb(record.old_maxmem)} -> {_fmt_gb(record.new_maxmem)} | "
            f"Disco {_fmt_gb(record.old_maxdisk)} -> {_fmt_gb(record.new_maxdisk)}"
        )
        action_verb = "modificado"

    subject = f"[pmx-resources-saver] Alerta de superalocação: VM/LXC {record.vmid} ({record.resource_name})"
    body = (
        f"O recurso VM/LXC {record.vmid} ({record.resource_name}) no node {record.node} "
        f"foi {action_verb} por {record.actor} excedendo os limites configurados.\n\n"
        f"{diff_summary}\n"
        f"Limites excedidos:\n- " + "\n- ".join(breaches)
    )

    recipients = [r.strip() for r in notif_cfg.default_recipients.split(",") if r.strip()]
    send_email_notification(
        config=notif_cfg,
        recipients=recipients,
        subject=subject,
        body=body,
        notification_type="overallocation_alert",
        resource=record.resource,
    )
    if notif_cfg.webhook_enabled and notif_cfg.webhook_url:
        send_webhook_notification(
            config=notif_cfg,
            event="overallocation_alert",
            payload={
                "title": subject,
                "message": diff_summary,
                "VM/LXC": f"{record.vmid} ({record.resource_name})",
                "Node": record.node,
                "Autor": record.actor,
                "Ação": action_verb,
                "Limites excedidos": " | ".join(breaches),
            },
            resource=record.resource,
        )


def update_daily_capacity(now: datetime | None = None) -> None:
    now = now or timezone.now()
    today = timezone.localdate(now)
    active = Resource.objects.filter(present_in_cluster=True, is_template=False)

    # Cluster aggregate
    totals = active.aggregate(
        vcpu=Sum("maxcpu"),
        ram=Sum("maxmem"),
        disk=Sum("maxdisk"),
    )
    ClusterDailyCapacity.objects.update_or_create(
        date=today,
        node="__cluster__",
        defaults={
            "total_vcpu": int(totals["vcpu"] or 0),
            "total_ram_bytes": int(totals["ram"] or 0),
            "total_disk_bytes": int(totals["disk"] or 0),
            "resource_count": active.count(),
        },
    )

    # Per-node aggregates
    nodes = active.values_list("node", flat=True).distinct()
    for node_name in nodes:
        if not node_name:
            continue
        n_qs = active.filter(node=node_name)
        n_tot = n_qs.aggregate(vcpu=Sum("maxcpu"), ram=Sum("maxmem"), disk=Sum("maxdisk"))
        ClusterDailyCapacity.objects.update_or_create(
            date=today,
            node=node_name,
            defaults={
                "total_vcpu": int(n_tot["vcpu"] or 0),
                "total_ram_bytes": int(n_tot["ram"] or 0),
                "total_disk_bytes": int(n_tot["disk"] or 0),
                "resource_count": n_qs.count(),
            },
        )


def get_growth_series(days: int = 30, node: str = "__cluster__") -> list[dict[str, Any]]:
    since = timezone.localdate() - timedelta(days=max(1, int(days)))
    qs = ClusterDailyCapacity.objects.filter(node=node, date__gte=since).order_by("date")
    return [
        {
            "date": row.date.strftime("%Y-%m-%d"),
            "vcpu": row.total_vcpu,
            "ram_gb": round(row.total_ram_bytes / (1024 ** 3), 1),
            "disk_gb": round(row.total_disk_bytes / (1024 ** 3), 1),
            "count": row.resource_count,
        }
        for row in qs
    ]
