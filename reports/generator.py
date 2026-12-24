from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import timedelta

from django.template.loader import render_to_string
from django.utils import timezone

from core.models import ActionLog, Resource

ALLOWED_WINDOWS = (1, 7, 15, 30, 60, 90)


@dataclass
class ReportRow:
    vmid: int
    name: str
    resource_type: str
    node: str
    status: str
    owner: str
    born: str
    changed_by: str
    uptime: str
    downtime: str
    count_start: int
    count_pause: int
    count_shutdown: int
    count_stop: int


def format_duration(seconds: int) -> str:
    sec = max(0, int(seconds or 0))
    days, rem = divmod(sec, 86400)
    hours, _ = divmod(rem, 3600)
    return f"{days}d {hours}h"


def build_report_rows(window_days: int = 7) -> list[ReportRow]:
    now = timezone.now()
    since = now - timedelta(days=max(1, int(window_days)))

    # Counts within window from non-service ActionLogs (falls back to Resource.counter if present)
    window_counts: dict[int, dict[str, int]] = {}
    logs = ActionLog.objects.filter(
        timestamp__gte=since,
        is_service_token=False,
        action__in=("start", "pause", "shutdown", "stop"),
    ).values_list("vmid", "action")
    for vmid, act in logs:
        if vmid is None:
            continue
        bucket = window_counts.setdefault(vmid, {"start": 0, "pause": 0, "shutdown": 0, "stop": 0})
        bucket[act] = bucket.get(act, 0) + 1

    rows: list[ReportRow] = []
    for r in Resource.objects.select_related("counter").filter(present_in_cluster=True).order_by("vmid"):
        uptime_str = format_duration(r.uptime_sec) if r.status == Resource.Status.RUNNING else ""
        downtime_str = format_duration(r.downtime_sec) if r.status in (Resource.Status.STOPPED, Resource.Status.PAUSED) else ""
        born_str = r.born_at.strftime("%Y-%m-%d %H:%M") if r.born_at else "-"
        c = window_counts.get(r.vmid)
        if c is not None:
            c_start, c_pause, c_shut, c_stop = c["start"], c["pause"], c["shutdown"], c["stop"]
        elif hasattr(r, "counter") and r.counter is not None:
            c_start, c_pause, c_shut, c_stop = (
                r.counter.count_start,
                r.counter.count_pause,
                r.counter.count_shutdown,
                r.counter.count_stop,
            )
        else:
            c_start = c_pause = c_shut = c_stop = 0

        rows.append(
            ReportRow(
                vmid=r.vmid,
                name=r.name or r.proxmox_id,
                resource_type=r.resource_type,
                node=r.node,
                status=r.status,
                owner=r.owner or "desconhecido",
                born=born_str,
                changed_by=r.changed_by or "desconhecido",
                uptime=uptime_str,
                downtime=downtime_str,
                count_start=c_start,
                count_pause=c_pause,
                count_shutdown=c_shut,
                count_stop=c_stop,
            )
        )
    return rows


def render_report_csv(rows: list[ReportRow]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "vmid",
            "name",
            "type",
            "node",
            "status",
            "owner",
            "born",
            "changed_by",
            "uptime",
            "downtime",
            "count_start",
            "count_pause",
            "count_shutdown",
            "count_stop",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row.vmid,
                row.name,
                row.resource_type,
                row.node,
                row.status,
                row.owner,
                row.born,
                row.changed_by,
                row.uptime,
                row.downtime,
                row.count_start,
                row.count_pause,
                row.count_shutdown,
                row.count_stop,
            ]
        )
    return buf.getvalue()


def render_report_html(rows: list[ReportRow], window_days: int = 7) -> str:
    return render_to_string(
        "reports/report.html",
        {
            "rows": rows,
            "window_days": window_days,
            "generated_at": timezone.now(),
        },
    )


def _minimal_pdf_bytes(lines: list[str]) -> bytes:
    """Fallback pure-Python PDF generator when WeasyPrint is unavailable."""
    safe_lines = []
    for line in lines[:55]:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        safe_lines.append(escaped[:110])

    content_parts = ["BT", "/F1 9 Tf", "36 760 Td", "12 TL"]
    for i, line in enumerate(safe_lines):
        if i == 0:
            content_parts.append(f"({line}) Tj")
        else:
            content_parts.append(f"T* ({line}) Tj")
    content_parts.append("ET")
    stream_data = "\n".join(content_parts).encode("latin-1", errors="replace")

    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream_data)} >> stream\n".encode("ascii") + stream_data + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return buf.getvalue()


def render_report_pdf(rows: list[ReportRow], window_days: int = 7) -> bytes:
    html = render_report_html(rows, window_days=window_days)
    try:
        import weasyprint  # type: ignore

        return weasyprint.HTML(string=html).write_pdf()
    except Exception:
        lines = [
            f"pmx-resources-saver - Relatorio ({window_days} dias) - {timezone.now():%Y-%m-%d %H:%M}",
            "VMID | STATUS | OWNER | BORN | CHANGED_BY | UP | DOWN | S/P/Sh/St",
        ]
        for r in rows:
            lines.append(
                f"{r.vmid} | {r.status} | {r.owner} | {r.born} | {r.changed_by} | "
                f"{r.uptime or '-'} | {r.downtime or '-'} | "
                f"{r.count_start}/{r.count_pause}/{r.count_shutdown}/{r.count_stop}"
            )
        return _minimal_pdf_bytes(lines)
