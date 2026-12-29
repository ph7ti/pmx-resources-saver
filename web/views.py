from __future__ import annotations

import csv
import io
import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, User
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime, parse_time

from capacity.analytics import evaluate_standby_resources, get_top_consumers
from capacity.service import get_growth_series, get_or_create_capacity_alert_config
from core.auth_backends import (
    get_or_create_auth_config,
    test_ldap_auth_provider,
    test_proxmox_auth_provider,
)
from core.auth_mfa import build_otpauth_uri, generate_totp_secret, verify_totp
from core.models import (
    ActionLog,
    AuditLog,
    CapacityAlertConfig,
    ClusterDailyCapacity,
    ExtensionToken,
    GlobalRule,
    NodeSnapshot,
    NotificationLog,
    ReportSchedule,
    Resource,
    ResourceRuleOverride,
    ResourceSpecChange,
    ScheduledDeletion,
    StorageSnapshot,
    TemporaryHold,
    UserMFA,
    WhitelistEntry,
)
from core.roles import ALL_ROLES, ensure_roles, get_user_role, is_admin, is_operator_or_admin
from notifications.service import (
    get_or_create_notification_config,
    send_email_notification,
    send_pre_shutdown_notifications,
    send_webhook_notification,
)
from proxmox.client import ProxmoxAPIError
from proxmox.collector import build_client_from_settings, run_collection
from proxmox.config_service import get_or_create_proxmox_config, test_proxmox_connection
from reports.generator import (
    ALLOWED_WINDOWS,
    build_report_rows,
    render_report_csv,
    render_report_html,
    render_report_pdf,
)
from rules.deletion import (
    build_extension_url,
    execute_due_deletions,
    review_extension_request,
    schedule_manual_deletion,
    submit_extension_request,
)
from rules.engine import evaluate_all_resources, get_or_create_global_rule
from rules.executor import execute_rule_cycle
from rules.whitelist_io import export_whitelist_data, import_whitelist_data


