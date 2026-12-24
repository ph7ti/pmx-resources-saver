from unittest.mock import MagicMock, patch

from django.contrib.auth.models import Group, User
from django.test import TestCase

from core.auth_backends import ProxmoxAuthBackend
from core.auth_mfa import build_otpauth_uri, generate_totp_secret, totp_code, verify_totp
from core.models import AuthProviderConfig, ProxmoxConfig, UserMFA
from core.roles import ROLE_ADMIN, ensure_roles, get_user_role


class AuthAndMFATests(TestCase):
    def setUp(self):
        ensure_roles()
        self.user = User.objects.create_user(username="mfauser", password="StrongPassword!123")
        self.user.groups.add(Group.objects.get(name=ROLE_ADMIN))

    def test_totp_generation_and_verification(self):
        secret = generate_totp_secret()
        now_ts = 1798000000.0
        code = totp_code(secret, for_time=now_ts)
        self.assertEqual(len(code), 6)
        self.assertTrue(verify_totp(secret, code, for_time=now_ts))
        self.assertTrue(verify_totp(secret, code, for_time=now_ts + 25))
        self.assertFalse(verify_totp(secret, "000000" if code != "000000" else "999999", for_time=now_ts))
        uri = build_otpauth_uri(secret, "mfauser")
        self.assertTrue(uri.startswith("otpauth://totp/"))

    def test_login_with_mfa_flow(self):
        secret = generate_totp_secret()
        UserMFA.objects.create(user=self.user, secret=secret, enabled=True)

        # Password OK -> redirected to /login/mfa/ (not yet logged in)
        resp = self.client.post("/login/", {"username": "mfauser", "password": "StrongPassword!123"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/mfa/", resp["Location"])
        self.assertNotIn("_auth_user_id", self.client.session)

        # Wrong code -> rejected
        resp_bad = self.client.post("/login/mfa/", {"code": "000001" if totp_code(secret) != "000001" else "999998"})
        self.assertEqual(resp_bad.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

        # Valid code -> logged in
        resp_ok = self.client.post("/login/mfa/", {"code": totp_code(secret)})
        self.assertEqual(resp_ok.status_code, 302)
        self.assertIn("/dashboard/", resp_ok["Location"])
        self.assertIn("_auth_user_id", self.client.session)

    def test_proxmox_auth_backend_provisions_user(self):
        ProxmoxConfig.objects.create(host="https://10.1.202.12", port=8006, verify_ssl=False)
        AuthProviderConfig.objects.create(
            proxmox_auth_enabled=True,
            proxmox_default_realm="pve",
            proxmox_default_role="operator",
        )
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"data": {"ticket": "PVE:joao@pve:123"}}

        with patch("core.auth_backends.httpx.Client") as mock_cls:
            mock_cls.return_value.__enter__.return_value.post.return_value = fake_resp
            user = ProxmoxAuthBackend().authenticate(None, username="joao", password="secret")

        self.assertIsNotNone(user)
        self.assertEqual(user.username, "joao@pve")
        self.assertEqual(get_user_role(user), "operator")

    def test_mfa_setup_and_auth_settings_pages(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get("/mfa/setup/").status_code, 200)
        resp = self.client.post(
            "/settings/",
            {
                "action": "save_auth",
                "proxmox_auth_enabled": "on",
                "proxmox_default_realm": "pve",
                "proxmox_default_role": "viewer",
                "ldap_host": "ldap.empresa.local",
                "ldap_port": "636",
                "ldap_use_ssl": "on",
                "ldap_base_dn": "DC=empresa,DC=local",
                "ldap_user_filter": "(sAMAccountName={username})",
                "ldap_default_role": "operator",
            },
        )
        self.assertEqual(resp.status_code, 302)
        cfg = AuthProviderConfig.objects.get(pk=1)
        self.assertTrue(cfg.proxmox_auth_enabled)
        self.assertEqual(cfg.ldap_host, "ldap.empresa.local")
