from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import AuditLog, GlobalRule, Resource, WhitelistEntry
from core.roles import ROLE_ADMIN, ROLE_OPERATOR, ROLE_VIEWER, ensure_roles


class ApiAndWebTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="adm", password="StrongPassword!123")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))

        self.operator = User.objects.create_user(username="opr", password="StrongPassword!123")
        self.operator.groups.add(Group.objects.get(name=ROLE_OPERATOR))

        self.viewer = User.objects.create_user(username="vwr", password="StrongPassword!123")
        self.viewer.groups.add(Group.objects.get(name=ROLE_VIEWER))

        GlobalRule.objects.create(default_max_days=3, dry_run=True)
        self.resource = Resource.objects.create(
            vmid=501,
            proxmox_id="qemu/501",
            resource_type="qemu",
            node="lab02",
            name="vm-api-test",
            status="running",
            uptime_sec=4 * 86400,
            owner="inicial@pve",
        )

    def test_anonymous_blocked(self):
        api = APIClient()
        self.assertEqual(api.get("/api/dashboard/").status_code, 403)
        resp = self.client.get("/dashboard/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_rbac_api_permissions(self):
        api = APIClient()

        # Viewer can read dashboard & resources, cannot edit whitelist or rules
        api.force_authenticate(user=self.viewer)
        self.assertEqual(api.get("/api/dashboard/").status_code, 200)
        self.assertEqual(api.get("/api/resources/").status_code, 200)
        self.assertEqual(
            api.patch("/api/resources/501/", {"owner": "hack@pve"}, format="json").status_code,
            403,
        )
        self.assertEqual(
            api.patch("/api/rules/global/", {"default_max_days": 10}, format="json").status_code,
            403,
        )

        # Operator can update owner (manual) and create hold, cannot edit global rule or whitelist
        api.force_authenticate(user=self.operator)
        resp = api.patch("/api/resources/501/", {"owner": "carlos@pve"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.resource.refresh_from_db()
        self.assertEqual(self.resource.owner, "carlos@pve")
        self.assertTrue(self.resource.owner_manual)
        self.assertTrue(AuditLog.objects.filter(action="update_owner", entity="qemu/501").exists())

        resp_hold = api.post(
            "/api/resources/501/action/",
            {"action": "hold", "hours": 12, "reason": "Manutenção"},
            format="json",
        )
        self.assertEqual(resp_hold.status_code, 200)
        self.assertEqual(
            api.patch("/api/rules/global/", {"default_max_days": 10}, format="json").status_code,
            403,
        )

        # Admin can edit global rule and whitelist
        api.force_authenticate(user=self.admin)
        self.assertEqual(
            api.patch("/api/rules/global/", {"default_max_days": 5}, format="json").status_code,
            200,
        )
        resp_wl = api.post(
            "/api/whitelist/",
            {
                "scope": "id",
                "vmid_start": 501,
                "justification": "Servidor fixo",
                "expires_at": (timezone.now() + timedelta(days=10)).isoformat(),
            },
            format="json",
        )
        self.assertEqual(resp_wl.status_code, 201)
        self.assertTrue(WhitelistEntry.objects.filter(vmid_start=501).exists())

    def test_web_pages_render_for_authenticated_user(self):
        self.client.force_login(self.admin)
        for url in ("/dashboard/", "/resources/", "/rules/", "/whitelist/", "/overrides/", "/holds/", "/users/", "/settings/", "/audit/", "/help/"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Failed to render {url}")

        # Admin can change viewer's role via /users/
        resp_role = self.client.post(
            "/users/",
            {"action": "update_role", "user_id": self.viewer.id, "role": "operator"},
        )
        self.assertEqual(resp_role.status_code, 302)
        self.assertTrue(self.viewer.groups.filter(name="operator").exists())
        self.assertTrue(AuditLog.objects.filter(action="update_user_role", entity=f"user:{self.viewer.username}").exists())

        # Dashboard formats >24h uptime in days and renders VM/Container labels
        dash = self.client.get("/dashboard/")
        self.assertContains(dash, "4d 0h")
        self.assertContains(dash, "<td>VM</td>")
