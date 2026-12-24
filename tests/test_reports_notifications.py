from django.contrib.auth.models import Group, User
from django.test import TestCase

from core.models import Counter, GlobalRule, NotificationConfig, NotificationLog, Resource
from core.roles import ROLE_ADMIN, ensure_roles
from notifications.service import send_pre_shutdown_notifications
from reports.generator import build_report_rows, render_report_csv, render_report_html, render_report_pdf


class ReportsAndNotificationsTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="repadm", password="StrongPassword!123")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))

        self.rule = GlobalRule.objects.create(default_max_days=3, notify_before_hours=12, dry_run=True)
        self.running = Resource.objects.create(
            vmid=601,
            proxmox_id="qemu/601",
            resource_type="qemu",
            node="lab02",
            name="vm-running-soon",
            status="running",
            # 3d - 4h = inside notify_before_hours (12h)
            uptime_sec=(3 * 86400) - (4 * 3600),
            owner="joao@empresa.com",
            changed_by="maria@empresa.com",
        )
        Counter.objects.create(resource=self.running, count_start=2, count_stop=1)

        self.stopped = Resource.objects.create(
            vmid=602,
            proxmox_id="lxc/602",
            resource_type="lxc",
            node="lab03",
            name="ct-stopped",
            status="stopped",
            downtime_sec=2 * 86400 + 3 * 3600,
            owner="desconhecido",
        )
        Counter.objects.create(resource=self.stopped)

    def test_report_formats_and_required_columns(self):
        rows = build_report_rows(window_days=7)
        by_vmid = {r.vmid: r for r in rows}

        # uptime only for running; downtime only for stopped/paused
        self.assertTrue(by_vmid[601].uptime)
        self.assertEqual(by_vmid[601].downtime, "")
        self.assertEqual(by_vmid[602].uptime, "")
        self.assertEqual(by_vmid[602].downtime, "2d 3h")

        csv_out = render_report_csv(rows)
        for col in ("status", "owner", "born", "changed_by", "uptime", "downtime", "count_start", "count_pause", "count_shutdown", "count_stop"):
            self.assertIn(col, csv_out)

        html_out = render_report_html(rows, window_days=7)
        self.assertIn("vm-running-soon", html_out)

        pdf_out = render_report_pdf(rows, window_days=7)
        self.assertTrue(pdf_out.startswith(b"%PDF-"))

    def test_pre_shutdown_notification_deduplicated(self):
        cfg = NotificationConfig.objects.create(
            smtp_enabled=False,
            default_recipients="ops@empresa.com",
        )
        first = send_pre_shutdown_notifications(rule=self.rule, config=cfg)
        self.assertEqual(first, 1)
        self.assertEqual(NotificationLog.objects.filter(notification_type="pre_shutdown").count(), 1)

        # Running again inside notify_before_hours should not duplicate
        second = send_pre_shutdown_notifications(rule=self.rule, config=cfg)
        self.assertEqual(second, 0)

    def test_reports_web_views(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/reports/").status_code, 200)
        self.assertEqual(self.client.get("/reports/download/?window_days=7&format=csv").status_code, 200)
        self.assertEqual(self.client.get("/reports/download/?window_days=7&format=html").status_code, 200)
        pdf_resp = self.client.get("/reports/download/?window_days=7&format=pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp["Content-Type"], "application/pdf")
