from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.backup import export_backup_str
from core.models import GlobalRule, Resource, WhitelistEntry
from core.roles import ROLE_ADMIN, ROLE_VIEWER, ensure_roles


class MetricsAndBackupTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="bkadm", password="StrongPassword!123")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))

        self.viewer = User.objects.create_user(username="bkvwr", password="StrongPassword!123")
        self.viewer.groups.add(Group.objects.get(name=ROLE_VIEWER))

        GlobalRule.objects.create(default_max_days=3, dry_run=True)
        Resource.objects.create(
            vmid=701,
            proxmox_id="qemu/701",
            resource_type="qemu",
            node="lab02",
            name="vm-metric",
            status="running",
            uptime_sec=4 * 86400,
            owner="alice@pve",
            owner_manual=True,
        )
        WhitelistEntry.objects.create(
            scope=WhitelistEntry.Scope.SINGLE,
            vmid_start=701,
            justification="Teste backup",
            expires_at=timezone.now() + timedelta(days=10),
        )

    def test_metrics_endpoint(self):
        resp = self.client.get("/metrics")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("pmx_saver_resources_total 1", body)
        self.assertIn('pmx_saver_resources_by_status{status="running"} 1', body)
        self.assertIn('pmx_saver_resources_protected{reason="whitelist"} 1', body)
        self.assertIn("pmx_saver_dry_run 1", body)

    def test_backup_export_json_yaml_and_rbac(self):
        j = export_backup_str(fmt="json")
        self.assertIn("alice@pve", j)
        self.assertIn("Teste backup", j)

        y = export_backup_str(fmt="yaml")
        self.assertIn("manual_owners:", y)

        api = APIClient()
        api.force_authenticate(user=self.viewer)
        self.assertEqual(api.get("/api/backup/export/").status_code, 403)

        api.force_authenticate(user=self.admin)
        resp = api.get("/api/backup/export/?format=json")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("alice@pve", resp.content.decode("utf-8"))
