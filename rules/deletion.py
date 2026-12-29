from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from core.models import (
    ActionLog,
    AuditLog,
    ExtensionToken,
    GlobalRule,
    Resource,
    ScheduledDeletion,
    TemporaryHold,
    WhitelistEntry,
)
from notifications.service import (
    get_or_create_notification_config,
    send_email_notification,
    send_webhook_notification,
)
from proxmox.client import ProxmoxAPIError, ProxmoxClient
from proxmox.collector import build_client_from_settings
from rules.engine import SECONDS_PER_DAY, get_or_create_global_rule

logger = logging.getLogger(__name__)


@dataclass
class DeletionCycleSummary:
    auto_scheduled: int = 0
    notices_sent: int = 0
    dry_run_logged: int = 0
    executed: int = 0
    skipped_protected: int = 0
    failures: int = 0


def _ensure_extension_token(deletion: ScheduledDeletion) -> ExtensionToken:
    existing = deletion.extension_tokens.filter(
        status=ExtensionToken.Status.OPEN,
        used_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).first()
    if existing is not None:
        return existing
    return ExtensionToken.objects.create(
        deletion=deletion,
        token=secrets.token_urlsafe(32),
        expires_at=deletion.scheduled_for,
    )


def build_extension_url(token_str: str, rule: GlobalRule | None = None) -> str:
    rule = rule or get_or_create_global_rule()
    base = (rule.public_base_url or "").strip().rstrip("/")
    if not base:
        return f"/extend/{token_str}/"
    return f"{base}/extend/{token_str}/"


def _is_protected(resource: Resource | None, vmid: int, now: datetime) -> str | None:
    for wl in WhitelistEntry.objects.filter(expires_at__gt=now):
        if wl.matches(vmid):
            return f"whitelist ({wl.justification})"
    if resource is not None:
        hold = TemporaryHold.objects.filter(resource=resource, until__gt=now).first()
        if hold is not None:
            return f"hold temporário ({hold.reason})"
    return None


def schedule_manual_deletion(
    resource: Resource,
    scheduled_for: datetime,
    reason: str,
    created_by: str,
    purge: bool = True,
    destroy_unreferenced: bool = False,
    send_initial_notice: bool = True,
) -> ScheduledDeletion:
    deletion = ScheduledDeletion.objects.create(
        resource=resource,
        vmid=resource.vmid,
        resource_name=resource.name or resource.proxmox_id,
        node=resource.node,
        resource_type=resource.resource_type,
        owner=resource.owner or "desconhecido",
        source=ScheduledDeletion.Source.MANUAL,
        status=ScheduledDeletion.Status.PENDING,
        scheduled_for=scheduled_for,
        reason=reason.strip() or "Exclusão programada manualmente",
        purge=purge,
        destroy_unreferenced=destroy_unreferenced,
        created_by=created_by,
    )
    token_obj = _ensure_extension_token(deletion)
    AuditLog.objects.create(
        actor=created_by,
        action="schedule_deletion",
        entity=resource.proxmox_id,
        after_state={
            "scheduled_for": scheduled_for.isoformat(),
            "reason": deletion.reason,
            "purge": purge,
            "destroy_unreferenced": destroy_unreferenced,
        },
    )
    if send_initial_notice:
        send_deletion_notice(deletion, token_obj, label="agendamento")
    return deletion


def send_deletion_notice(
    deletion: ScheduledDeletion,
    token_obj: ExtensionToken | None = None,
    label: str = "aviso",
    rule: GlobalRule | None = None,
) -> None:
    rule = rule or get_or_create_global_rule()
    token_obj = token_obj or _ensure_extension_token(deletion)
    ext_url = build_extension_url(token_obj.token, rule=rule)
    notif_cfg = get_or_create_notification_config()

    recipients = [r.strip() for r in notif_cfg.default_recipients.split(",") if r.strip()]
    if "@" in (deletion.owner or "") and deletion.owner not in recipients:
        recipients.append(deletion.owner)

    subject = (
        f"[pmx-resources-saver] Exclusão programada ({label}): "
        f"VM/LXC {deletion.vmid} ({deletion.resource_name})"
    )
    body = (
        f"A VM/LXC {deletion.vmid} ({deletion.resource_name}) no node {deletion.node} "
        f"(owner: {deletion.owner}) está programada para EXCLUSÃO em "
        f"{timezone.localtime(deletion.scheduled_for):%Y-%m-%d %H:%M}.\n\n"
        f"Motivo: {deletion.reason}\n\n"
        f"Caso precise de mais tempo ou coletar dados antes da exclusão, "
        f"solicite a prorrogação usando este link efêmero (não requer login):\n{ext_url}\n"
    )
    send_email_notification(
        config=notif_cfg,
        recipients=recipients,
        subject=subject,
        body=body,
        notification_type=f"scheduled_deletion_{label}",
        resource=deletion.resource,
    )
    if notif_cfg.webhook_enabled and notif_cfg.webhook_url:
        send_webhook_notification(
            config=notif_cfg,
            event=f"scheduled_deletion_{label}",
            payload={
                "title": subject,
                "message": f"Motivo: {deletion.reason}. Link de prorrogação: {ext_url}",
                "VM/LXC": f"{deletion.vmid} ({deletion.resource_name})",
                "Owner": deletion.owner,
                "Data prevista": f"{timezone.localtime(deletion.scheduled_for):%Y-%m-%d %H:%M}",
            },
            resource=deletion.resource,
        )


