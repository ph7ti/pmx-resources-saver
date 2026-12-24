# 06 — Advanced Operations & Troubleshooting

[← Authentication & Security](05-autenticacao-seguranca.md) · [Manual Index](README.md)

This chapter is intended for **administrators, SREs, and integrators**.

---

## 1. REST API (Django REST Framework)

All `/api/` endpoints require authentication (Session or Basic) and enforce RBAC:

| Endpoint | Methods | Role | Description |
|---|---|---|---|
| `/api/dashboard/` | `GET` | any | Status counts & eligible list |
| `/api/resources/` | `GET` | any | Filterable list (`status`, `type`, `q`) |
| `/api/resources/<vmid>/` | `GET`, `PATCH` | operator+ | View guest or update manual `owner` |
| `/api/resources/<vmid>/action/` | `POST` | operator+ | `start`, `shutdown`, `stop`, or `hold` |
| `/api/rules/global/` | `GET`, `PATCH` | admin | Read/update global rules |
| `/api/rules/run/` | `POST` | admin | Trigger rule cycle (`dry_run`, `force`) |
| `/api/collect/` | `POST` | admin | Trigger immediate collection |
| `/api/whitelist/` | CRUD | admin | Manage whitelist (+ `/export/`, `/import/`) |
| `/api/overrides/` | CRUD | admin | Manage per-VMID overrides |
| `/api/holds/` | CRUD | operator+ | Manage temporary holds |
| `/api/settings/proxmox/` | `GET`, `PATCH` | admin | Read/update Proxmox API settings |
| `/api/settings/proxmox/test/` | `POST` | admin | Test Proxmox API connectivity |
| `/api/backup/export/?format=json\|yaml` | `GET` | admin | Export configuration & state backup |
| `/api/audit/` · `/api/actions/` | `GET` | any | Recent audit & action logs |

---

## 2. Interactive SSH TUI (Textual)

Connect via SSH to your LXC/VM and launch:

```bash
/opt/pmx-resources-saver/.venv/bin/python /opt/pmx-resources-saver/manage.py run_tui
```

Use the tabs (*Status*, *Reports*, *Whitelist*, *Actions*) and keyboard shortcuts:
- `r` — refresh data
- `d` — run dry-run simulation
- `q` — quit

---

## 3. Prometheus Metrics (`/metrics`)

Scrape `https://<host>:8443/metrics` to monitor:
- `pmx_saver_resources_total`
- `pmx_saver_resources_by_status{status="running|stopped|paused"}`
- `pmx_saver_templates_total`
- `pmx_saver_resources_eligible`
- `pmx_saver_resources_notify_due`
- `pmx_saver_resources_protected{reason="whitelist|hold"}`
- `pmx_saver_dry_run`
- `pmx_saver_action_logs_total`

---

## 4. State Backup & CLI Commands

```bash
# Export JSON/YAML backup to file
python manage.py export_backup --format json --output backup.json

# Export and email backup using configured SMTP
python manage.py export_backup --format yaml --email ops@example.com

# Run a single collection or rule dry-run
python manage.py collect_proxmox
python manage.py run_rules --dry-run --force
```

---

## 5. Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `GET version failed: timed out` | Wrong IP/port or firewall ACL blocking `:8006` (direct node) / `:443` (reverse proxy). Verify with `curl -k https://<host>:<port>/api2/json/version`. |
| `HTTP 401` on Proxmox test | Invalid Token ID/Secret or missing `VM.Audit` / `Sys.Audit` permissions. |
| AD/LDAP timeout | Container cannot reach primary DC on port `389`/`636`. Try a secondary DC IP reachable from the LXC subnet. |
| PDF falls back to plain text | WeasyPrint or system libs missing. Install `libpango-1.0-0 libharfbuzz0b libpangoft2-1.0-0` and `pip install weasyprint`. |
| Teams webhook returns `202` but no card appears | Ensure the Power Automate workflow uses the *Post card in a chat or channel* action reading the Adaptive Card from `triggerBody()['attachments']`. |
| Check service logs on LXC/VM | `journalctl -u pmx-saver-web.service -f` or `journalctl -u pmx-saver-scheduler.service -f`. |
