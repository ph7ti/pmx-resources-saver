# 01 — Installation & Deployment

[← Manual Index](README.md) · [Next: Basic Usage & Interface →](02-guia-basico.md)

This guide covers all three supported deployment scenarios and initial cluster setup.

---

## Prerequisites

- **Proxmox VE 8.x or 9.x** cluster (single node or multi-node).
- Network access from the app host to the Proxmox API (`:8006` direct or `:443` behind a reverse proxy).
- A dedicated Proxmox API Token with **minimal required permissions**:
  - `VM.Audit`
  - `VM.PowerMgmt`
  - `Sys.Audit`

> **Security Tip:** Create a dedicated user (e.g., `pmx-saver@pve`) instead of reusing a personal administrator account.

---

## Scenario A — LXC Debian 12 (Unprivileged — Recommended)

Recommended container specs:
- **1 vCPU**, **512 MB RAM**, **512 MB swap**, **8 GB disk**
- **Unprivileged:** enabled (`unprivileged=1`)
- **Features:** `nesting=1`
- **Network:** DHCP or static IP with reachability to Proxmox API

Run the installer inside the container:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ph7ti/pmx-resources-saver/main/deploy/install.sh)"
```

What `install.sh` performs:
1. Installs Python, venv, Git, OpenSSL, and WeasyPrint system libraries (`libpango`, `libharfbuzz`, etc.).
2. Clones the repository to `/opt/pmx-resources-saver`.
3. Creates `.venv` and installs `requirements.txt`.
4. Generates `.env` with a strong random `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=false`, `DJANGO_ALLOWED_HOSTS`, and `DJANGO_CSRF_TRUSTED_ORIGINS`.
5. Generates a self-signed TLS certificate (RSA 2048 with SAN) in `/opt/pmx-resources-saver/certs/`.
6. Runs `migrate`, `collectstatic`, and `init_app` (creates `admin`, `operator`, `viewer` roles and default `GlobalRule`).
7. Enables and starts `pmx-saver-web.service` (Gunicorn HTTPS on `:8443`) and `pmx-saver-scheduler.service`.

Create the first administrator:

```bash
cd /opt/pmx-resources-saver
.venv/bin/python manage.py createsuperuser
```

---

## Scenario B — Docker / Docker Compose

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git
cd pmx-resources-saver
cp .env.example .env
# Edit DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, and PROXMOX_* in .env
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

- Web UI: `http://<host>:8443/dashboard/` (use Traefik/Nginx/Caddy for TLS termination in production).
- Metrics: `http://<host>:8443/metrics`.

---

## Scenario C — VM / Bare-metal (Debian 12 / Ubuntu 22.04–24.04)

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git /opt/pmx-resources-saver
bash /opt/pmx-resources-saver/deploy/install.sh
```

---

## Post-Install Verification

1. Open `https://<host>:8443/login/` and sign in with your admin account.
2. Go to **Settings** (`/settings/`), enter your Proxmox Host, Port (`8006` direct or `443` proxy), Token ID, and Token Secret.
3. For self-signed lab certificates, leave **Validate SSL certificate** unchecked.
4. Click **Save & Test Connection** — verify the version, online nodes, and guest count.
5. Click **Collect now** to perform your first read-only inventory import.

## Updating an Existing LXC / VM Installation

```bash
cd /opt/pmx-resources-saver
git pull --ff-only
.venv/bin/pip install -r requirements.txt -q
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py collectstatic --noinput
systemctl restart pmx-saver-web.service pmx-saver-scheduler.service
```