def evaluate_auto_deletions(
    rule: GlobalRule | None = None,
    now: datetime | None = None,
) -> int:
    """Create ScheduledDeletion for resources stopped >= auto_delete_after_stopped_days."""
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()
    if not rule.auto_delete_enabled:
        return 0

    threshold_sec = max(1, int(rule.auto_delete_after_stopped_days or 30)) * SECONDS_PER_DAY
    notice_days = max(1, int(rule.auto_delete_notice_days or 7))

    candidates = Resource.objects.filter(
        present_in_cluster=True,
        is_template=False,
        status=Resource.Status.STOPPED,
        downtime_sec__gte=threshold_sec,
    ).order_by("vmid")

    created_count = 0
    for r in candidates:
        if _is_protected(r, r.vmid, now):
            continue
        has_active = ScheduledDeletion.objects.filter(
            vmid=r.vmid,
            status__in=[ScheduledDeletion.Status.PENDING, ScheduledDeletion.Status.EXTENDED],
        ).exists()
        if has_active:
            continue

        days_stopped = (r.downtime_sec or 0) // SECONDS_PER_DAY
        deletion = ScheduledDeletion.objects.create(
            resource=r,
            vmid=r.vmid,
            resource_name=r.name or r.proxmox_id,
            node=r.node,
            resource_type=r.resource_type,
            owner=r.owner or "desconhecido",
            source=ScheduledDeletion.Source.AUTO,
            status=ScheduledDeletion.Status.PENDING,
            scheduled_for=now + timedelta(days=notice_days),
            reason=f"Regra automática: desligada há {days_stopped} dia(s) (limite {rule.auto_delete_after_stopped_days}d)",
            purge=rule.auto_delete_purge,
            destroy_unreferenced=rule.auto_delete_destroy_unreferenced,
            created_by="auto-rule",
        )
        token_obj = _ensure_extension_token(deletion)
        send_deletion_notice(deletion, token_obj, label="regra_automatica", rule=rule)
        created_count += 1

    return created_count


def dispatch_deletion_notices(
    rule: GlobalRule | None = None,
    now: datetime | None = None,
) -> int:
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()
    sent = 0
    pending = ScheduledDeletion.objects.filter(status=ScheduledDeletion.Status.PENDING)
    for d in pending:
        remaining = d.scheduled_for - now
        if remaining <= timedelta(0):
            continue
        if remaining <= timedelta(hours=24) and not d.notified_24h:
            send_deletion_notice(d, label="24h", rule=rule)
            d.notified_24h = True
            d.save(update_fields=["notified_24h"])
            sent += 1
        elif remaining <= timedelta(days=3) and not d.notified_3d:
            send_deletion_notice(d, label="3d", rule=rule)
            d.notified_3d = True
            d.save(update_fields=["notified_3d"])
            sent += 1
        elif remaining <= timedelta(days=7) and not d.notified_7d:
            send_deletion_notice(d, label="7d", rule=rule)
            d.notified_7d = True
            d.save(update_fields=["notified_7d"])
            sent += 1
    return sent


