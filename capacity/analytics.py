from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db.models import Avg, Count, Max, Min
from django.utils import timezone

from core.models import GlobalRule, Resource, ResourceMetricSnapshot


@dataclass
class StandbyStatus:
    resource: Resource
    in_standby: bool
    avg_cpu_pct: float
    avg_mem_pct: float
    samples: int
    hours_observed: float
    guest_agent_warning: bool
    reason: str


def _latest_metrics_by_resource() -> dict[int, ResourceMetricSnapshot]:
    latest: dict[int, ResourceMetricSnapshot] = {}
    # Order newest first; keep first per resource_id
    for snap in ResourceMetricSnapshot.objects.order_by("-collected_at")[:5000]:
        if snap.resource_id not in latest:
            latest[snap.resource_id] = snap
    return latest


def get_top_consumers(group_by: str = "node") -> list[dict[str, Any]]:
    """Aggregate resource allocation and live usage grouped by node, owner, or tags."""
    mode = group_by if group_by in ("node", "owner", "tags") else "node"
    latest_metrics = _latest_metrics_by_resource()
    resources = list(
        Resource.objects.filter(present_in_cluster=True, is_template=False).order_by("vmid")
    )

    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for r in resources:
        snap = latest_metrics.get(r.id)
        cpu_pct = round(snap.cpu_pct, 1) if snap else 0.0
        mem_used_gb = round((snap.mem_used or 0) / (1024 ** 3), 2) if snap else 0.0
        mem_alloc_gb = round((r.maxmem or 0) / (1024 ** 3), 2)
        disk_alloc_gb = round((r.maxdisk or 0) / (1024 ** 3), 1)
        mem_eff_pct = round((mem_used_gb / mem_alloc_gb) * 100.0, 1) if mem_alloc_gb > 0 else 0.0
        # QEMU without guest agent often reports mem_used very close to maxmem while CPU is near 0
        guest_agent_warning = (
            r.resource_type == Resource.ResourceType.QEMU
            and r.status == Resource.Status.RUNNING
            and mem_eff_pct >= 92.0
            and cpu_pct < 3.0
        )

        item = {
            "resource": r,
            "vmid": r.vmid,
            "name": r.name or r.proxmox_id,
            "type_label": "VM" if r.resource_type == Resource.ResourceType.QEMU else "Container",
            "node": r.node,
            "owner": r.owner or "desconhecido",
            "tags": r.tags or "",
            "status": r.status,
            "maxcpu": r.maxcpu,
            "cpu_pct": cpu_pct,
            "mem_used_gb": mem_used_gb,
            "mem_alloc_gb": mem_alloc_gb,
            "mem_eff_pct": mem_eff_pct,
            "disk_alloc_gb": disk_alloc_gb,
            "guest_agent_warning": guest_agent_warning,
        }

        if mode == "node":
            keys = [r.node or "sem-node"]
        elif mode == "owner":
            keys = [r.owner or "desconhecido"]
        else:
            raw_tags = [t.strip() for t in (r.tags or "").replace(",", ";").split(";") if t.strip()]
            keys = raw_tags if raw_tags else ["sem-tag"]

        for k in keys:
            buckets[k].append(item)

    groups: list[dict[str, Any]] = []
    for key, items in buckets.items():
        # Sort resources inside group by allocated RAM + CPU usage descending
        items_sorted = sorted(items, key=lambda x: (x["status"] == "running", x["mem_alloc_gb"], x["maxcpu"], x["cpu_pct"]), reverse=True)
        total_vcpu = sum(x["maxcpu"] for x in items_sorted)
        total_ram_alloc = round(sum(x["mem_alloc_gb"] for x in items_sorted), 1)
        total_ram_used = round(sum(x["mem_used_gb"] for x in items_sorted), 1)
        total_disk = round(sum(x["disk_alloc_gb"] for x in items_sorted), 1)
        running_items = [x for x in items_sorted if x["status"] == "running"]
        avg_cpu = round(sum(x["cpu_pct"] for x in running_items) / len(running_items), 1) if running_items else 0.0
        eff_ram_pct = round((total_ram_used / total_ram_alloc) * 100.0, 1) if total_ram_alloc > 0 else 0.0
        groups.append(
            {
                "group_key": key,
                "count": len(items_sorted),
                "running_count": len(running_items),
                "total_vcpu": total_vcpu,
                "total_ram_alloc_gb": total_ram_alloc,
                "total_ram_used_gb": total_ram_used,
                "eff_ram_pct": eff_ram_pct,
                "total_disk_gb": total_disk,
                "avg_cpu_pct": avg_cpu,
                "items": items_sorted,
            }
        )

    groups.sort(key=lambda g: (g["total_ram_alloc_gb"], g["total_vcpu"]), reverse=True)
    return groups


