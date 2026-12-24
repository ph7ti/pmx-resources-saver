<div align="center">
  <img src="static/img/icon.png" alt="pmx-resources-saver" width="84" />
  <h1>pmx-resources-saver</h1>
  <p><strong>Automated idle VM &amp; LXC shutdown, reporting, and auditing for Proxmox VE 8.x / 9.x clusters.</strong></p>
  <p>
    <a href="README.md"><strong>English</strong></a> ·
    <a href="README.pt-BR.md">Português (BR)</a> ·
    <a href="README.es.md">Español</a> ·
    <a href="docs/README.md"><strong>User Manual</strong></a>
  </p>
  <p>
    <img alt="Version" src="https://img.shields.io/badge/version-v1.0.0-blue" />
    <img alt="License" src="https://img.shields.io/badge/license-MITNC-orange" />
    <img alt="Proxmox" src="https://img.shields.io/badge/Proxmox%20VE-8.x%20%7C%209.x-E57000" />
    <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB" />
  </p>
</div>

---

## Overview & Scope

Test and lab Proxmox VE environments frequently accumulate VMs and LXC containers left running for weeks, wasting CPU, RAM, and storage. **pmx-resources-saver** monitors your cluster, tracks ownership and action counters, notifies owners before shutdown, and safely turns off resources that exceed configurable runtime limits.

- **In scope:** periodic inventory & task collection, configurable shutdown rules, whitelist/overrides/temporary holds, graceful `shutdown` → timeout → forced `stop`, HTML/PDF/CSV reports, SMTP & Microsoft Teams (Power Automate Adaptive Card) notifications, Web GUI, REST API, Textual SSH TUI, Prometheus `/metrics`, RBAC, AD/LDAP, Proxmox Auth, TOTP MFA, audit logs, and state backup export.
- **Out of scope:** auto-starting VMs, resizing CPU/RAM/disk, migrating VMs, or managing guest snapshots/backups.

---

## Key Features

