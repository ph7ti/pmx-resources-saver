from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.utils import timezone

from core.models import ProxmoxConfig

from .client import ProxmoxAPIError, ProxmoxClient


@dataclass
class ConnectionTestResult:
    ok: bool
    message: str
    version: str = ""
    nodes_count: int = 0
    nodes_online: int = 0
    resources_count: int = 0


def get_or_create_proxmox_config() -> ProxmoxConfig:
    cfg, created = ProxmoxConfig.objects.get_or_create(
        pk=1,
        defaults={
            "host": settings.PROXMOX_HOST,
            "port": settings.PROXMOX_PORT,
            "token_id": settings.PROXMOX_TOKEN_ID,
            "token_secret": settings.PROXMOX_TOKEN_SECRET,
            "verify_ssl": settings.PROXMOX_VERIFY_SSL,
            "timeout_sec": settings.PROXMOX_TIMEOUT_SEC,
        },
    )
    return cfg


def get_effective_proxmox_params() -> dict:
    cfg = get_or_create_proxmox_config()
    host = cfg.host.strip() or settings.PROXMOX_HOST
    port = cfg.port or settings.PROXMOX_PORT
    token_id = cfg.token_id.strip() or settings.PROXMOX_TOKEN_ID
    token_secret = cfg.token_secret.strip() or settings.PROXMOX_TOKEN_SECRET
    verify_ssl = cfg.verify_ssl if cfg.host.strip() else settings.PROXMOX_VERIFY_SSL
    timeout_sec = cfg.timeout_sec or settings.PROXMOX_TIMEOUT_SEC
    parts = token_id.split("!", 1)
    return {
        "host": host,
        "port": port,
        "token_id": token_id,
        "token_secret": token_secret,
        "verify_ssl": verify_ssl,
        "timeout_sec": timeout_sec,
        "service_user": parts[0] if parts else "",
        "service_token_name": parts[1] if len(parts) > 1 else "",
    }


def test_proxmox_connection(
    cfg: ProxmoxConfig | None = None,
    client: ProxmoxClient | None = None,
) -> ConnectionTestResult:
    cfg = cfg or get_or_create_proxmox_config()
    now = timezone.now()
    try:
        if client is None:
            params = get_effective_proxmox_params()
            # Use fewer retries and shorter delay for interactive GUI test
            client = ProxmoxClient(
                host=params["host"],
                port=params["port"],
                token_id=params["token_id"],
                token_secret=params["token_secret"],
                verify_ssl=params["verify_ssl"],
                timeout=min(float(params["timeout_sec"]), 10.0),
                max_retries=1,
                retry_delay_sec=0.0,
            )
        ver_info = client.get_version() or {}
        version = str(ver_info.get("version") or ver_info.get("release") or "desconhecida")
        nodes = client.get_nodes() or []
        nodes_online = sum(1 for n in nodes if str(n.get("status", "")).lower() == "online")
        resources = client.get_cluster_resources(resource_type="vm") or []
        msg = (
            f"Conexão OK — Proxmox VE {version}, "
            f"{nodes_online}/{len(nodes)} node(s) online, "
            f"{len(resources)} VM(s)/LXC(s) encontrada(s)."
        )
        result = ConnectionTestResult(
            ok=True,
            message=msg,
            version=version,
            nodes_count=len(nodes),
            nodes_online=nodes_online,
            resources_count=len(resources),
        )
    except (ProxmoxAPIError, ValueError, Exception) as exc:
        result = ConnectionTestResult(ok=False, message=f"Falha na conexão: {exc}")

    cfg.last_test_ok = result.ok
    cfg.last_test_at = now
    cfg.last_test_message = result.message
    cfg.save(update_fields=["last_test_ok", "last_test_at", "last_test_message", "updated_at"])
    return result
