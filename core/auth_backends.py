from __future__ import annotations

import logging

import httpx
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import Group, User

from core.models import AuthProviderConfig
from core.roles import ALL_ROLES, ROLE_VIEWER, ensure_roles
from proxmox.client import ProxmoxClient
from proxmox.config_service import get_effective_proxmox_params

logger = logging.getLogger(__name__)


def get_or_create_auth_config() -> AuthProviderConfig:
    cfg, _ = AuthProviderConfig.objects.get_or_create(pk=1)
    return cfg


def _provision_external_user(username: str, default_role: str) -> User:
    ensure_roles()
    user, created = User.objects.get_or_create(username=username)
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
        role = default_role if default_role in ALL_ROLES else ROLE_VIEWER
        user.groups.add(Group.objects.get(name=role))
    return user


class ProxmoxAuthBackend(BaseBackend):
    """Authenticate users against Proxmox VE (/api2/json/access/ticket)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None
        try:
            auth_cfg = get_or_create_auth_config()
        except Exception:
            return None
        if not auth_cfg.proxmox_auth_enabled:
            return None

        params = get_effective_proxmox_params()
        host = params["host"]
        if not host:
            return None

        pve_user = username if "@" in username else f"{username}@{auth_cfg.proxmox_default_realm}"
        base_url = ProxmoxClient._build_base_url(host, params["port"])
        ticket_url = f"{base_url}/access/ticket"

        try:
            with httpx.Client(verify=params["verify_ssl"], timeout=min(float(params["timeout_sec"]), 10.0)) as client:
                resp = client.post(ticket_url, data={"username": pve_user, "password": password})
                if resp.status_code != 200:
                    return None
                data = resp.json().get("data") or {}
                if not data.get("ticket"):
                    return None
        except Exception as exc:
            logger.warning("Proxmox auth error for %s: %s", pve_user, exc)
            return None

        return _provision_external_user(pve_user, auth_cfg.proxmox_default_role)

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


class LDAPAuthBackend(BaseBackend):
    """Authenticate users against AD/OpenLDAP using pure-Python ldap3 (optional dependency)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None
        try:
            auth_cfg = get_or_create_auth_config()
        except Exception:
            return None
        if not auth_cfg.ldap_enabled or not auth_cfg.ldap_host or not auth_cfg.ldap_base_dn:
            return None

        try:
            from ldap3 import ALL, Connection, Server  # type: ignore
            from ldap3.utils.conv import escape_filter_chars  # type: ignore
        except ImportError:
            logger.error("LDAP auth enabled but 'ldap3' package is not installed.")
            return None

        safe_user = escape_filter_chars(username)
        search_filter = auth_cfg.ldap_user_filter.format(username=safe_user)

        try:
            server = Server(
                auth_cfg.ldap_host,
                port=auth_cfg.ldap_port,
                use_ssl=auth_cfg.ldap_use_ssl,
                get_info=ALL,
                connect_timeout=8,
            )
            if auth_cfg.ldap_bind_dn:
                conn = Connection(
                    server,
                    user=auth_cfg.ldap_bind_dn,
                    password=auth_cfg.ldap_bind_password,
                    auto_bind=True,
                )
            else:
                conn = Connection(server, auto_bind=True)

            conn.search(auth_cfg.ldap_base_dn, search_filter, attributes=["cn", "mail"])
            if not conn.entries:
                conn.unbind()
                return None

            entry = conn.entries[0]
            user_dn = entry.entry_dn
            mail = str(entry.mail.value) if hasattr(entry, "mail") and entry.mail.value else ""
            conn.unbind()

            # Verify user password via direct bind
            user_conn = Connection(server, user=user_dn, password=password, auto_bind=True)
            user_conn.unbind()
        except Exception as exc:
            logger.warning("LDAP auth failed for %s: %s", username, exc)
            return None

        user = _provision_external_user(username, auth_cfg.ldap_default_role)
        if mail and not user.email:
            user.email = mail
            user.save(update_fields=["email"])
        return user

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


def test_proxmox_auth_provider(auth_cfg: AuthProviderConfig | None = None) -> tuple[bool, str]:
    """Verify reachability of Proxmox VE /access/domains endpoint."""
    auth_cfg = auth_cfg or get_or_create_auth_config()
    params = get_effective_proxmox_params()
    host = params["host"]
    if not host:
        return False, "Proxmox Auth: host do cluster Proxmox não configurado."

    base_url = ProxmoxClient._build_base_url(host, params["port"])
    url = f"{base_url}/access/domains"
    try:
        with httpx.Client(verify=params["verify_ssl"], timeout=min(float(params["timeout_sec"]), 10.0)) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return False, f"Proxmox Auth: HTTP {resp.status_code} ao consultar {url}."
            domains = resp.json().get("data") or []
            realms = [str(d.get("realm")) for d in domains if d.get("realm")]
            if auth_cfg.proxmox_default_realm and realms and auth_cfg.proxmox_default_realm not in realms:
                return (
                    False,
                    f"Proxmox Auth: conectado, mas o realm '{auth_cfg.proxmox_default_realm}' não foi encontrado. Realms: {', '.join(realms)}.",
                )
            return True, f"Proxmox Auth OK — realms disponíveis: {', '.join(realms) or 'nenhum'}."
    except Exception as exc:
        return False, f"Proxmox Auth: falha ao conectar em {url}: {exc}"


def test_ldap_auth_provider(auth_cfg: AuthProviderConfig | None = None) -> tuple[bool, str]:
    """Verify connectivity, bind credentials, and base DN search on AD/LDAP."""
    auth_cfg = auth_cfg or get_or_create_auth_config()
    if not auth_cfg.ldap_host or not auth_cfg.ldap_base_dn:
        return False, "AD/LDAP: servidor e Base DN são obrigatórios."
    try:
        from ldap3 import ALL, Connection, Server  # type: ignore
    except ImportError:
        return False, "AD/LDAP: pacote 'ldap3' não está instalado no servidor."

    try:
        server = Server(
            auth_cfg.ldap_host,
            port=auth_cfg.ldap_port,
            use_ssl=auth_cfg.ldap_use_ssl,
            get_info=ALL,
            connect_timeout=8,
        )
        if auth_cfg.ldap_bind_dn:
            conn = Connection(
                server,
                user=auth_cfg.ldap_bind_dn,
                password=auth_cfg.ldap_bind_password,
                auto_bind=True,
            )
        else:
            conn = Connection(server, auto_bind=True)

        ok = conn.search(auth_cfg.ldap_base_dn, "(objectClass=*)", search_scope="BASE", attributes=["distinguishedName"])
        conn.unbind()
        if not ok:
            return False, f"AD/LDAP: bind OK, mas falha ao consultar Base DN '{auth_cfg.ldap_base_dn}'."
        return True, f"AD/LDAP OK — bind e leitura da Base DN '{auth_cfg.ldap_base_dn}' em {auth_cfg.ldap_host}:{auth_cfg.ldap_port} realizados com sucesso."
    except Exception as exc:
        return False, f"AD/LDAP: falha na conexão/bind em {auth_cfg.ldap_host}:{auth_cfg.ldap_port}: {exc}"
