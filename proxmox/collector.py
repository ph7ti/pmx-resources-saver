from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import (
    ActionLog,
    CollectorState,
    Counter,
    Resource,
    ResourceMetricSnapshot,
    ResourceSpecChange,
    StatusSnapshot,
)
from capacity.service import (
    collect_nodes_and_storages,
    evaluate_spec_change_and_alert,
    extract_primary_storage,
    update_daily_capacity,
)

from .client import ProxmoxClient
from .config_service import get_effective_proxmox_params

logger = logging.getLogger(__name__)

CUTOFF_STATE_KEY = "install_cutoff_ts"

# Proxmox task type -> canonical action / counter field
TASK_ACTION_MAP: dict[str, str] = {
    "qmstart": "start",
    "vzstart": "start",
    "qmpause": "pause",
    "qmsuspend": "pause",
    "vzsuspend": "pause",
    "qmshutdown": "shutdown",
    "vzshutdown": "shutdown",
    "qmstop": "stop",
    "vzstop": "stop",
}

CREATE_TASK_TYPES = {"qmcreate", "vzcreate", "qmclone", "vzclone"}
CONFIG_TASK_TYPES = {"qmconfig", "vzconfig", "qmresize", "vzresize"}
POWER_TASK_TYPES = set(TASK_ACTION_MAP.keys())
TRACKED_TASK_TYPES = POWER_TASK_TYPES | CREATE_TASK_TYPES | CONFIG_TASK_TYPES

COUNTER_FIELD_MAP: dict[str, str] = {
    "start": "count_start",
    "pause": "count_pause",
    "shutdown": "count_shutdown",
    "stop": "count_stop",
}


@dataclass
class CollectionResult:
    resources_seen: int = 0
    resources_created: int = 0
    resources_updated: int = 0
    resources_removed: int = 0
    snapshots_created: int = 0
    tasks_processed: int = 0
    counters_incremented: int = 0


def _ts_to_dt(ts: int | float | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), tz=dt_timezone.utc)


