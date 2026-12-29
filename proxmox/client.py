from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


class ProxmoxAPIError(RuntimeError):
    """Raised when communication with the Proxmox VE API fails."""


class ProxmoxClient:
    """Minimal, resilient HTTP client for the Proxmox VE REST API."""

    def __init__(
        self,
        host: str,
        token_id: str,
        token_secret: str,
        port: int = 8006,
        verify_ssl: bool = False,
        timeout: float = 15.0,
        max_retries: int = 3,
        retry_delay_sec: float = 2.0,
    ) -> None:
        if not host:
            raise ValueError("PROXMOX_HOST is required")
        if not token_id or not token_secret:
            raise ValueError("PROXMOX_TOKEN_ID and PROXMOX_TOKEN_SECRET are required")

        self.base_url = self._build_base_url(host, port)
        self.token_id = token_id
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay_sec = retry_delay_sec
        self._headers = {
            "Authorization": f"PVEAPIToken={token_id}={token_secret}",
            "Accept": "application/json",
        }

    @staticmethod
    def _build_base_url(host: str, port: int) -> str:
        raw = host.strip().rstrip("/")
        if not raw.startswith(("http://", "https://")):
            raw = f"https://{raw}"
        parsed = urlparse(raw)
        if parsed.port is None and port not in (80, 443):
            return f"{parsed.scheme}://{parsed.hostname}:{port}/api2/json"
        return f"{raw}/api2/json"

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(
                    verify=self.verify_ssl,
                    timeout=self.timeout,
                    headers=self._headers,
                ) as client:
                    response = client.get(url, params=params)
                    response.raise_for_status()
                    payload = response.json()
                    return payload.get("data", payload)
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    "Proxmox API GET %s failed (attempt %d/%d): %s",
                    path,
                    attempt,
                    self.max_retries,
                    exc,
                )
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay_sec)

        raise ProxmoxAPIError(f"GET {path} failed after {self.max_retries} attempts: {last_error}")

    def post(self, path: str, data: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(
                    verify=self.verify_ssl,
                    timeout=self.timeout,
                    headers=self._headers,
                ) as client:
                    response = client.post(url, data=data or {})
                    response.raise_for_status()
                    payload = response.json()
                    return payload.get("data", payload)
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    "Proxmox API POST %s failed (attempt %d/%d): %s",
                    path,
                    attempt,
                    self.max_retries,
                    exc,
                )
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay_sec)

        raise ProxmoxAPIError(f"POST {path} failed after {self.max_retries} attempts: {last_error}")

    def get_version(self) -> dict[str, Any]:
        return self.get("version")

    def get_nodes(self) -> list[dict[str, Any]]:
        return self.get("nodes") or []

    def get_cluster_resources(self, resource_type: str = "vm") -> list[dict[str, Any]]:
        return self.get("cluster/resources", params={"type": resource_type}) or []

    def get_cluster_tasks(self) -> list[dict[str, Any]]:
        return self.get("cluster/tasks") or []

    def get_node_tasks(self, node: str, limit: int = 100) -> list[dict[str, Any]]:
        return self.get(f"nodes/{node}/tasks", params={"limit": limit}) or []

    def get_resource_status(self, node: str, resource_type: str, vmid: int) -> dict[str, Any]:
        return self.get(f"nodes/{node}/{resource_type}/{vmid}/status/current") or {}

    def get_resource_config(self, node: str, resource_type: str, vmid: int) -> dict[str, Any]:
        return self.get(f"nodes/{node}/{resource_type}/{vmid}/config") or {}

    def get_cluster_storages(self) -> list[dict[str, Any]]:
        return self.get("cluster/resources", params={"type": "storage"}) or []

    def start_resource(self, node: str, resource_type: str, vmid: int) -> str | None:
        return self.post(f"nodes/{node}/{resource_type}/{vmid}/status/start")

    def shutdown_resource(self, node: str, resource_type: str, vmid: int, timeout: int = 120) -> str | None:
        return self.post(
            f"nodes/{node}/{resource_type}/{vmid}/status/shutdown",
            data={"timeout": timeout},
        )

    def stop_resource(self, node: str, resource_type: str, vmid: int) -> str | None:
        return self.post(f"nodes/{node}/{resource_type}/{vmid}/status/stop")

    def delete(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(
                    verify=self.verify_ssl,
                    timeout=self.timeout,
                    headers=self._headers,
                ) as client:
                    response = client.delete(url, params=params or {})
                    response.raise_for_status()
                    payload = response.json()
                    return payload.get("data", payload)
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                logger.warning(
                    "Proxmox API DELETE %s failed (attempt %d/%d): %s",
                    path,
                    attempt,
                    self.max_retries,
                    exc,
                )
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay_sec)

        raise ProxmoxAPIError(f"DELETE {path} failed after {self.max_retries} attempts: {last_error}")

    def delete_resource(
        self,
        node: str,
        resource_type: str,
        vmid: int,
        purge: bool = True,
        destroy_unreferenced: bool = False,
    ) -> str | None:
        params: dict[str, Any] = {"purge": 1 if purge else 0}
        if destroy_unreferenced:
            params["destroy-unreferenced-disks"] = 1
        return self.delete(f"nodes/{node}/{resource_type}/{vmid}", params=params)