def _ctx(request, **extra):
    return {
        "user_role": get_user_role(request.user),
        "is_admin": is_admin(request.user),
        "is_operator": is_operator_or_admin(request.user),
        **extra,
    }


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        remember = request.POST.get("remember") == "on"
        user = authenticate(request, username=username, password=password)
        if user is not None:
            mfa = UserMFA.objects.filter(user=user, enabled=True).first()
            if mfa is not None:
                request.session["mfa_pending_user_id"] = user.id
                request.session["mfa_pending_backend"] = getattr(
                    user, "backend", "django.contrib.auth.backends.ModelBackend"
                )
                request.session["mfa_pending_remember"] = remember
                request.session["mfa_pending_next"] = request.GET.get("next") or "dashboard"
                return redirect("mfa-verify")
            login(request, user)
            # 10 min default; 14 days if "remember me" is checked
            request.session.set_expiry(14 * 86400 if remember else 600)
            AuditLog.objects.create(
                actor=user.username,
                action="login",
                entity="auth",
                after_state={"remember": remember, "mfa": False},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            return redirect(request.GET.get("next") or "dashboard")
        messages.error(request, "Usuário ou senha inválidos.")
    return render(request, "web/login.html")


def mfa_verify_view(request):
    user_id = request.session.get("mfa_pending_user_id")
    if not user_id:
        return redirect("login")
    user = get_object_or_404(User, pk=user_id)
    mfa = UserMFA.objects.filter(user=user, enabled=True).first()
    if mfa is None:
        return redirect("login")

    if request.method == "POST":
        code = request.POST.get("code", "")
        if verify_totp(mfa.secret, code):
            backend = request.session.pop(
                "mfa_pending_backend", "django.contrib.auth.backends.ModelBackend"
            )
            remember = bool(request.session.pop("mfa_pending_remember", False))
            next_url = request.session.pop("mfa_pending_next", "dashboard")
            request.session.pop("mfa_pending_user_id", None)
            login(request, user, backend=backend)
            request.session.set_expiry(14 * 86400 if remember else 600)
            AuditLog.objects.create(
                actor=user.username,
                action="login",
                entity="auth",
                after_state={"remember": remember, "mfa": True},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            return redirect(next_url)
        messages.error(request, "Código MFA inválido. Tente novamente.")

    return render(request, "web/mfa_verify.html", {"pending_username": user.username})


@login_required
def mfa_setup_view(request):
    mfa, created = UserMFA.objects.get_or_create(
        user=request.user,
        defaults={"secret": generate_totp_secret(), "enabled": False},
    )
    if request.method == "POST":
        action = request.POST.get("action", "enable")
        if action == "disable":
            mfa.enabled = False
            mfa.secret = generate_totp_secret()
            mfa.save(update_fields=["enabled", "secret", "updated_at"])
            AuditLog.objects.create(
                actor=request.user.username,
                action="mfa_disabled",
                entity="auth",
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, "MFA desativado.")
            return redirect("mfa-setup")

        if action == "enable":
            code = request.POST.get("code", "")
            if verify_totp(mfa.secret, code):
                mfa.enabled = True
                mfa.save(update_fields=["enabled", "updated_at"])
                AuditLog.objects.create(
                    actor=request.user.username,
                    action="mfa_enabled",
                    entity="auth",
                    ip_address=request.META.get("REMOTE_ADDR"),
                )
                messages.success(request, "MFA TOTP ativado com sucesso!")
            else:
                messages.error(request, "Código inválido. Confira o aplicativo autenticador e tente novamente.")
            return redirect("mfa-setup")

    otpauth_uri = build_otpauth_uri(mfa.secret, request.user.username)
    return render(
        request,
        "web/mfa_setup.html",
        _ctx(request, mfa=mfa, otpauth_uri=otpauth_uri),
    )


def logout_view(request):
    if request.user.is_authenticated:
        AuditLog.objects.create(
            actor=request.user.username,
            action="logout",
            entity="auth",
            ip_address=request.META.get("REMOTE_ADDR"),
        )
    logout(request)
    return redirect("login")


@login_required
def dashboard_view(request):
    rule = get_or_create_global_rule()
    evals = evaluate_all_resources(rule=rule)
    qs = Resource.objects.filter(present_in_cluster=True)
    eligible = [ev for ev in evals if ev.eligible]
    upcoming = [ev for ev in evals if ev.notify_due]

    return render(
        request,
        "web/dashboard.html",
        _ctx(
            request,
            rule=rule,
            total=qs.count(),
            running=qs.filter(status=Resource.Status.RUNNING).count(),
            stopped=qs.filter(status=Resource.Status.STOPPED).count(),
            paused=qs.filter(status=Resource.Status.PAUSED).count(),
            templates=qs.filter(is_template=True).count(),
            eligible_list=eligible[:25],
            eligible_count=len(eligible),
            upcoming_list=upcoming[:15],
            upcoming_count=len(upcoming),
        ),
    )


@login_required
def resources_view(request):
    if request.method == "POST":
        if not is_operator_or_admin(request.user):
            messages.error(request, "Permissão negada.")
            return redirect("resources")

        vmid = int(request.POST.get("vmid"))
        resource = get_object_or_404(Resource, vmid=vmid)
        action = request.POST.get("action", "")

        if action == "update_owner":
            new_owner = request.POST.get("owner", "").strip() or "desconhecido"
            old_owner = resource.owner
            resource.owner = new_owner
            resource.owner_manual = True
            resource.save(update_fields=["owner", "owner_manual"])
            AuditLog.objects.create(
                actor=request.user.username,
                action="update_owner",
                entity=resource.proxmox_id,
                before_state={"owner": old_owner},
                after_state={"owner": new_owner, "owner_manual": True},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, f"Owner de VM/LXC {vmid} atualizado para {new_owner}.")
        elif action == "hold":
            hours = int(request.POST.get("hours") or 24)
            reason = request.POST.get("reason", "").strip() or "Hold manual via GUI"
            hold = TemporaryHold.objects.create(
                resource=resource,
                until=timezone.now() + timedelta(hours=max(1, hours)),
                reason=reason,
                created_by=request.user.username,
            )
            AuditLog.objects.create(
                actor=request.user.username,
                action="manual_hold",
                entity=resource.proxmox_id,
                after_state={"until": hold.until.isoformat(), "reason": reason},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, f"Hold temporário aplicado em {vmid} por {hours}h.")
        elif action in ("start", "shutdown", "stop"):
            try:
                client = build_client_from_settings()
                if action == "start":
                    upid = client.start_resource(resource.node, resource.resource_type, resource.vmid)
                elif action == "shutdown":
                    upid = client.shutdown_resource(
                        resource.node,
                        resource.resource_type,
                        resource.vmid,
                        timeout=get_or_create_global_rule().shutdown_timeout_sec,
                    )
                else:
                    upid = client.stop_resource(resource.node, resource.resource_type, resource.vmid)
                ActionLog.objects.create(
                    resource=resource,
                    vmid=resource.vmid,
                    action=action,
                    actor=request.user.username,
                    source=ActionLog.Source.MANUAL,
                    reason="Ação manual via GUI",
                    status="OK",
                    upid=upid,
                )
                AuditLog.objects.create(
                    actor=request.user.username,
                    action=f"manual_{action}",
                    entity=resource.proxmox_id,
                    after_state={"upid": upid},
                    ip_address=request.META.get("REMOTE_ADDR"),
                )
                messages.success(request, f"Ação '{action}' enviada para {vmid}.")
            except ProxmoxAPIError as exc:
                messages.error(request, f"Erro ao executar '{action}' em {vmid}: {exc}")
        return redirect("resources")

    rule = get_or_create_global_rule()
    eval_map = {ev.resource.id: ev for ev in evaluate_all_resources(rule=rule)}
    qs = Resource.objects.select_related("counter").filter(present_in_cluster=True)

    status_filter = request.GET.get("status", "").strip()
    type_filter = request.GET.get("type", "").strip()
    rule_filter = request.GET.get("rule", "").strip()
    query = request.GET.get("q", "").strip()
    if status_filter:
        qs = qs.filter(status=status_filter)
    if type_filter:
        qs = qs.filter(resource_type=type_filter)
    if query:
        qs = qs.filter(name__icontains=query) | qs.filter(owner__icontains=query)

    rows = [(r, eval_map.get(r.id)) for r in qs.order_by("vmid")]
    if rule_filter == "eligible":
        rows = [(r, ev) for r, ev in rows if ev and ev.eligible]
    elif rule_filter == "not_eligible":
        rows = [(r, ev) for r, ev in rows if not (ev and ev.eligible)]
    elif rule_filter == "notify_due":
        rows = [(r, ev) for r, ev in rows if ev and ev.notify_due]
    elif rule_filter in ("whitelist", "hold", "override", "global", "template", "stopped"):
        rows = [(r, ev) for r, ev in rows if ev and ev.source == rule_filter]

    return render(
        request,
        "web/resources.html",
        _ctx(
            request,
            rows=rows,
            status_filter=status_filter,
            type_filter=type_filter,
            rule_filter=rule_filter,
            query=query,
        ),
    )


@login_required
def rules_view(request):
    rule = get_or_create_global_rule()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem alterar regras.")
            return redirect("rules")

        action = request.POST.get("action", "save")
        if action == "collect":
            try:
                res = run_collection()
                messages.success(
                    request,
                    f"Coleta concluída: seen={res.resources_seen}, snapshots={res.snapshots_created}, tasks={res.tasks_processed}.",
                )
            except ProxmoxAPIError as exc:
                messages.error(request, f"Erro na coleta: {exc}")
            return redirect("rules")

        if action == "dry_run":
            summary = execute_rule_cycle(dry_run=True, force=True)
            messages.success(
                request,
                f"Dry-run concluído: evaluated={summary.evaluated}, eligible={summary.eligible}, notify_due={summary.notify_due}.",
            )
            return redirect("rules")

        rule.default_max_days = max(1, int(request.POST.get("default_max_days") or 3))
        rule.schedule_mode = request.POST.get("schedule_mode", GlobalRule.ScheduleMode.FIXED_TIME)
        parsed_time = parse_time(request.POST.get("schedule_time") or "23:00")
        if parsed_time:
            rule.schedule_time = parsed_time
        rule.checks_per_day = max(1, int(request.POST.get("checks_per_day") or 4))
        ws = parse_time(request.POST.get("window_start") or "00:00")
        we = parse_time(request.POST.get("window_end") or "23:59")
        if ws:
            rule.window_start = ws
        if we:
            rule.window_end = we
        rule.collector_interval_min = max(1, int(request.POST.get("collector_interval_min") or 5))
        rule.shutdown_timeout_sec = max(10, int(request.POST.get("shutdown_timeout_sec") or 120))
        rule.notify_before_hours = max(0, int(request.POST.get("notify_before_hours") or 12))
        rule.retry_max_attempts = max(1, int(request.POST.get("retry_max_attempts") or 5))
        rule.retry_interval_min = max(1, int(request.POST.get("retry_interval_min") or 30))
        rule.dry_run = request.POST.get("dry_run") == "on"

        # Standby auto-shutdown settings
        rule.standby_enabled = request.POST.get("standby_enabled") == "on"
        try:
            rule.standby_cpu_threshold_pct = max(0.5, min(100.0, float(request.POST.get("standby_cpu_threshold_pct") or 5.0)))
        except ValueError:
            rule.standby_cpu_threshold_pct = 5.0
        rule.standby_min_hours = max(1, int(request.POST.get("standby_min_hours") or 24))

        # Auto-deletion settings
        rule.auto_delete_enabled = request.POST.get("auto_delete_enabled") == "on"
        rule.auto_delete_after_stopped_days = max(1, int(request.POST.get("auto_delete_after_stopped_days") or 30))
        rule.auto_delete_notice_days = max(1, int(request.POST.get("auto_delete_notice_days") or 7))
        rule.auto_delete_purge = request.POST.get("auto_delete_purge") == "on"
        rule.auto_delete_destroy_unreferenced = request.POST.get("auto_delete_destroy_unreferenced") == "on"
        rule.public_base_url = request.POST.get("public_base_url", "").strip()

        rule.save()
        AuditLog.objects.create(
            actor=request.user.username,
            action="update_global_rule",
            entity="global_rule",
            after_state={
                "default_max_days": rule.default_max_days,
                "dry_run": rule.dry_run,
                "schedule_mode": rule.schedule_mode,
                "standby_enabled": rule.standby_enabled,
                "standby_cpu_threshold_pct": rule.standby_cpu_threshold_pct,
                "standby_min_hours": rule.standby_min_hours,
                "auto_delete_enabled": rule.auto_delete_enabled,
                "auto_delete_after_stopped_days": rule.auto_delete_after_stopped_days,
                "auto_delete_notice_days": rule.auto_delete_notice_days,
            },
            ip_address=request.META.get("REMOTE_ADDR"),
        )
        messages.success(request, "Regras globais salvas com sucesso.")
        return redirect("rules")

    return render(request, "web/rules.html", _ctx(request, rule=rule))


@login_required
def whitelist_view(request):
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem editar a whitelist.")
            return redirect("whitelist")

        action = request.POST.get("action", "create")
        if action == "delete":
            entry = get_object_or_404(WhitelistEntry, pk=request.POST.get("id"))
            entry.delete()
            messages.success(request, "Entrada removida da whitelist.")
        elif action == "import":
            content = request.POST.get("content", "")
            fmt = request.POST.get("format", "auto")
            try:
                created = import_whitelist_data(content, fmt=fmt, created_by=request.user.username)
                messages.success(request, f"{len(created)} entrada(s) importada(s).")
            except Exception as exc:
                messages.error(request, f"Erro ao importar: {exc}")
        else:
            vmid_start = int(request.POST.get("vmid_start"))
            raw_end = request.POST.get("vmid_end", "").strip()
            vmid_end = int(raw_end) if raw_end else None
            justification = request.POST.get("justification", "").strip()
            expires_raw = request.POST.get("expires_at", "").strip()
            expires_at = parse_datetime(expires_raw) or (timezone.now() + timedelta(days=30))
            if timezone.is_naive(expires_at):
                expires_at = timezone.make_aware(expires_at)
            WhitelistEntry.objects.create(
                scope=WhitelistEntry.Scope.RANGE if vmid_end else WhitelistEntry.Scope.SINGLE,
                vmid_start=vmid_start,
                vmid_end=vmid_end,
                justification=justification or "Sem justificativa",
                expires_at=expires_at,
                created_by=request.user.username,
            )
            messages.success(request, "Entrada adicionada à whitelist.")
        return redirect("whitelist")

    entries = WhitelistEntry.objects.all().order_by("vmid_start", "-expires_at")
    resources = Resource.objects.filter(present_in_cluster=True).order_by("vmid")
    return render(request, "web/whitelist.html", _ctx(request, entries=entries, resources=resources))


@login_required
def whitelist_export_view(request):
    fmt = request.GET.get("format", "yaml")
    payload = export_whitelist_data(fmt=fmt)
    content_type = "application/json" if fmt == "json" else "application/x-yaml"
    ext = "json" if fmt == "json" else "yaml"
    resp = HttpResponse(payload, content_type=content_type)
    resp["Content-Disposition"] = f'attachment; filename="whitelist.{ext}"'
    return resp


@login_required
def overrides_view(request):
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem editar overrides.")
            return redirect("overrides")
        if request.POST.get("action") == "delete":
            get_object_or_404(ResourceRuleOverride, pk=request.POST.get("id")).delete()
            messages.success(request, "Override removido.")
        else:
            vmid = int(request.POST.get("vmid"))
            resource = get_object_or_404(Resource, vmid=vmid)
            max_days = max(1, int(request.POST.get("max_days_override") or 7))
            note = request.POST.get("note", "").strip()
            ResourceRuleOverride.objects.update_or_create(
                resource=resource,
                defaults={"max_days_override": max_days, "note": note, "updated_by": request.user.username},
            )
            messages.success(request, f"Override salvo para VM/LXC {vmid}: {max_days} dia(s).")
        return redirect("overrides")

    overrides = ResourceRuleOverride.objects.select_related("resource").order_by("resource__vmid")
    resources = Resource.objects.filter(present_in_cluster=True).order_by("vmid")
    return render(request, "web/overrides.html", _ctx(request, overrides=overrides, resources=resources))


@login_required
def holds_view(request):
    if request.method == "POST":
        if not is_operator_or_admin(request.user):
            messages.error(request, "Permissão negada.")
            return redirect("holds")
        if request.POST.get("action") == "delete":
            get_object_or_404(TemporaryHold, pk=request.POST.get("id")).delete()
            messages.success(request, "Hold removido.")
        else:
            vmid = int(request.POST.get("vmid"))
            resource = get_object_or_404(Resource, vmid=vmid)
            hours = max(1, int(request.POST.get("hours") or 24))
            reason = request.POST.get("reason", "").strip() or "Hold manual"
            TemporaryHold.objects.create(
                resource=resource,
                until=timezone.now() + timedelta(hours=hours),
                reason=reason,
                created_by=request.user.username,
            )
            messages.success(request, f"Hold criado para {vmid} por {hours}h.")
        return redirect("holds")

    holds = TemporaryHold.objects.select_related("resource").order_by("-until")
    resources = Resource.objects.filter(present_in_cluster=True).order_by("vmid")
    return render(request, "web/holds.html", _ctx(request, holds=holds, resources=resources))


AUDIT_PAGE_SIZES = (20, 50, 100, 200, 500)


def _parse_per_page(raw: str | None, default: int = 20) -> int:
    try:
        val = int(raw or default)
        return val if val in AUDIT_PAGE_SIZES else default
    except (TypeError, ValueError):
        return default


@login_required
def audit_view(request):
    per_page = _parse_per_page(request.GET.get("per_page"), default=20)
    audit_page_num = request.GET.get("audit_page") or 1
    action_page_num = request.GET.get("action_page") or 1

    audit_page = Paginator(AuditLog.objects.all().order_by("-timestamp"), per_page).get_page(audit_page_num)
    action_page = Paginator(ActionLog.objects.all().order_by("-timestamp"), per_page).get_page(action_page_num)

    return render(
        request,
        "web/audit.html",
        _ctx(
            request,
            audit_logs=audit_page,
            action_logs=action_page,
            per_page=per_page,
            page_sizes=AUDIT_PAGE_SIZES,
        ),
    )


@login_required
def audit_export_view(request):
    target = request.GET.get("target", "audit").strip().lower()
    fmt = request.GET.get("format", "csv").strip().lower()
    limit = _parse_per_page(request.GET.get("limit"), default=500)

    if target == "actions":
        rows = list(ActionLog.objects.all().order_by("-timestamp")[:limit])
        if fmt == "json":
            payload = [
                {
                    "timestamp": l.timestamp.isoformat(),
                    "vmid": l.vmid,
                    "action": l.action,
                    "actor": l.actor,
                    "source": l.source,
                    "status": l.status,
                    "reason": l.reason,
                    "upid": l.upid,
                }
                for l in rows
            ]
            resp = HttpResponse(json.dumps(payload, indent=2, ensure_ascii=False), content_type="application/json")
            resp["Content-Disposition"] = 'attachment; filename="historico_acoes.json"'
            return resp
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["timestamp", "vmid", "action", "actor", "source", "status", "reason", "upid"])
        for l in rows:
            w.writerow([l.timestamp.isoformat(), l.vmid, l.action, l.actor, l.source, l.status, l.reason, l.upid])
        resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="historico_acoes.csv"'
        return resp

    rows = list(AuditLog.objects.all().order_by("-timestamp")[:limit])
    if fmt == "json":
        payload = [
            {
                "timestamp": a.timestamp.isoformat(),
                "actor": a.actor,
                "action": a.action,
                "entity": a.entity,
                "ip_address": a.ip_address,
                "before_state": a.before_state,
                "after_state": a.after_state,
            }
            for a in rows
        ]
        resp = HttpResponse(json.dumps(payload, indent=2, ensure_ascii=False), content_type="application/json")
        resp["Content-Disposition"] = 'attachment; filename="auditoria_servico.json"'
        return resp
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["timestamp", "actor", "action", "entity", "ip_address", "before_state", "after_state"])
    for a in rows:
        w.writerow([a.timestamp.isoformat(), a.actor, a.action, a.entity, a.ip_address or "", json.dumps(a.before_state), json.dumps(a.after_state)])
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="auditoria_servico.csv"'
    return resp