- **Smart Collector:** reads `/cluster/resources` and `/cluster/tasks` (no retroactivity; excludes the service's own API token from counters; removes counters when a guest disappears).
- **Automatic Owner Tracking:** assigns the first non-service user interacting with a guest as `owner` (editable manually in GUI/API).
- **Rules Engine Precedence:** `Active Whitelist` > `Temporary Hold` > `Per-ID Override` > `Global Default (Y days)`. Paused guests are measured by downtime using the same `Y days` limit; templates are always ignored.
- **Scheduling Modes:** mutually exclusive `fixed_time` (e.g., `23:00`) or `times_per_day` inside a configurable window.
- **Safe Execution:** built-in `dry-run` mode, graceful `shutdown` with configurable timeout fallback to forced `stop`, and API retry policy.
- **Modern Web GUI:** collapsible vertical sidebar (auto-expands on hover), light/dark theme toggle, clickable Dashboard KPIs, customizable column picker in Resources, i18n (`en`, `pt-br`, `es`), and built-in **Help** page (`/help/`).
- **Authentication & Security:** Local accounts, **Proxmox VE Auth**, **AD/OpenLDAP** (`ldap3`), optional **TOTP MFA** (RFC 6238), RBAC (`admin`, `operator`, `viewer`), 10-minute session timeout with *Remember me*, and live connection tests in `/settings/`.
- **Reports & Alerts:** on-demand **HTML / PDF (A4 landscape via WeasyPrint) / CSV** with zero disk retention, scheduled weekly/monthly definitions, SMTP and webhook delivery (native **Microsoft Teams Power Automate Adaptive Card v1.4** support).
- **Operations:** interactive **Textual TUI** over SSH, Prometheus `/metrics`, and JSON/YAML state backup export.

---

## Architecture & Tech Stack

| Layer | Technology |
|---|---|
| Backend | Django + Django REST Framework |
| Production WSGI / Static | Gunicorn (HTTPS) + WhiteNoise |
| Database | SQLite (default; PostgreSQL/MariaDB ready) |
| HTTP Client | `httpx` |
| Auth | Django ModelBackend, Proxmox `/access/ticket`, `ldap3`, pure-Python TOTP |
| PDF Rendering | WeasyPrint (A4 landscape HTML → PDF, pure-Python fallback) |
| TUI | Textual |
| Observability | `/metrics` (Prometheus exposition format) |

### Project Structure

```text
pmx-resources-saver/
├── config/          # Django settings, root URLs, WSGI
├── core/            # Models, RBAC roles, auth backends, TOTP MFA, /metrics, backup, CLI commands
├── proxmox/         # Proxmox VE REST client, collector, runtime config & connection tester
├── rules/           # Evaluation engine, shutdown executor, whitelist YAML/JSON IO
├── reports/         # In-memory HTML / PDF / CSV report generator
├── notifications/   # SMTP & webhook service (with Power Automate Teams Adaptive Cards)
├── api/             # REST API (DRF) serializers, permissions, views
├── web/             # Web GUI views & routes
├── tui/             # Interactive Textual TUI
├── templates/       # Web UI & report HTML templates
├── deploy/          # Community Scripts installer (install.sh) & systemd units
├── tests/           # Automated test suite
├── Dockerfile
└── docker-compose.yml
```

---

## Deployment Scenarios

### 1. LXC (Debian 12 unprivileged — Community Scripts style)

Recommended resources: **1 vCPU / 512 MB RAM / 8 GB disk** (`unprivileged=1`, `nesting=1`, DHCP or static IP).

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ph7ti/pmx-resources-saver/main/deploy/install.sh)"
```

The script automatically installs dependencies (including WeasyPrint libs), creates `.venv`, generates `.env` and a self-signed TLS certificate (`certs/`), runs migrations, `collectstatic`, `init_app`, and enables `pmx-saver-web.service` (Gunicorn HTTPS on `:8443`) and `pmx-saver-scheduler.service`.

Create your first admin user:

```bash
cd /opt/pmx-resources-saver
.venv/bin/python manage.py createsuperuser
```

### 2. Docker / Docker Compose

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git
cd pmx-resources-saver
cp .env.example .env   # Edit DJANGO_SECRET_KEY and PROXMOX_* variables
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

- Web GUI: `http://<host>:8443/dashboard/` (place behind Traefik/Nginx for HTTPS)
- Metrics: `http://<host>:8443/metrics`

### 3. VM / Bare-metal (Debian 12 / Ubuntu 22.04–24.04)

Use the same installer script with `systemd`:

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git /opt/pmx-resources-saver
bash /opt/pmx-resources-saver/deploy/install.sh
```

---

## Configuration & Security

- **Minimal Proxmox API Token permissions:** `VM.Audit`, `VM.PowerMgmt`, `Sys.Audit`.
- **Never commit secrets:** `.env`, `db.sqlite3`, and `certs/` are excluded by `.gitignore`.
- **Runtime configuration:** Proxmox connection, Proxmox Auth, AD/LDAP, SMTP, and webhook settings can be managed and tested directly in the Web GUI (`/settings/` and `/reports/`).
- **Start safely:** keep `dry_run` enabled until you review eligible guests in `/dashboard/` and `/audit/`.

---

## Common Commands & Testing

```bash
python manage.py collect_proxmox                  # Run a single read-only inventory/task collection
python manage.py run_rules --dry-run --force      # Simulate rule evaluation safely
python manage.py run_scheduler [--once]           # Start background collector + notifier + rules loop
python manage.py run_tui                          # Launch interactive Textual TUI (SSH)
python manage.py export_backup --format json|yaml # Export rules, whitelist, overrides, holds, manual owners
python manage.py test tests                       # Run automated test suite (21 tests)
```

---

## Maintenance Guidelines

When extending the project:
- Keep changes minimal and scoped to the owning module (`proxmox/`, `rules/`, `reports/`, `notifications/`, `api/`, `web/`, `tui/`).
- Never hardcode credentials, IPs, domains, or tokens in source files or documentation.
- Run `python manage.py test tests` and update the READMEs when adding user-facing features or configuration keys.

---

## License

Released under the **MIT Non-Commercial License (MITNC)** — see [LICENSE](LICENSE).
Copyright (c) 2026 Raphael Matheus (`ph7ti`).
