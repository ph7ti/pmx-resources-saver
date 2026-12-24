from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from core.models import ActionLog, AuditLog, GlobalRule, Resource
from proxmox.client import ProxmoxAPIError, ProxmoxClient
from proxmox.collector import build_client_from_settings

from .engine import EvaluationResult, evaluate_all_resources, get_or_create_global_rule, is_schedule_due

logger = logging.getLogger(__name__)


@dataclass
class ExecutionSummary:
    schedule_skipped: bool = False
    dry_run: bool = True
    evaluated: int = 0
    eligible: int = 0
    notify_due: int = 0
    dry_run_logged: int = 0
    shutdown_succeeded: int = 0
    forced_stops: int = 0
    failures: int = 0
    actions: list[str] = field(default_factory=list)


def _wait_until_stopped(
    client: ProxmoxClient,
    resource: Resource,
    timeout_sec: int,
    poll_interval_sec: float = 5.0,
) -> bool:
    deadline = time.monotonic() + max(0, timeout_sec)
    while True:
        status_info = client.get_resource_status(resource.node, resource.resource_type, resource.vmid)
        current_status = str(status_info.get("status") or "").strip().lower()
        if current_status == Resource.Status.STOPPED:
            return True
        if time.monotonic() >= deadline:
            return False
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval_sec, max(0.0, remaining)))


def _execute_shutdown_with_fallback(
    client: ProxmoxClient,
    resource: Resource,
    timeout_sec: int,
    poll_interval_sec: float = 5.0,
) -> tuple[str, str | None]:
    """Send graceful shutdown, wait timeout, and fallback to forced stop if still running/paused."""
    upid = client.shutdown_resource(
        resource.node,
        resource.resource_type,
        resource.vmid,
        timeout=timeout_sec,
    )
    if _wait_until_stopped(client, resource, timeout_sec=timeout_sec, poll_interval_sec=poll_interval_sec):
        return "shutdown", upid

    stop_upid = client.stop_resource(resource.node, resource.resource_type, resource.vmid)
    return "stop", stop_upid or upid


def execute_rule_cycle(
    client: ProxmoxClient | None = None,
    rule: GlobalRule | None = None,
    now: datetime | None = None,
    dry_run: bool | None = None,
    force: bool = False,
    poll_interval_sec: float = 5.0,
) -> ExecutionSummary:
    """Evaluate all resources and apply shutdown->timeout->stop (or dry-run logging)."""
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()
    effective_dry_run = rule.dry_run if dry_run is None else dry_run

    summary = ExecutionSummary(dry_run=effective_dry_run)

    if not force and not is_schedule_due(rule, now=now):
        summary.schedule_skipped = True
        logger.info("Rule cycle skipped: outside schedule window (mode=%s)", rule.schedule_mode)
        return summary

    evaluations: list[EvaluationResult] = evaluate_all_resources(rule=rule, now=now)
    summary.evaluated = len(evaluations)

    svc_actor = settings.PROXMOX_TOKEN_ID or "pmx-resources-saver"
    svc_token = settings.PROXMOX_SERVICE_TOKEN_NAME or ""

    for ev in evaluations:
        if ev.notify_due:
            summary.notify_due += 1

        if not ev.eligible:
            continue

        summary.eligible += 1
        resource = ev.resource

        if effective_dry_run:
            ActionLog.objects.create(
                resource=resource,
                vmid=resource.vmid,
                action="dry_run_shutdown",
                actor=svc_actor,
                tokenid=svc_token,
                is_service_token=True,
                source=ActionLog.Source.AUTO,
                reason=f"dry-run: {ev.reason}",
                status="simulated",
                timestamp=now,
            )
            AuditLog.objects.create(
                actor=svc_actor,
                action="dry_run_shutdown",
                entity=f"{resource.proxmox_id}",
                before_state={"status": resource.status, "measured_seconds": ev.measured_seconds},
                after_state={"simulated_action": "shutdown_then_stop"},
                timestamp=now,
            )
            summary.dry_run_logged += 1
            summary.actions.append(f"[DRY-RUN] vmid={resource.vmid} ({resource.name}): {ev.reason}")
            continue

        client = client or build_client_from_settings()
        try:
            action_taken, upid = _execute_shutdown_with_fallback(
                client=client,
                resource=resource,
                timeout_sec=rule.shutdown_timeout_sec,
                poll_interval_sec=poll_interval_sec,
            )
            ActionLog.objects.create(
                resource=resource,
                vmid=resource.vmid,
                action=action_taken,
                actor=svc_actor,
                tokenid=svc_token,
                is_service_token=True,
                source=ActionLog.Source.AUTO,
                reason=ev.reason,
                status="OK",
                upid=upid,
                timestamp=now,
            )
            AuditLog.objects.create(
                actor=svc_actor,
                action=f"auto_{action_taken}",
                entity=f"{resource.proxmox_id}",
                before_state={"status": resource.status, "measured_seconds": ev.measured_seconds},
                after_state={"status": "stopped", "action": action_taken, "upid": upid},
                timestamp=now,
            )
            if action_taken == "shutdown":
                summary.shutdown_succeeded += 1
            else:
                summary.forced_stops += 1
            summary.actions.append(f"[{action_taken.upper()}] vmid={resource.vmid} ({resource.name}): {ev.reason}")
        except ProxmoxAPIError as exc:
            summary.failures += 1
            AuditLog.objects.create(
                actor=svc_actor,
                action="auto_shutdown_failed",
                entity=f"{resource.proxmox_id}",
                before_state={"status": resource.status, "measured_seconds": ev.measured_seconds},
                after_state={
                    "error": str(exc),
                    "retry_max_attempts": rule.retry_max_attempts,
                    "retry_interval_min": rule.retry_interval_min,
                },
                timestamp=now,
            )
            summary.actions.append(f"[FAILED] vmid={resource.vmid} ({resource.name}): {exc}")
            logger.error("Failed to stop vmid=%d: %s", resource.vmid, exc)

    logger.info(
        "Rule cycle complete: dry_run=%s evaluated=%d eligible=%d notify=%d dry_logged=%d shutdown=%d stop=%d fail=%d",
        summary.dry_run,
        summary.evaluated,
        summary.eligible,
        summary.notify_due,
        summary.dry_run_logged,
        summary.shutdown_succeeded,
        summary.forced_stops,
        summary.failures,
    )
    return summary