def execute_due_deletions(
    client: ProxmoxClient | None = None,
    rule: GlobalRule | None = None,
    now: datetime | None = None,
    dry_run: bool | None = None,
) -> DeletionCycleSummary:
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()
    effective_dry_run = rule.dry_run if dry_run is None else dry_run
    svc_actor = settings.PROXMOX_TOKEN_ID or "pmx-resources-saver"

    summary = DeletionCycleSummary()
    summary.auto_scheduled = evaluate_auto_deletions(rule=rule, now=now)
    summary.notices_sent = dispatch_deletion_notices(rule=rule, now=now)

    due = ScheduledDeletion.objects.select_related("resource").filter(
        status=ScheduledDeletion.Status.PENDING,
        scheduled_for__lte=now,
    )

    for d in due:
        # Block if protected by whitelist, hold, or pending user extension request
        prot = _is_protected(d.resource, d.vmid, now)
        has_submitted_ext = d.extension_tokens.filter(status=ExtensionToken.Status.SUBMITTED).exists()
        if prot or has_submitted_ext:
            summary.skipped_protected += 1
            logger.info("Skipping deletion vmid=%d: %s", d.vmid, prot or "pending extension request")
            continue

        if effective_dry_run:
            ActionLog.objects.create(
                resource=d.resource,
                vmid=d.vmid,
                action="dry_run_delete",
                actor=svc_actor,
                is_service_token=True,
                source=ActionLog.Source.AUTO,
                reason=f"dry-run exclusão programada: {d.reason}",
                status="simulated",
                timestamp=now,
            )
            AuditLog.objects.create(
                actor=svc_actor,
                action="dry_run_delete",
                entity=f"{d.resource_type}/{d.vmid}",
                after_state={"scheduled_for": d.scheduled_for.isoformat(), "reason": d.reason},
                timestamp=now,
            )
            summary.dry_run_logged += 1
            continue

        client = client or build_client_from_settings()
        try:
            if d.resource is not None and d.resource.status != Resource.Status.STOPPED:
                client.stop_resource(d.node, d.resource_type, d.vmid)
            upid = client.delete_resource(
                d.node,
                d.resource_type,
                d.vmid,
                purge=d.purge,
                destroy_unreferenced=d.destroy_unreferenced,
            )
            d.status = ScheduledDeletion.Status.EXECUTED
            d.executed_at = now
            d.save(update_fields=["status", "executed_at"])
            ActionLog.objects.create(
                resource=d.resource,
                vmid=d.vmid,
                action="delete",
                actor=svc_actor,
                is_service_token=True,
                source=ActionLog.Source.AUTO,
                reason=d.reason,
                status="OK",
                upid=upid,
                timestamp=now,
            )
            AuditLog.objects.create(
                actor=svc_actor,
                action="scheduled_delete_executed",
                entity=f"{d.resource_type}/{d.vmid}",
                after_state={"upid": upid, "purge": d.purge},
                timestamp=now,
            )
            summary.executed += 1
        except ProxmoxAPIError as exc:
            d.status = ScheduledDeletion.Status.FAILED
            d.last_error = str(exc)
            d.save(update_fields=["status", "last_error"])
            AuditLog.objects.create(
                actor=svc_actor,
                action="scheduled_delete_failed",
                entity=f"{d.resource_type}/{d.vmid}",
                after_state={"error": str(exc)},
                timestamp=now,
            )
            summary.failures += 1

    return summary


def submit_extension_request(
    token_obj: ExtensionToken,
    requester_name: str,
    requested_days: int,
    justification: str,
    ip_address: str | None = None,
) -> ExtensionToken:
    now = timezone.now()
    token_obj.requester_name = requester_name.strip() or "usuário"
    token_obj.requested_days = max(1, min(90, int(requested_days or 7)))
    token_obj.justification = justification.strip()
    token_obj.used_at = now
    token_obj.status = ExtensionToken.Status.SUBMITTED
    token_obj.save()

    AuditLog.objects.create(
        actor=token_obj.requester_name,
        action="extension_requested",
        entity=f"{token_obj.deletion.resource_type}/{token_obj.deletion.vmid}",
        after_state={
            "requested_days": token_obj.requested_days,
            "justification": token_obj.justification,
        },
        ip_address=ip_address,
    )
    return token_obj


def review_extension_request(
    token_obj: ExtensionToken,
    approve: bool,
    admin_username: str,
    ip_address: str | None = None,
) -> ExtensionToken:
    now = timezone.now()
    deletion = token_obj.deletion
    token_obj.reviewed_by = admin_username
    token_obj.reviewed_at = now

    if approve:
        token_obj.status = ExtensionToken.Status.APPROVED
        new_date = max(now, deletion.scheduled_for) + timedelta(days=token_obj.requested_days)
        deletion.scheduled_for = new_date
        deletion.status = ScheduledDeletion.Status.EXTENDED
        deletion.notified_7d = False
        deletion.notified_3d = False
        deletion.notified_24h = False
        deletion.save()
        if deletion.resource is not None:
            TemporaryHold.objects.create(
                resource=deletion.resource,
                until=new_date,
                reason=f"Prorrogação aprovada ({token_obj.requester_name}): {token_obj.justification}",
                created_by=admin_username,
            )
    else:
        token_obj.status = ExtensionToken.Status.REJECTED

    token_obj.save()
    AuditLog.objects.create(
        actor=admin_username,
        action="extension_approved" if approve else "extension_rejected",
        entity=f"{deletion.resource_type}/{deletion.vmid}",
        after_state={
            "requester": token_obj.requester_name,
            "requested_days": token_obj.requested_days,
            "new_scheduled_for": deletion.scheduled_for.isoformat(),
        },
        ip_address=ip_address,
    )
    return token_obj