def _normalize_status(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if value in ("running", "stopped", "paused"):
        return value
    return Resource.Status.UNKNOWN


def _parse_vmid(raw_id: Any) -> int | None:
    if raw_id is None:
        return None
    try:
        return int(str(raw_id).strip())
    except (TypeError, ValueError):
        return None


def _is_service_token_task(
    user: str,
    tokenid: str,
    service_user: str,
    service_token_name: str,
) -> bool:
    if not service_user:
        return False
    if service_token_name:
        return user == service_user and tokenid == service_token_name
    return user == service_user


def _get_or_init_cutoff(now: datetime) -> datetime:
    state, created = CollectorState.objects.get_or_create(
        key=CUTOFF_STATE_KEY,
        defaults={"value": str(int(now.timestamp()))},
    )
    if created:
        logger.info("Initialized collector cutoff timestamp at %s", now.isoformat())
        return now
    try:
        return _ts_to_dt(float(state.value)) or now
    except (TypeError, ValueError):
        state.value = str(int(now.timestamp()))
        state.save(update_fields=["value", "updated_at"])
        return now


def build_client_from_settings() -> ProxmoxClient:
    params = get_effective_proxmox_params()
    return ProxmoxClient(
        host=params["host"],
        port=params["port"],
        token_id=params["token_id"],
        token_secret=params["token_secret"],
        verify_ssl=params["verify_ssl"],
        timeout=params["timeout_sec"],
    )


def run_collection(
    client: ProxmoxClient | None = None,
    now: datetime | None = None,
    service_user: str | None = None,
    service_token_name: str | None = None,
) -> CollectionResult:
    """Execute one full collection cycle (resources + tasks + snapshots + counters)."""
    client = client or build_client_from_settings()
    now = now or timezone.now()
    params = get_effective_proxmox_params()
    svc_user = params["service_user"] if service_user is None else service_user
    svc_token = params["service_token_name"] if service_token_name is None else service_token_name

    result = CollectionResult()
    cutoff_dt = _get_or_init_cutoff(now)

    raw_resources = client.get_cluster_resources(resource_type="vm")
    raw_tasks = client.get_cluster_tasks()
    node_map, storage_map = collect_nodes_and_storages(client, now)

    # Pre-index latest config/create actor per vmid from tasks for spec-change attribution
    spec_actor_by_vmid: dict[int, str] = {}
    for task in sorted(raw_tasks, key=lambda t: float(t.get("starttime") or 0)):
        ttype = (task.get("type") or "").strip().lower()
        if ttype in (CREATE_TASK_TYPES | CONFIG_TASK_TYPES):
            t_vmid = _parse_vmid(task.get("id"))
            t_user = (task.get("user") or "").strip()
            if t_vmid is not None and t_user:
                spec_actor_by_vmid[t_vmid] = t_user

    with transaction.atomic():
        seen_vmids: set[int] = set()
        resource_by_vmid: dict[int, Resource] = {
            r.vmid: r for r in Resource.objects.all()
        }
        is_initial_inventory = len(resource_by_vmid) == 0

        for item in raw_resources:
            vmid = _parse_vmid(item.get("vmid"))
            if vmid is None:
                continue
            seen_vmids.add(vmid)
            result.resources_seen += 1

            new_status = _normalize_status(item.get("status"))
            api_uptime = int(item.get("uptime") or 0)
            res_type = item.get("type") or Resource.ResourceType.QEMU
            proxmox_id = item.get("id") or f"{res_type}/{vmid}"
            node = item.get("node") or ""
            name = item.get("name") or ""
            tags = item.get("tags") or ""
            is_template = bool(item.get("template"))
            maxcpu = int(item.get("maxcpu") or 0)
            maxmem = int(item.get("maxmem") or 0)
            maxdisk = int(item.get("maxdisk") or 0)

            existing = resource_by_vmid.get(vmid)
            if existing is None:
                uptime_sec = api_uptime if new_status == Resource.Status.RUNNING else 0
                status_since = now
                resource = Resource.objects.create(
                    vmid=vmid,
                    proxmox_id=proxmox_id,
                    resource_type=res_type,
                    node=node,
                    name=name,
                    tags=tags,
                    is_template=is_template,
                    status=new_status,
                    uptime_sec=uptime_sec,
                    downtime_sec=0,
                    status_since=status_since,
                    maxcpu=maxcpu,
                    maxmem=maxmem,
                    maxdisk=maxdisk,
                    first_seen_at=now,
                    last_seen_at=now,
                    present_in_cluster=True,
                )
                Counter.objects.create(resource=resource)
                resource_by_vmid[vmid] = resource
                result.resources_created += 1

                storage_name = ""
                if not is_initial_inventory and hasattr(client, "get_resource_config"):
                    try:
                        storage_name = extract_primary_storage(client.get_resource_config(node, res_type, vmid))
                    except Exception:
                        storage_name = ""
                evaluate_spec_change_and_alert(
                    resource=resource,
                    change_type=ResourceSpecChange.ChangeType.CREATED,
                    actor=spec_actor_by_vmid.get(vmid, resource.owner),
                    old_specs=(0, 0, 0),
                    new_specs=(maxcpu, maxmem, maxdisk),
                    storage_name=storage_name,
                    node_map=node_map,
                    storage_map=storage_map,
                    now=now,
                    is_initial_inventory=is_initial_inventory,
                )
            else:
                old_specs = (existing.maxcpu, existing.maxmem, existing.maxdisk)
                if existing.status != new_status:
                    existing.status_since = now
                    existing.downtime_sec = 0

                if new_status == Resource.Status.RUNNING:
                    existing.uptime_sec = api_uptime
                    existing.downtime_sec = 0
                else:
                    existing.uptime_sec = 0
                    elapsed = int(max(0, (now - existing.status_since).total_seconds()))
                    existing.downtime_sec = elapsed

                existing.proxmox_id = proxmox_id
                existing.resource_type = res_type
                existing.node = node
                existing.name = name
                existing.tags = tags
                existing.is_template = is_template
                existing.status = new_status
                existing.maxcpu = maxcpu
                existing.maxmem = maxmem
                existing.maxdisk = maxdisk
                existing.last_seen_at = now
                existing.present_in_cluster = True
                existing.save()
                Counter.objects.get_or_create(resource=existing)
                resource = existing
                result.resources_updated += 1

                new_specs = (maxcpu, maxmem, maxdisk)
                if new_specs != old_specs:
                    storage_name = ""
                    if new_specs[2] != old_specs[2] and hasattr(client, "get_resource_config"):
                        try:
                            storage_name = extract_primary_storage(client.get_resource_config(node, res_type, vmid))
                        except Exception:
                            storage_name = ""
                    evaluate_spec_change_and_alert(
                        resource=resource,
                        change_type=ResourceSpecChange.ChangeType.UPDATED,
                        actor=spec_actor_by_vmid.get(vmid, resource.changed_by),
                        old_specs=old_specs,
                        new_specs=new_specs,
                        storage_name=storage_name,
                        node_map=node_map,
                        storage_map=storage_map,
                        now=now,
                        is_initial_inventory=False,
                    )

            StatusSnapshot.objects.create(
                resource=resource,
                status=resource.status,
                uptime_sec=resource.uptime_sec,
                downtime_sec=resource.downtime_sec,
                granularity=StatusSnapshot.Granularity.RAW,
                collected_at=now,
            )
            ResourceMetricSnapshot.objects.create(
                resource=resource,
                status=resource.status,
                cpu_pct=round(float(item.get("cpu") or 0.0) * 100.0, 2),
                mem_used=int(item.get("mem") or 0),
                maxmem=maxmem,
                disk_used=int(item.get("disk") or 0),
                maxdisk=maxdisk,
                netin=int(item.get("netin") or 0),
                netout=int(item.get("netout") or 0),
                diskread=int(item.get("diskread") or 0),
                diskwrite=int(item.get("diskwrite") or 0),
                collected_at=now,
            )
            result.snapshots_created += 1

        # Resources that disappeared from the cluster: remove counters
        for vmid, resource in resource_by_vmid.items():
            if vmid not in seen_vmids and resource.present_in_cluster:
                resource.present_in_cluster = False
                resource.save(update_fields=["present_in_cluster"])
                Counter.objects.filter(resource=resource).delete()
                result.resources_removed += 1

        # Process tasks oldest -> newest so first actor becomes owner and latest becomes changed_by
        sorted_tasks = sorted(
            raw_tasks,
            key=lambda t: float(t.get("starttime") or 0),
        )
        existing_upids = set(
            ActionLog.objects.filter(
                upid__in=[t.get("upid") for t in sorted_tasks if t.get("upid")]
            ).values_list("upid", flat=True)
        )

        for task in sorted_tasks:
            task_type = (task.get("type") or "").strip().lower()
            if task_type not in TRACKED_TASK_TYPES:
                continue

            upid = task.get("upid")
            vmid = _parse_vmid(task.get("id"))
            if vmid is None:
                continue

            user = (task.get("user") or "").strip() or "desconhecido"
            tokenid = (task.get("tokenid") or "").strip()
            is_svc = _is_service_token_task(user, tokenid, svc_user, svc_token)
            task_dt = _ts_to_dt(task.get("starttime")) or now
            task_status = str(task.get("status") or "")
            resource = resource_by_vmid.get(vmid)

            # Owner rule: first non-service user interacting with the resource
            if resource is not None and not resource.owner_manual and not is_svc:
                if resource.owner == "desconhecido" and user != "desconhecido":
                    resource.owner = user
                    resource.save(update_fields=["owner"])
                if task_type in CREATE_TASK_TYPES and resource.born_at is None:
                    resource.born_at = task_dt
                    resource.save(update_fields=["born_at"])

            # changed_by rule: latest start/stop/shutdown/pause/suspend task
            action_name = TASK_ACTION_MAP.get(task_type, task_type)
            if resource is not None and task_type in POWER_TASK_TYPES:
                if resource.last_action_at is None or task_dt >= resource.last_action_at:
                    resource.changed_by = user
                    resource.last_action = action_name
                    resource.last_action_at = task_dt
                    resource.save(update_fields=["changed_by", "last_action", "last_action_at"])

            if upid and upid in existing_upids:
                continue

            ActionLog.objects.create(
                resource=resource,
                vmid=vmid,
                action=action_name,
                actor=user,
                tokenid=tokenid,
                is_service_token=is_svc,
                source=ActionLog.Source.PROXMOX_TASK,
                reason=f"Proxmox task {task_type}",
                status=task_status[:255],
                upid=upid,
                timestamp=task_dt,
            )
            if upid:
                existing_upids.add(upid)
            result.tasks_processed += 1

            # Counters: only from installation cutoff onwards, excluding service token
            if (
                resource is not None
                and resource.present_in_cluster
                and task_type in POWER_TASK_TYPES
                and not is_svc
                and task_dt >= cutoff_dt
            ):
                counter, _ = Counter.objects.get_or_create(resource=resource)
                field = COUNTER_FIELD_MAP[action_name]
                setattr(counter, field, getattr(counter, field) + 1)
                counter.save(update_fields=[field, "updated_at"])
                result.counters_incremented += 1

        update_daily_capacity(now=now)

    logger.info(
        "Collection complete: seen=%d created=%d updated=%d removed=%d snapshots=%d tasks=%d counters+=%d",
        result.resources_seen,
        result.resources_created,
        result.resources_updated,
        result.resources_removed,
        result.snapshots_created,
        result.tasks_processed,
        result.counters_incremented,
    )
    return result
