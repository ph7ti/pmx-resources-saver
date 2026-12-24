from __future__ import annotations

from django.http import HttpResponse

from core.models import ActionLog, Resource
from rules.engine import evaluate_all_resources, get_or_create_global_rule


def render_prometheus_metrics() -> str:
    rule = get_or_create_global_rule()
    evals = evaluate_all_resources(rule=rule)
    qs = Resource.objects.filter(present_in_cluster=True)

    total = qs.count()
    running = qs.filter(status=Resource.Status.RUNNING).count()
    stopped = qs.filter(status=Resource.Status.STOPPED).count()
    paused = qs.filter(status=Resource.Status.PAUSED).count()
    templates = qs.filter(is_template=True).count()
    eligible = sum(1 for ev in evals if ev.eligible)
    notify_due = sum(1 for ev in evals if ev.notify_due)
    protected_wl = sum(1 for ev in evals if ev.source == "whitelist")
    protected_hold = sum(1 for ev in evals if ev.source == "hold")
    dry_run_val = 1 if rule.dry_run else 0
    actions_total = ActionLog.objects.count()

    lines = [
        "# HELP pmx_saver_resources_total Total tracked resources in cluster",
        "# TYPE pmx_saver_resources_total gauge",
        f"pmx_saver_resources_total {total}",
        "# HELP pmx_saver_resources_by_status Tracked resources by status",
        "# TYPE pmx_saver_resources_by_status gauge",
        f'pmx_saver_resources_by_status{{status="running"}} {running}',
        f'pmx_saver_resources_by_status{{status="stopped"}} {stopped}',
        f'pmx_saver_resources_by_status{{status="paused"}} {paused}',
        "# HELP pmx_saver_templates_total Total templates ignored by rules",
        "# TYPE pmx_saver_templates_total gauge",
        f"pmx_saver_templates_total {templates}",
        "# HELP pmx_saver_resources_eligible Resources eligible for auto-shutdown",
        "# TYPE pmx_saver_resources_eligible gauge",
        f"pmx_saver_resources_eligible {eligible}",
        "# HELP pmx_saver_resources_notify_due Resources within pre-shutdown notification window",
        "# TYPE pmx_saver_resources_notify_due gauge",
        f"pmx_saver_resources_notify_due {notify_due}",
        "# HELP pmx_saver_resources_protected Protected resources by mechanism",
        "# TYPE pmx_saver_resources_protected gauge",
        f'pmx_saver_resources_protected{{reason="whitelist"}} {protected_wl}',
        f'pmx_saver_resources_protected{{reason="hold"}} {protected_hold}',
        "# HELP pmx_saver_dry_run Whether global dry-run mode is enabled (1=yes, 0=no)",
        "# TYPE pmx_saver_dry_run gauge",
        f"pmx_saver_dry_run {dry_run_val}",
        "# HELP pmx_saver_action_logs_total Total recorded action logs",
        "# TYPE pmx_saver_action_logs_total counter",
        f"pmx_saver_action_logs_total {actions_total}",
        "",
    ]
    return "\n".join(lines)


def metrics_view(request):
    return HttpResponse(
        render_prometheus_metrics(),
        content_type="text/plain; version=0.0.4; charset=utf-8",
    )