@login_required
def reports_view(request):
    notif_cfg = get_or_create_notification_config()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem gerenciar agendamentos e notificações.")
            return redirect("reports")

        action = request.POST.get("action", "create_schedule")
        if action == "delete_schedule":
            get_object_or_404(ReportSchedule, pk=request.POST.get("id")).delete()
            messages.success(request, "Agendamento removido.")
        elif action == "save_notifications":
            notif_cfg.smtp_enabled = request.POST.get("smtp_enabled") == "on"
            notif_cfg.smtp_host = request.POST.get("smtp_host", "").strip()
            notif_cfg.smtp_port = int(request.POST.get("smtp_port") or 587)
            notif_cfg.smtp_use_tls = request.POST.get("smtp_use_tls") == "on"
            notif_cfg.smtp_user = request.POST.get("smtp_user", "").strip()
            pwd = request.POST.get("smtp_password", "").strip()
            if pwd:
                notif_cfg.smtp_password = pwd
            notif_cfg.smtp_from = request.POST.get("smtp_from", "").strip()
            notif_cfg.default_recipients = request.POST.get("default_recipients", "").strip()
            notif_cfg.webhook_enabled = request.POST.get("webhook_enabled") == "on"
            notif_cfg.webhook_url = request.POST.get("webhook_url", "").strip()
            notif_cfg.save()
            messages.success(request, "Configurações de notificação salvas.")
        elif action == "send_pre_shutdown":
            count = send_pre_shutdown_notifications()
            messages.success(request, f"Notificações prévias processadas: {count}.")
        elif action == "test_smtp":
            recipients = [r.strip() for r in notif_cfg.default_recipients.split(",") if r.strip()]
            log = send_email_notification(
                config=notif_cfg,
                recipients=recipients,
                subject="[pmx-resources-saver] Teste de SMTP",
                body="Este é um e-mail de teste enviado pela tela de Configurações de Notificação do pmx-resources-saver.",
                notification_type="test_smtp",
            )
            if log.status == "sent":
                messages.success(request, f"SMTP OK — e-mail de teste enviado para {', '.join(recipients)}.")
            else:
                messages.error(request, f"Falha no teste SMTP ({log.status}): {log.error}")
        elif action == "test_webhook":
            log = send_webhook_notification(
                config=notif_cfg,
                event="test_webhook",
                payload={"message": "Teste de webhook enviado pelo pmx-resources-saver."},
            )
            if log.status == "sent":
                messages.success(request, f"Webhook OK — enviado para {notif_cfg.webhook_url}.")
            else:
                messages.error(request, f"Falha no teste Webhook ({log.status}): {log.error}")
        else:
            run_time = parse_time(request.POST.get("run_time") or "08:00")
            ReportSchedule.objects.create(
                name=request.POST.get("name", "").strip() or "Relatório",
                periodicity=request.POST.get("periodicity", ReportSchedule.Periodicity.WEEKLY),
                weekdays=request.POST.get("weekdays", "0").strip() or "0",
                nth_week=int(request.POST.get("nth_week") or 1),
                run_time=run_time or "08:00:00",
                window_days=int(request.POST.get("window_days") or 7),
                format=request.POST.get("format", ReportSchedule.Format.HTML),
                recipients=request.POST.get("recipients", "").strip(),
                enabled=True,
                created_by=request.user.username,
            )
            messages.success(request, "Agendamento de relatório criado.")
        return redirect("reports")

    schedules = ReportSchedule.objects.all().order_by("-created_at")
    recent_notifs = NotificationLog.objects.all().order_by("-sent_at")[:25]
    return render(
        request,
        "web/reports.html",
        _ctx(
            request,
            windows=ALLOWED_WINDOWS,
            schedules=schedules,
            notif_cfg=notif_cfg,
            recent_notifs=recent_notifs,
        ),
    )


