from __future__ import annotations

import json
from typing import Any

import yaml
from django.utils import timezone

from core.models import (
    GlobalRule,
    ReportSchedule,
    Resource,
    ResourceRuleOverride,
    TemporaryHold,
    WhitelistEntry,
)
from notifications.service import get_or_create_notification_config, send_email_notification


def build_backup_payload() -> dict[str, Any]:
    return {
        "exported_at": timezone.now().isoformat(),
        "version": "1.0",
        "global_rules": list(
            GlobalRule.objects.values(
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
            )
        ),
        "whitelist": [
            {
                "scope": e.scope,
                "vmid_start": e.vmid_start,
                "vmid_end": e.vmid_end,
                "justification": e.justification,
                "expires_at": e.expires_at.isoformat(),
                "created_by": e.created_by,
            }
            for e in WhitelistEntry.objects.all()
        ],
        "overrides": [
            {
                "vmid": o.resource.vmid,
                "max_days_override": o.max_days_override,
                "note": o.note,
                "updated_by": o.updated_by,
            }
            for o in ResourceRuleOverride.objects.select_related("resource").all()
        ],
        "holds": [
            {
                "vmid": h.resource.vmid,
                "until": h.until.isoformat(),
                "reason": h.reason,
                "created_by": h.created_by,
            }
            for h in TemporaryHold.objects.select_related("resource").all()
        ],
        "manual_owners": [
            {"vmid": r.vmid, "owner": r.owner}
            for r in Resource.objects.filter(owner_manual=True)
        ],
        "report_schedules": [
            {
                "name": s.name,
                "periodicity": s.periodicity,
                "weekdays": s.weekdays,
                "nth_week": s.nth_week,
                "run_time": str(s.run_time),
                "window_days": s.window_days,
                "format": s.format,
                "recipients": s.recipients,
                "enabled": s.enabled,
            }
            for s in ReportSchedule.objects.all()
        ],
    }


def export_backup_str(fmt: str = "json") -> str:
    payload = build_backup_payload()
    serialized = json.dumps(payload, indent=2, default=str, ensure_ascii=False)
    if fmt.strip().lower() in ("yaml", "yml"):
        return yaml.safe_dump(json.loads(serialized), allow_unicode=True, sort_keys=False)
    return serialized


def send_backup_by_email(recipients: list[str], fmt: str = "json") -> None:
    cfg = get_or_create_notification_config()
    content = export_backup_str(fmt=fmt)
    ext = "yaml" if fmt.lower() in ("yaml", "yml") else "json"
    mime = "application/x-yaml" if ext == "yaml" else "application/json"
    send_email_notification(
        config=cfg,
        recipients=recipients,
        subject=f"[pmx-resources-saver] Backup de estado ({timezone.now():%Y-%m-%d})",
        body="Segue em anexo o backup exportado do estado do pmx-resources-saver.",
        notification_type="backup",
        attachment=(f"pmx_saver_backup_{timezone.now():%Y%m%d}.{ext}", content, mime),
    )
