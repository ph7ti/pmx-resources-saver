from django.contrib.auth.models import Group, User
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import AuditLog, ProxmoxConfig
from core.roles import ROLE_ADMIN, ROLE_VIEWER, ensure_roles
from proxmox.client import ProxmoxAPIError
from proxmox.config_service import get_or_create_proxmox_config, test_proxmox_connection


class _FakeOkClient:
    def get_version(self):
        return {"version": "9.1.2"}

    def get_nodes(self):
        return [{"node": "lab02", "status": "online"}, {"node": "lab03", "status": "online"}]

    def get_cluster_resources(self, resource_type="vm"):
        return [{"vmid": 100}, {"vmid": 101}]


class _FakeFailClient:
    def get_version(self):
        raise ProxmoxAPIError("connection refused")


class ProxmoxSettingsTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="cfgadm", password="StrongPassword!123")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))
        self.viewer = User.objects.create_user(username="cfgvwr", password="StrongPassword!123")
        self.viewer.groups.add(Group.objects.get(name=ROLE_VIEWER))

    def test_connection_test_persists_status(self):
        cfg = get_or_create_proxmox_config()
        res_ok = test_proxmox_connection(cfg=cfg, client=_FakeOkClient())
        self.assertTrue(res_ok.ok)
        self.assertEqual(res_ok.version, "9.1.2")
        self.assertEqual(res_ok.nodes_online, 2)
        cfg.refresh_from_db()
        self.assertTrue(cfg.last_test_ok)
        self.assertIn("9.1.2", cfg.last_test_message)

        res_fail = test_proxmox_connection(cfg=cfg, client=_FakeFailClient())
        self.assertFalse(res_fail.ok)
        cfg.refresh_from_db()
        self.assertFalse(cfg.last_test_ok)
        self.assertIn("connection refused", cfg.last_test_message)

    def test_settings_api_rbac_and_secret_masking(self):
        api = APIClient()
        api.force_authenticate(user=self.viewer)
        self.assertEqual(api.get("/api/settings/proxmox/").status_code, 403)

        api.force_authenticate(user=self.admin)
        resp = api.patch(
            "/api/settings/proxmox/",
            {
                "host": "https://10.1.201.12",
                "port": 8006,
                "token_id": "otimizador@pve!saver",
                "token_secret": "super-secret-value",
                "verify_ssl": False,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["has_secret"])
        self.assertNotIn("token_secret", resp.data)
        self.assertTrue(AuditLog.objects.filter(action="update_proxmox_config").exists())

        # Blank secret must keep previous value
        api.patch("/api/settings/proxmox/", {"host": "https://10.1.201.13", "token_secret": ""}, format="json")
        self.assertEqual(ProxmoxConfig.objects.get(pk=1).token_secret, "super-secret-value")

    def test_settings_web_page_renders(self):
        self.client.force_login(self.admin)
        resp = self.client.get("/settings/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Conexão com o Cluster Proxmox VE")