@login_required
def report_download_view(request):
    window_days = int(request.GET.get("window_days") or 7)
    fmt = request.GET.get("format", "html").strip().lower()
    rows = build_report_rows(window_days=window_days)

    if fmt == "csv":
        content = render_report_csv(rows)
        resp = HttpResponse(content, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="relatorio_{window_days}d.csv"'
        return resp
    if fmt == "pdf":
        content = render_report_pdf(rows, window_days=window_days)
        resp = HttpResponse(content, content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="relatorio_{window_days}d.pdf"'
        return resp
    html = render_report_html(rows, window_days=window_days)
    return HttpResponse(html, content_type="text/html; charset=utf-8")


@login_required
def settings_view(request):
    cfg = get_or_create_proxmox_config()
    auth_cfg = get_or_create_auth_config()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem alterar as configurações do cluster.")
            return redirect("settings")

        action = request.POST.get("action", "save")
        if action == "save_auth":
            auth_cfg.proxmox_auth_enabled = request.POST.get("proxmox_auth_enabled") == "on"
            auth_cfg.proxmox_default_realm = request.POST.get("proxmox_default_realm", "pve").strip() or "pve"
            auth_cfg.proxmox_default_role = request.POST.get("proxmox_default_role", "viewer").strip() or "viewer"
            auth_cfg.ldap_enabled = request.POST.get("ldap_enabled") == "on"
            auth_cfg.ldap_host = request.POST.get("ldap_host", "").strip()
            auth_cfg.ldap_port = max(1, int(request.POST.get("ldap_port") or 389))
            auth_cfg.ldap_use_ssl = request.POST.get("ldap_use_ssl") == "on"
            auth_cfg.ldap_bind_dn = request.POST.get("ldap_bind_dn", "").strip()
            bind_pwd = request.POST.get("ldap_bind_password", "").strip()
            if bind_pwd:
                auth_cfg.ldap_bind_password = bind_pwd
            auth_cfg.ldap_base_dn = request.POST.get("ldap_base_dn", "").strip()
            auth_cfg.ldap_user_filter = (
                request.POST.get("ldap_user_filter", "").strip() or "(sAMAccountName={username})"
            )
            auth_cfg.ldap_default_role = request.POST.get("ldap_default_role", "viewer").strip() or "viewer"
            auth_cfg.save()
            AuditLog.objects.create(
                actor=request.user.username,
                action="update_auth_providers",
                entity="auth_provider_config",
                after_state={
                    "proxmox_auth_enabled": auth_cfg.proxmox_auth_enabled,
                    "ldap_enabled": auth_cfg.ldap_enabled,
                    "ldap_host": auth_cfg.ldap_host,
                },
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, "Provedores de autenticação atualizados.")
            return redirect("settings")

        if action == "test_proxmox_auth":
            ok, msg = test_proxmox_auth_provider(auth_cfg)
            AuditLog.objects.create(
                actor=request.user.username,
                action="test_proxmox_auth",
                entity="auth_provider_config",
                after_state={"ok": ok, "message": msg},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, msg) if ok else messages.error(request, msg)
            return redirect("settings")

        if action == "test_ldap_auth":
            ok, msg = test_ldap_auth_provider(auth_cfg)
            AuditLog.objects.create(
                actor=request.user.username,
                action="test_ldap_auth",
                entity="auth_provider_config",
                after_state={"ok": ok, "message": msg},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, msg) if ok else messages.error(request, msg)
            return redirect("settings")

        if action in ("save", "save_and_test"):
            cfg.host = request.POST.get("host", "").strip()
            cfg.port = max(1, int(request.POST.get("port") or 8006))
            cfg.token_id = request.POST.get("token_id", "").strip()
            new_secret = request.POST.get("token_secret", "").strip()
            if new_secret:
                cfg.token_secret = new_secret
            cfg.verify_ssl = request.POST.get("verify_ssl") == "on"
            cfg.timeout_sec = max(2.0, float(request.POST.get("timeout_sec") or 15.0))
            cfg.save()
            AuditLog.objects.create(
                actor=request.user.username,
                action="update_proxmox_config",
                entity="proxmox_config",
                after_state={
                    "host": cfg.host,
                    "port": cfg.port,
                    "token_id": cfg.token_id,
                    "verify_ssl": cfg.verify_ssl,
                    "timeout_sec": cfg.timeout_sec,
                    "secret_updated": bool(new_secret),
                },
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            if action == "save":
                messages.success(request, "Configurações do cluster Proxmox salvas.")

        if action in ("test", "save_and_test"):
            result = test_proxmox_connection(cfg=cfg)
            AuditLog.objects.create(
                actor=request.user.username,
                action="test_proxmox_connection",
                entity="proxmox_config",
                after_state={"ok": result.ok, "message": result.message},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            if result.ok:
                messages.success(request, result.message)
            else:
                messages.error(request, result.message)

        if action == "collect":
            try:
                res = run_collection()
                messages.success(
                    request,
                    f"Coleta concluída: seen={res.resources_seen}, snapshots={res.snapshots_created}, tasks={res.tasks_processed}.",
                )
            except ProxmoxAPIError as exc:
                messages.error(request, f"Erro na coleta: {exc}")

        return redirect("settings")

    return render(
        request,
        "web/settings.html",
        _ctx(
            request,
            cfg=cfg,
            has_secret=bool(cfg.token_secret),
            auth_cfg=auth_cfg,
            has_ldap_secret=bool(auth_cfg.ldap_bind_password),
        ),
    )


@login_required
def users_view(request):
    ensure_roles()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem gerenciar usuários e roles.")
            return redirect("users")

        target_user = get_object_or_404(User, pk=request.POST.get("user_id"))
        action = request.POST.get("action", "update_role")

        if action == "update_role":
            new_role = request.POST.get("role", "").strip()
            if new_role not in ALL_ROLES:
                messages.error(request, "Role inválida.")
                return redirect("users")
            old_role = get_user_role(target_user)
            target_user.groups.remove(*Group.objects.filter(name__in=ALL_ROLES))
            target_user.groups.add(Group.objects.get(name=new_role))
            AuditLog.objects.create(
                actor=request.user.username,
                action="update_user_role",
                entity=f"user:{target_user.username}",
                before_state={"role": old_role},
                after_state={"role": new_role},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, f"Role de '{target_user.username}' alterada para '{new_role}'.")
        elif action == "toggle_active":
            if target_user.id == request.user.id:
                messages.error(request, "Você não pode desativar sua própria conta.")
                return redirect("users")
            target_user.is_active = not target_user.is_active
            target_user.save(update_fields=["is_active"])
            AuditLog.objects.create(
                actor=request.user.username,
                action="toggle_user_active",
                entity=f"user:{target_user.username}",
                after_state={"is_active": target_user.is_active},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            state_label = "ativado" if target_user.is_active else "desativado"
            messages.success(request, f"Usuário '{target_user.username}' {state_label}.")

        return redirect("users")

    users_qs = User.objects.prefetch_related("groups").select_related("mfa").order_by("username")
    user_rows = [
        {
            "user": u,
            "role": get_user_role(u),
            "mfa_enabled": bool(hasattr(u, "mfa") and u.mfa.enabled),
            "is_external": not u.has_usable_password(),
        }
        for u in users_qs
    ]
    return render(
        request,
        "web/users.html",
        _ctx(request, user_rows=user_rows, roles=ALL_ROLES),
    )


@login_required
def help_view(request):
    return render(request, "web/help.html", _ctx(request))


def _build_svg_chart(
    series: list[dict],
    key: str,
    ref_value: float = 0.0,
    width: int = 640,
    height: int = 160,
    pad_x: int = 20,
    pad_y: int = 18,
) -> dict:
    if not series:
        return {"polyline": "", "dots": [], "ref_value": ref_value, "ref_y": None}

    values = [float(p[key]) for p in series]
    vmax = max(values + ([ref_value] if ref_value > 0 else []))
    vmin = 0.0
    span = vmax - vmin if vmax > 0 else 1.0
    usable_w = width - 2 * pad_x
    usable_h = height - 2 * pad_y

    dots = []
    pts = []
    n = len(series)
    for idx, p in enumerate(series):
        val = float(p[key])
        x = (pad_x + usable_w / 2) if n == 1 else (pad_x + (usable_w * idx / (n - 1)))
        y = (height - pad_y) - ((val - vmin) / span * usable_h)
        pts.append(f"{x:.1f},{y:.1f}")
        pct = round((val / ref_value) * 100.0, 1) if ref_value > 0 else None
        dots.append(
            {
                "x": f"{x:.1f}",
                "y": f"{y:.1f}",
                "date": p["date"],
                "value": p[key],
                "pct": pct,
            }
        )

    polyline = f"{pad_x},{dots[0]['y']} {width - pad_x},{dots[0]['y']}" if n == 1 else " ".join(pts)
    ref_y = None
    if ref_value > 0:
        ry = (height - pad_y) - ((ref_value - vmin) / span * usable_h)
        ref_y = f"{ry:.1f}"

    return {
        "polyline": polyline,
        "dots": dots,
        "ref_value": round(ref_value, 1),
        "ref_y": ref_y,
    }


@login_required
def capacity_view(request):
    alert_cfg = get_or_create_capacity_alert_config()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem alterar limites de superalocação.")
            return redirect("capacity")
        alert_cfg.enabled = request.POST.get("enabled") == "on"
        try:
            alert_cfg.max_node_cpu_pct = max(1.0, min(100.0, float(request.POST.get("max_node_cpu_pct") or 50.0)))
        except ValueError:
            alert_cfg.max_node_cpu_pct = 50.0
        try:
            alert_cfg.max_node_ram_pct = max(1.0, min(100.0, float(request.POST.get("max_node_ram_pct") or 50.0)))
        except ValueError:
            alert_cfg.max_node_ram_pct = 50.0
        try:
            alert_cfg.max_storage_pct = max(1.0, min(100.0, float(request.POST.get("max_storage_pct") or 40.0)))
        except ValueError:
            alert_cfg.max_storage_pct = 40.0
        alert_cfg.save()
        AuditLog.objects.create(
            actor=request.user.username,
            action="update_capacity_alert_config",
            entity="capacity_alert_config",
            after_state={
                "enabled": alert_cfg.enabled,
                "max_node_cpu_pct": alert_cfg.max_node_cpu_pct,
                "max_node_ram_pct": alert_cfg.max_node_ram_pct,
                "max_storage_pct": alert_cfg.max_storage_pct,
            },
            ip_address=request.META.get("REMOTE_ADDR"),
        )
        messages.success(request, "Limites de alerta de superalocação salvos com sucesso.")
        return redirect("capacity")

    try:
        days = int(request.GET.get("days", 30))
    except ValueError:
        days = 30
    if days not in (30, 90, 365):
        days = 30
    selected_node = request.GET.get("node", "__cluster__").strip() or "__cluster__"
    alerts_only = request.GET.get("alerts_only") == "1"

    available_nodes = sorted(
        set(ClusterDailyCapacity.objects.exclude(node="__cluster__").values_list("node", flat=True))
        | set(NodeSnapshot.objects.values_list("node", flat=True))
    )
    series = get_growth_series(days=days, node=selected_node)

    # Latest Node & Storage snapshots (needed for tables and physical reference lines)
    latest_nodes = {}
    for ns in NodeSnapshot.objects.order_by("-collected_at")[:200]:
        if ns.node not in latest_nodes:
            latest_nodes[ns.node] = {
                "node": ns.node,
                "status": ns.status,
                "maxcpu": ns.maxcpu,
                "cpu_pct": round(ns.used_cpu_pct, 1),
                "mem_used_gb": round(ns.used_mem / (1024 ** 3), 1),
                "maxmem_gb": round(ns.maxmem / (1024 ** 3), 1),
                "mem_pct": round((ns.used_mem / ns.maxmem) * 100.0, 1) if ns.maxmem else 0.0,
                "collected_at": ns.collected_at,
            }

    latest_storages = {}
    for st in StorageSnapshot.objects.order_by("-collected_at")[:300]:
        key = (st.node, st.storage)
        if key not in latest_storages:
            latest_storages[key] = {
                "node": st.node,
                "storage": st.storage,
                "storage_type": st.plugintype,
                "used_gb": round(st.used_disk / (1024 ** 3), 1),
                "total_gb": round(st.maxdisk / (1024 ** 3), 1),
                "used_pct": round((st.used_disk / st.maxdisk) * 100.0, 1) if st.maxdisk else 0.0,
                "shared": st.shared,
            }

    # Physical capacity reference for selected scope (cluster or single node)
    if selected_node == "__cluster__":
        ref_vcpu = float(sum(n["maxcpu"] for n in latest_nodes.values()))
        ref_ram_gb = float(sum(n["maxmem_gb"] for n in latest_nodes.values()))
        seen_shared: set[str] = set()
        ref_disk_gb = 0.0
        for s in latest_storages.values():
            if s["shared"]:
                if s["storage"] in seen_shared:
                    continue
                seen_shared.add(s["storage"])
            ref_disk_gb += float(s["total_gb"])
    else:
        n_info = latest_nodes.get(selected_node)
        ref_vcpu = float(n_info["maxcpu"]) if n_info else 0.0
        ref_ram_gb = float(n_info["maxmem_gb"]) if n_info else 0.0
        ref_disk_gb = float(
            sum(s["total_gb"] for s in latest_storages.values() if s["node"] == selected_node)
        )

    vcpu_chart = _build_svg_chart(series, "vcpu", ref_value=ref_vcpu)
    ram_chart = _build_svg_chart(series, "ram_gb", ref_value=ref_ram_gb)
    disk_chart = _build_svg_chart(series, "disk_gb", ref_value=ref_disk_gb)

    chart_meta = {
        "has_data": len(series) > 0,
        "first_date": series[0]["date"] if series else "-",
        "last_date": series[-1]["date"] if series else "-",
        "latest_vcpu": series[-1]["vcpu"] if series else 0,
        "latest_ram_gb": series[-1]["ram_gb"] if series else 0.0,
        "latest_disk_gb": series[-1]["disk_gb"] if series else 0.0,
        "latest_count": series[-1]["count"] if series else 0,
        "delta_vcpu": (series[-1]["vcpu"] - series[0]["vcpu"]) if len(series) >= 2 else 0,
        "delta_ram_gb": round(series[-1]["ram_gb"] - series[0]["ram_gb"], 1) if len(series) >= 2 else 0.0,
        "delta_disk_gb": round(series[-1]["disk_gb"] - series[0]["disk_gb"], 1) if len(series) >= 2 else 0.0,
        "vcpu_chart": vcpu_chart,
        "ram_chart": ram_chart,
        "disk_chart": disk_chart,
    }

    changes_qs = ResourceSpecChange.objects.all()
    if alerts_only:
        changes_qs = changes_qs.filter(alert_triggered=True)
    changes_rows = []
    for ch in changes_qs[:100]:
        changes_rows.append(
            {
                "obj": ch,
                "old_ram_gb": round(ch.old_maxmem / (1024 ** 3), 1),
                "new_ram_gb": round(ch.new_maxmem / (1024 ** 3), 1),
                "old_disk_gb": round(ch.old_maxdisk / (1024 ** 3), 1),
                "new_disk_gb": round(ch.new_maxdisk / (1024 ** 3), 1),
            }
        )

    return render(
        request,
        "web/capacity.html",
        _ctx(
            request,
            alert_cfg=alert_cfg,
            days=days,
            selected_node=selected_node,
            alerts_only=alerts_only,
            available_nodes=available_nodes,
            series=series,
            chart_meta=chart_meta,
            nodes=sorted(latest_nodes.values(), key=lambda x: x["node"]),
            storages=sorted(latest_storages.values(), key=lambda x: (x["node"], x["storage"])),
            changes_rows=changes_rows,
        ),
    )


@login_required
def consumption_view(request):
    group_by = request.GET.get("group_by", request.POST.get("group_by", "node")).strip().lower()
    if group_by not in ("node", "owner", "tags"):
        group_by = "node"

    if request.method == "POST":
        if not is_operator_or_admin(request.user):
            messages.error(request, "Permissão insuficiente para executar ações em recursos.")
            return redirect(f"/consumption/?group_by={group_by}")
        action = request.POST.get("action", "")
        vmid = int(request.POST.get("vmid") or 0)
        resource = get_object_or_404(Resource, vmid=vmid)
        if action == "hold":
            hours = max(1, int(request.POST.get("hours") or 24))
            hold = TemporaryHold.objects.create(
                resource=resource,
                until=timezone.now() + timedelta(hours=hours),
                reason="Hold rápido via Consumo & Standby",
                created_by=request.user.username,
            )
            AuditLog.objects.create(
                actor=request.user.username,
                action="manual_hold",
                entity=resource.proxmox_id,
                after_state={"until": hold.until.isoformat(), "reason": hold.reason},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, f"Hold de {hours}h aplicado em VM/LXC {vmid}.")
        elif action == "shutdown":
            try:
                client = build_client_from_settings()
                upid = client.shutdown_resource(
                    resource.node,
                    resource.resource_type,
                    resource.vmid,
                    timeout=get_or_create_global_rule().shutdown_timeout_sec,
                )
                ActionLog.objects.create(
                    resource=resource,
                    vmid=resource.vmid,
                    action="shutdown",
                    actor=request.user.username,
                    source=ActionLog.Source.MANUAL,
                    reason="Shutdown rápido via Consumo & Standby",
                    status="OK",
                    upid=upid,
                )
                AuditLog.objects.create(
                    actor=request.user.username,
                    action="manual_shutdown",
                    entity=resource.proxmox_id,
                    after_state={"upid": upid},
                    ip_address=request.META.get("REMOTE_ADDR"),
                )
                messages.success(request, f"Shutdown enviado para VM/LXC {vmid}.")
            except ProxmoxAPIError as exc:
                messages.error(request, f"Erro ao desligar VM/LXC {vmid}: {exc}")
        return redirect(f"/consumption/?group_by={group_by}")

    groups = get_top_consumers(group_by=group_by)
    rule = get_or_create_global_rule()
    standby_map = evaluate_standby_resources(rule=rule)
    standby_rows = sorted(
        standby_map.values(),
        key=lambda s: (not s.in_standby, s.avg_cpu_pct, -s.hours_observed),
    )
    standby_count = sum(1 for s in standby_rows if s.in_standby)
    total_groups = len(groups)
    total_vcpu = sum(g["total_vcpu"] for g in groups) if group_by != "tags" else sum(
        r.maxcpu for r in Resource.objects.filter(present_in_cluster=True, is_template=False)
    )
    total_ram_alloc = round(
        sum(r.maxmem for r in Resource.objects.filter(present_in_cluster=True, is_template=False)) / (1024 ** 3),
        1,
    )

    return render(
        request,
        "web/consumption.html",
        _ctx(
            request,
            group_by=group_by,
            groups=groups,
            standby_rows=standby_rows,
            standby_count=standby_count,
            total_groups=total_groups,
            total_vcpu=total_vcpu,
            total_ram_alloc=total_ram_alloc,
            rule=rule,
        ),
    )


@login_required
def deletions_view(request):
    rule = get_or_create_global_rule()
    if request.method == "POST":
        if not is_admin(request.user):
            messages.error(request, "Apenas administradores podem gerenciar exclusões programadas.")
            return redirect("deletions")

        action = request.POST.get("action", "schedule")
        if action == "schedule":
            raw_vmids = request.POST.getlist("vmids")
            raw_date = request.POST.get("scheduled_for", "").strip()
            reason = request.POST.get("reason", "").strip() or "Exclusão programada via GUI"
            purge = request.POST.get("purge") == "on"
            destroy_unreferenced = request.POST.get("destroy_unreferenced") == "on"
            send_notice = request.POST.get("send_notice") == "on"

            parsed_dt = parse_datetime(raw_date)
            if not raw_vmids:
                messages.error(request, "Selecione ao menos uma VM ou Container.")
                return redirect("deletions")
            if parsed_dt is None:
                messages.error(request, "Informe uma data/hora válida para a exclusão.")
                return redirect("deletions")
            if timezone.is_naive(parsed_dt):
                parsed_dt = timezone.make_aware(parsed_dt, timezone.get_current_timezone())

            scheduled_count = 0
            for vmid_str in raw_vmids:
                try:
                    res = Resource.objects.get(vmid=int(vmid_str), present_in_cluster=True)
                except (ValueError, Resource.DoesNotExist):
                    continue
                schedule_manual_deletion(
                    resource=res,
                    scheduled_for=parsed_dt,
                    reason=reason,
                    created_by=request.user.username,
                    purge=purge,
                    destroy_unreferenced=destroy_unreferenced,
                    send_initial_notice=send_notice,
                )
                scheduled_count += 1
            messages.success(request, f"{scheduled_count} exclusão(ões) programada(s) com sucesso.")
            return redirect("deletions")

        if action == "cancel":
            del_obj = get_object_or_404(ScheduledDeletion, pk=request.POST.get("id"))
            del_obj.status = ScheduledDeletion.Status.CANCELLED
            del_obj.save(update_fields=["status"])
            AuditLog.objects.create(
                actor=request.user.username,
                action="cancel_scheduled_deletion",
                entity=f"{del_obj.resource_type}/{del_obj.vmid}",
                after_state={"status": "cancelled"},
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            messages.success(request, f"Exclusão de VM/LXC {del_obj.vmid} cancelada.")
            return redirect("deletions")

        if action in ("approve_ext", "reject_ext"):
            tok = get_object_or_404(ExtensionToken, pk=request.POST.get("token_id"))
            approve = action == "approve_ext"
            review_extension_request(
                tok,
                approve=approve,
                admin_username=request.user.username,
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            label = "aprovada" if approve else "rejeitada"
            messages.success(request, f"Prorrogação de VM/LXC {tok.deletion.vmid} {label}.")
            return redirect("deletions")

        if action == "dry_run":
            summary = execute_due_deletions(dry_run=True)
            messages.success(
                request,
                f"Dry-run de exclusões: auto={summary.auto_scheduled}, avisos={summary.notices_sent}, "
                f"simuladas={summary.dry_run_logged}, protegidas={summary.skipped_protected}.",
            )
            return redirect("deletions")

        return redirect("deletions")

    resources = Resource.objects.filter(present_in_cluster=True, is_template=False).order_by("vmid")
    deletions_qs = ScheduledDeletion.objects.prefetch_related("extension_tokens").order_by("scheduled_for")
    deletion_rows = []
    for d in deletions_qs[:150]:
        open_tok = next(
            (t for t in d.extension_tokens.all() if t.status == ExtensionToken.Status.OPEN),
            None,
        )
        ext_url = build_extension_url(open_tok.token, rule=rule) if open_tok else ""
        deletion_rows.append({"obj": d, "ext_url": ext_url})

    pending_extensions = ExtensionToken.objects.select_related("deletion").filter(
        status=ExtensionToken.Status.SUBMITTED
    ).order_by("-used_at")
    default_schedule = (timezone.localtime(timezone.now()) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M")
    try:
        preselect_vmid = int(request.GET.get("preselect") or 0)
    except ValueError:
        preselect_vmid = 0
    missing_public_url = not bool((rule.public_base_url or "").strip())

    return render(
        request,
        "web/deletions.html",
        _ctx(
            request,
            rule=rule,
            resources=resources,
            deletion_rows=deletion_rows,
            pending_extensions=pending_extensions,
            default_schedule=default_schedule,
            preselect_vmid=preselect_vmid,
            missing_public_url=missing_public_url,
        ),
    )


def extend_deletion_view(request, token: str):
    """Public ephemeral link endpoint for users to request deletion extension without login."""
    tok = ExtensionToken.objects.select_related("deletion").filter(token=token).first()
    if tok is None:
        return render(
            request,
            "web/extend_public.html",
            {"state": "invalid", "error_msg": "Link de prorrogação inválido ou inexistente."},
            status=404,
        )

    deletion = tok.deletion
    now = timezone.now()

    if deletion.status in (ScheduledDeletion.Status.CANCELLED, ScheduledDeletion.Status.EXECUTED):
        return render(
            request,
            "web/extend_public.html",
            {
                "state": "closed",
                "deletion": deletion,
                "error_msg": "Este agendamento de exclusão já foi encerrado ou cancelado.",
            },
        )

    if tok.status != ExtensionToken.Status.OPEN:
        return render(
            request,
            "web/extend_public.html",
            {
                "state": "already_used",
                "deletion": deletion,
                "token_obj": tok,
            },
        )

    if tok.expires_at <= now:
        tok.status = ExtensionToken.Status.EXPIRED
        tok.save(update_fields=["status"])
        return render(
            request,
            "web/extend_public.html",
            {
                "state": "expired",
                "deletion": deletion,
                "error_msg": "Este link de prorrogação expirou.",
            },
        )

    form_error = ""
    if request.method == "POST":
        requester_name = request.POST.get("requester_name", "").strip()
        justification = request.POST.get("justification", "").strip()
        try:
            requested_days = int(request.POST.get("requested_days") or 7)
        except ValueError:
            requested_days = 7

        if not justification:
            form_error = "Informe a justificativa para solicitar mais tempo."
        else:
            submit_extension_request(
                token_obj=tok,
                requester_name=requester_name or deletion.owner or "usuário",
                requested_days=requested_days,
                justification=justification,
                ip_address=request.META.get("REMOTE_ADDR"),
            )
            return render(
                request,
                "web/extend_public.html",
                {
                    "state": "submitted",
                    "deletion": deletion,
                    "token_obj": tok,
                },
            )

    return render(
        request,
        "web/extend_public.html",
        {
            "state": "open",
            "deletion": deletion,
            "token_obj": tok,
            "form_error": form_error,
        },
    )
