from __future__ import annotations

import logging
from datetime import datetime, timedelta

import httpx
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

from core.models import GlobalRule, NotificationConfig, NotificationLog, Resource
from rules.engine import evaluate_all_resources, get_or_create_global_rule

logger = logging.getLogger(__name__)


def get_or_create_notification_config() -> NotificationConfig:
    cfg, _ = NotificationConfig.objects.get_or_create(pk=1)
    return cfg


def send_email_notification(
    config: NotificationConfig,
    recipients: list[str],
    subject: str,
    body: str,
    notification_type: str = "alert",
    resource: Resource | None = None,
    attachment: tuple[str, bytes | str, str] | None = None,
) -> NotificationLog:
    to_list = [r.strip() for r in recipients if r.strip()]
    recipient_str = ", ".join(to_list)

    if not config.smtp_enabled or not config.smtp_host or not to_list:
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=notification_type,
            channel=NotificationLog.Channel.EMAIL,
            recipient=recipient_str,
            subject=subject,
            payload=body,
            status="skipped",
            error="SMTP disabled or missing host/recipients",
        )

    try:
        connection = get_connection(
            backend="django.core.mail.backends.smtp.EmailBackend",
            host=config.smtp_host,
            port=config.smtp_port,
            username=config.smtp_user or None,
            password=config.smtp_password or None,
            use_tls=config.smtp_use_tls,
            timeout=15,
        )
        email = EmailMessage(
            subject=subject,
            body=body,
            from_email=config.smtp_from or "pmx-saver@localhost",
            to=to_list,
            connection=connection,
        )
        if attachment is not None:
            filename, content, mimetype = attachment
            email.attach(filename, content, mimetype)
        email.send(fail_silently=False)
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=notification_type,
            channel=NotificationLog.Channel.EMAIL,
            recipient=recipient_str,
            subject=subject,
            payload=body,
            status="sent",
        )
    except Exception as exc:
        logger.warning("Failed to send email notification: %s", exc)
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=notification_type,
            channel=NotificationLog.Channel.EMAIL,
            recipient=recipient_str,
            subject=subject,
            payload=body,
            status="failed",
            error=str(exc),
        )


def _is_teams_power_automate_url(url: str) -> bool:
    lowered = (url or "").lower()
    return any(
        marker in lowered
        for marker in ("powerplatform.com", "logic.azure.com", "webhook.office.com")
    )


def build_webhook_body(url: str, event: str, payload: dict) -> dict:
    """Format payload as Microsoft Teams Adaptive Card for Power Automate Workflows, or plain JSON otherwise."""
    if not _is_teams_power_automate_url(url):
        return {"event": event, **payload}

    title = payload.get("title") or f"pmx-resources-saver — {event}"
    message = payload.get("message") or ""
    facts = [
        {"title": str(k), "value": str(v)}
        for k, v in payload.items()
        if k not in ("title", "message") and v is not None and v != ""
    ]

    card_body: list[dict] = [
        {
            "type": "TextBlock",
            "text": str(title),
            "weight": "Bolder",
            "size": "Medium",
            "wrap": True,
        }
    ]
    if message:
        card_body.append({"type": "TextBlock", "text": str(message), "wrap": True})
    if facts:
        card_body.append({"type": "FactSet", "facts": facts})

    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": card_body,
                },
            }
        ],
    }


def send_webhook_notification(
    config: NotificationConfig,
    event: str,
    payload: dict,
    resource: Resource | None = None,
) -> NotificationLog:
    if not config.webhook_enabled or not config.webhook_url:
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=event,
            channel=NotificationLog.Channel.WEBHOOK,
            recipient=config.webhook_url,
            subject=event,
            payload=str(payload),
            status="skipped",
            error="Webhook disabled or missing URL",
        )

    body = build_webhook_body(config.webhook_url, event, payload)
    try:
        resp = httpx.post(config.webhook_url, json=body, timeout=15.0)
        resp.raise_for_status()
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=event,
            channel=NotificationLog.Channel.WEBHOOK,
            recipient=config.webhook_url,
            subject=event,
            payload=str(body),
            status="sent",
        )
    except Exception as exc:
        logger.warning("Failed to send webhook notification: %s", exc)
        return NotificationLog.objects.create(
            resource=resource,
            notification_type=event,
            channel=NotificationLog.Channel.WEBHOOK,
            recipient=config.webhook_url,
            subject=event,
            payload=str(body),
            status="failed",
            error=str(exc),
        )


def send_pre_shutdown_notifications(
    rule: GlobalRule | None = None,
    config: NotificationConfig | None = None,
    now: datetime | None = None,
) -> int:
    """Send pre-shutdown alerts for resources entering the notify_before_hours window."""
    now = now or timezone.now()
    rule = rule or get_or_create_global_rule()
    config = config or get_or_create_notification_config()
    dedup_since = now - timedelta(hours=max(1, int(rule.notify_before_hours or 12)))
    default_recipients = [r.strip() for r in config.default_recipients.split(",") if r.strip()]

    sent_count = 0
    for ev in evaluate_all_resources(rule=rule, now=now):
        if not ev.notify_due:
            continue
        already_sent = NotificationLog.objects.filter(
            resource=ev.resource,
            notification_type="pre_shutdown",
            sent_at__gte=dedup_since,
        ).exists()
        if already_sent:
            continue

        remaining_h = ev.remaining_seconds / 3600
        subject = f"[pmx-resources-saver] Aviso: {ev.resource.name or ev.resource.vmid} será desligada em breve"
        body = (
            f"O recurso VM/LXC {ev.resource.vmid} ({ev.resource.name}) "
            f"em {ev.resource.node} (owner: {ev.resource.owner}) "
            f"atingirá o limite de desligamento em aproximadamente {remaining_h:.1f} hora(s)."
        )

        recipients = list(default_recipients)
        if "@" in ev.resource.owner and ev.resource.owner not in recipients:
            recipients.append(ev.resource.owner)

        send_email_notification(
            config=config,
            recipients=recipients,
            subject=subject,
            body=body,
            notification_type="pre_shutdown",
            resource=ev.resource,
        )
        if config.webhook_enabled and config.webhook_url:
            send_webhook_notification(
                config=config,
                event="pre_shutdown",
                payload={
                    "vmid": ev.resource.vmid,
                    "name": ev.resource.name,
                    "owner": ev.resource.owner,
                    "remaining_hours": round(remaining_h, 1),
                },
                resource=ev.resource,
            )
        sent_count += 1

    return sent_count
