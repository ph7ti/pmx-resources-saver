from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time as dt_time
from typing import Iterable

from django.utils import timezone

from capacity.analytics import StandbyStatus, evaluate_standby_resources
from core.models import (
    GlobalRule,
    Resource,
    ResourceRuleOverride,
    TemporaryHold,
    WhitelistEntry,
)

SECONDS_PER_DAY = 86400
SECONDS_PER_HOUR = 3600


def format_elapsed(seconds: int) -> str:
    """Format duration as days (e.g. '47.6 dias (47d 13h)') when >= 24h, else hours."""
    sec = max(0, int(seconds or 0))
    if sec >= SECONDS_PER_DAY:
        days = sec // SECONDS_PER_DAY
        hours = (sec % SECONDS_PER_DAY) // SECONDS_PER_HOUR
        return f"{days}d {hours}h"
    return f"{sec / SECONDS_PER_HOUR:.1f}h"


@dataclass
class EvaluationResult:
    resource: Resource
    eligible: bool
    notify_due: bool
    reason: str
    effective_max_days: int
    measured_seconds: int
    limit_seconds: int
    remaining_seconds: int
    source: str  # whitelist | hold | override | global | template | stopped | missing


def get_or_create_global_rule() -> GlobalRule:
    rule, _ = GlobalRule.objects.get_or_create(pk=1)
    return rule


def _time_to_minutes(t: dt_time) -> int:
    return t.hour * 60 + t.minute


def is_schedule_due(
    rule: GlobalRule,
    now: datetime | None = None,
    tolerance_minutes: int = 10,
) -> bool:
    """Return True if the current local time matches the configured schedule mode.

    Supports two mutually exclusive modes:
    - fixed_time: runs once at rule.schedule_time (within tolerance_minutes)
    - times_per_day: runs checks_per_day times evenly spaced inside [window_start, window_end]
    """
    now = timezone.localtime(now or timezone.now())
    current_min = now.hour * 60 + now.minute

    if rule.schedule_mode == GlobalRule.ScheduleMode.FIXED_TIME:
        target_min = _time_to_minutes(rule.schedule_time)
        diff = abs(current_min - target_min)
        return min(diff, 1440 - diff) <= tolerance_minutes

    # times_per_day mode
    checks = max(1, int(rule.checks_per_day or 1))
    start_min = _time_to_minutes(rule.window_start)
    end_min = _time_to_minutes(rule.window_end)
    if end_min < start_min:
        end_min += 1440
    adj_current = current_min + 1440 if current_min < start_min and end_min > 1440 else current_min

    if not (start_min <= adj_current <= end_min):
        return False

    if checks == 1:
        return abs(adj_current - start_min) <= tolerance_minutes

    window_len = max(1, end_min - start_min)
    interval = window_len / checks
    for i in range(checks):
        slot_min = start_min + round(i * interval)
        if abs(adj_current - slot_min) <= tolerance_minutes:
            return True
    return False