def evaluate_standby_resources(
    rule: GlobalRule,
    now: datetime | None = None,
) -> dict[int, StandbyStatus]:
    """Identify running resources whose average CPU stayed below threshold for >= min_hours."""
    now = now or timezone.now()
    min_hours = max(1, int(rule.standby_min_hours or 24))
    threshold_pct = float(rule.standby_cpu_threshold_pct or 5.0)
    since = now - timedelta(hours=min_hours)

    running_resources = list(
        Resource.objects.filter(
            present_in_cluster=True,
            is_template=False,
            status=Resource.Status.RUNNING,
        ).order_by("vmid")
    )
    if not running_resources:
        return {}

    agg_rows = (
        ResourceMetricSnapshot.objects.filter(
            resource_id__in=[r.id for r in running_resources],
            status=Resource.Status.RUNNING,
            collected_at__gte=since,
        )
        .values("resource_id")
        .annotate(
            avg_cpu=Avg("cpu_pct"),
            avg_mem=Avg("mem_used"),
            samples=Count("id"),
            first_ts=Min("collected_at"),
            last_ts=Max("collected_at"),
        )
    )
    agg_map = {row["resource_id"]: row for row in agg_rows}

    results: dict[int, StandbyStatus] = {}
    for r in running_resources:
        stats = agg_map.get(r.id)
        if not stats or stats["samples"] == 0:
            results[r.id] = StandbyStatus(
                resource=r,
                in_standby=False,
                avg_cpu_pct=0.0,
                avg_mem_pct=0.0,
                samples=0,
                hours_observed=0.0,
                guest_agent_warning=False,
                reason="Sem amostras de métricas suficientes",
            )
            continue

        avg_cpu = round(float(stats["avg_cpu"] or 0.0), 2)
        avg_mem_bytes = float(stats["avg_mem"] or 0.0)
        avg_mem_pct = round((avg_mem_bytes / r.maxmem) * 100.0, 1) if r.maxmem > 0 else 0.0
        span_hours = (stats["last_ts"] - stats["first_ts"]).total_seconds() / 3600.0
        # Also allow uptime_sec >= min_hours when at least 2 samples exist across the window
        uptime_hours = (r.uptime_sec or 0) / 3600.0
        enough_history = (span_hours >= (min_hours * 0.8)) or (
            uptime_hours >= min_hours and stats["samples"] >= 2 and span_hours >= min(1.0, min_hours * 0.5)
        )
        in_standby = bool(enough_history and avg_cpu < threshold_pct)
        ga_warn = r.resource_type == Resource.ResourceType.QEMU and avg_mem_pct >= 92.0 and avg_cpu < 3.0

        if in_standby:
            reason = (
                f"standby: CPU média de {avg_cpu:.1f}% (< {threshold_pct:.1f}%) "
                f"por {max(span_hours, uptime_hours):.1f}h (mín. {min_hours}h)"
            )
        elif not enough_history:
            reason = f"Coletando histórico ({span_hours:.1f}h/{min_hours}h, CPU média {avg_cpu:.1f}%)"
        else:
            reason = f"Ativa: CPU média de {avg_cpu:.1f}% (limite standby {threshold_pct:.1f}%)"

        results[r.id] = StandbyStatus(
            resource=r,
            in_standby=in_standby,
            avg_cpu_pct=avg_cpu,
            avg_mem_pct=avg_mem_pct,
            samples=int(stats["samples"]),
            hours_observed=round(max(span_hours, 0.0), 1),
            guest_agent_warning=ga_warn,
            reason=reason,
        )

    return results
