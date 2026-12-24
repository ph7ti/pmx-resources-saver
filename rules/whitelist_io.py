from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import yaml
from django.utils.dateparse import parse_datetime

from core.models import WhitelistEntry


def _parse_expires_at(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        parsed = parse_datetime(raw)
        if parsed is not None:
            return parsed
    raise ValueError(f"Invalid expires_at value: {raw!r}")


def parse_whitelist_payload(content: str, fmt: str = "auto") -> list[dict[str, Any]]:
    fmt_norm = fmt.strip().lower()
    if fmt_norm == "json":
        data = json.loads(content)
    elif fmt_norm in ("yaml", "yml"):
        data = yaml.safe_load(content)
    else:
        stripped = content.lstrip()
        if stripped.startswith(("[", "{")):
            data = json.loads(content)
        else:
            data = yaml.safe_load(content)

    if isinstance(data, dict) and "whitelist" in data:
        items = data["whitelist"]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("Whitelist payload must be a list or a dict with key 'whitelist'")

    if not isinstance(items, list):
        raise ValueError("Whitelist entries must be a list")
    return items


def import_whitelist_data(
    content: str,
    fmt: str = "auto",
    created_by: str = "import",
) -> list[WhitelistEntry]:
    items = parse_whitelist_payload(content, fmt=fmt)
    created: list[WhitelistEntry] = []

    for item in items:
        vmid_start = int(item["vmid_start"])
        vmid_end = int(item["vmid_end"]) if item.get("vmid_end") is not None else None
        justification = str(item.get("justification") or "").strip()
        if not justification:
            raise ValueError(f"Justification is required for vmid_start={vmid_start}")
        expires_at = _parse_expires_at(item["expires_at"])

        entry = WhitelistEntry.objects.create(
            scope=WhitelistEntry.Scope.FILE,
            vmid_start=vmid_start,
            vmid_end=vmid_end,
            justification=justification,
            expires_at=expires_at,
            created_by=created_by,
        )
        created.append(entry)

    return created


def export_whitelist_data(fmt: str = "yaml") -> str:
    entries = WhitelistEntry.objects.all().order_by("vmid_start", "expires_at")
    payload = {
        "whitelist": [
            {
                "scope": e.scope,
                "vmid_start": e.vmid_start,
                "vmid_end": e.vmid_end,
                "justification": e.justification,
                "expires_at": e.expires_at.isoformat(),
                "created_by": e.created_by,
            }
            for e in entries
        ]
    }
    fmt_norm = fmt.strip().lower()
    if fmt_norm == "json":
        return json.dumps(payload, indent=2, ensure_ascii=False)
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