def evaluate_resource(
    resource: Resource,
    rule: GlobalRule,
    active_whitelist: Iterable[WhitelistEntry],
    active_holds_by_resource_id: dict[int, TemporaryHold],
    overrides_by_resource_id: dict[int, ResourceRuleOverride],
    now: datetime | None = None,
    standby_map: dict[int, StandbyStatus] | None = None,
) -> EvaluationResult:
    """Evaluate a single resource against precedence: whitelist > hold > override > global."""
    now = now or timezone.now()

    if not resource.present_in_cluster:
        return EvaluationResult(
            resource=resource,
            eligible=False,
            notify_due=False,
            reason="Recurso ausente no cluster",
            effective_max_days=rule.default_max_days,
            measured_seconds=0,
            limit_seconds=rule.default_max_days * SECONDS_PER_DAY,
            remaining_seconds=rule.default_max_days * SECONDS_PER_DAY,
            source="missing",
        )

    if resource.is_template:
        return EvaluationResult(
            resource=resource,
            eligible=False,
            notify_due=False,
            reason="Template ignorado pelas regras de desligamento",
            effective_max_days=rule.default_max_days,
            measured_seconds=0,
            limit_seconds=rule.default_max_days * SECONDS_PER_DAY,
            remaining_seconds=rule.default_max_days * SECONDS_PER_DAY,
            source="template",
        )

    if resource.status not in (Resource.Status.RUNNING, Resource.Status.PAUSED):
        return EvaluationResult(
            resource=resource,
            eligible=False,
            notify_due=False,
            reason=f"Status '{resource.status}' não elegível para desligamento",
            effective_max_days=rule.default_max_days,
            measured_seconds=0,
            limit_seconds=rule.default_max_days * SECONDS_PER_DAY,
            remaining_seconds=rule.default_max_days * SECONDS_PER_DAY,
            source="stopped",
        )

    # Override (global fallback)
    override = overrides_by_resource_id.get(resource.id)
    if override is not None:
        max_days = override.max_days_override
        limit_source = "override"
    else:
        max_days = rule.default_max_days
        limit_source = "global"

    limit_sec = int(max_days) * SECONDS_PER_DAY
    # Running -> uptime_sec; Paused -> downtime_sec (same Y days rule)
    if resource.status == Resource.Status.RUNNING:
        measured_sec = int(resource.uptime_sec or 0)
        metric_label = "uptime"
    else:
        measured_sec = int(resource.downtime_sec or 0)
        metric_label = "downtime (paused)"

    remaining_sec = max(0, limit_sec - measured_sec)

    # Precedence 1: Active whitelist beats override and global
    for entry in active_whitelist:
        if entry.matches(resource.vmid):
            return EvaluationResult(
                resource=resource,
                eligible=False,
                notify_due=False,
                reason=f"Protegido por whitelist até {entry.expires_at:%Y-%m-%d %H:%M} ({entry.justification})",
                effective_max_days=max_days,
                measured_seconds=measured_sec,
                limit_seconds=limit_sec,
                remaining_seconds=remaining_sec,
                source="whitelist",
            )

    # Precedence 2: Temporary hold beats override and global
    hold = active_holds_by_resource_id.get(resource.id)
    if hold is not None:
        return EvaluationResult(
            resource=resource,
            eligible=False,
            notify_due=False,
            reason=f"Proteção temporária (hold) até {hold.until:%Y-%m-%d %H:%M} ({hold.reason})",
            effective_max_days=max_days,
            measured_seconds=measured_sec,
            limit_seconds=limit_sec,
            remaining_seconds=remaining_sec,
            source="hold",
        )

    if measured_sec >= limit_sec:
        elapsed_label = format_elapsed(measured_sec)
        return EvaluationResult(
            resource=resource,
            eligible=True,
            notify_due=False,
            reason=(
                f"{metric_label} de {elapsed_label} atingiu o limite "
                f"de {max_days} dia(s) ({limit_source})"
            ),
            effective_max_days=max_days,
            measured_seconds=measured_sec,
            limit_seconds=limit_sec,
            remaining_seconds=0,
            source=limit_source,
        )

    # Optional Standby auto-shutdown rule (running guests only, already past whitelist/hold checks)
    if rule.standby_enabled and resource.status == Resource.Status.RUNNING and standby_map:
        st = standby_map.get(resource.id)
        if st and st.in_standby:
            return EvaluationResult(
                resource=resource,
                eligible=True,
                notify_due=False,
                reason=st.reason,
                effective_max_days=max_days,
                measured_seconds=measured_sec,
                limit_seconds=limit_sec,
                remaining_seconds=0,
                source="standby",
            )

    notify_window_sec = int(rule.notify_before_hours or 0) * SECONDS_PER_HOUR
    notify_due = notify_window_sec > 0 and remaining_sec <= notify_window_sec
    return EvaluationResult(
        resource=resource,
        eligible=False,
        notify_due=notify_due,
        reason=(
            f"Dentro do prazo: restam {format_elapsed(remaining_sec)} "
            f"(limite {max_days} dia(s), {limit_source})"
        ),
        effective_max_days=max_days,
        measured_seconds=measured_sec,
        limit_seconds=limit_sec,
        remaining_seconds=remaining_sec,
        source=limit_source,
    )


def evaluate_all_resources(
    rule: GlobalRule | None = None,
    now: datetime | None = None,
) -> list[EvaluationResult]:
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()

    active_whitelist = list(WhitelistEntry.objects.filter(expires_at__gt=now))
    active_holds: dict[int, TemporaryHold] = {}
    for hold in TemporaryHold.objects.filter(until__gt=now).order_by("until"):
        active_holds[hold.resource_id] = hold

    overrides = {
        ov.resource_id: ov for ov in ResourceRuleOverride.objects.all()
    }
    standby_map = evaluate_standby_resources(rule=rule, now=now) if rule.standby_enabled else None
    resources = Resource.objects.filter(present_in_cluster=True).order_by("vmid")

    return [
        evaluate_resource(
            resource=r,
            rule=rule,
            active_whitelist=active_whitelist,
            active_holds_by_resource_id=active_holds,
            overrides_by_resource_id=overrides,
            now=now,
            standby_map=standby_map,
        )
        for r in resources
    ]
