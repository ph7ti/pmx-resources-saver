#!/usr/bin/env bash
# Community Scripts style installer for pmx-resources-saver (Debian 12 LXC unprivileged)
set -euo pipefail

APP_DIR="/opt/pmx-resources-saver"
REPO_URL="${REPO_URL:-https://github.com/ph7ti/pmx-resources-saver.git}"
SOURCE_TAR="${SOURCE_TAR:-}"
CERT_DIR="${APP_DIR}/certs"

echo "[1/7] Installing system dependencies..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  python3 python3-venv python3-pip git curl ca-certificates openssl openssh-server \
  libpango-1.0-0 libharfbuzz0b libpangoft2-1.0-0 libgdk-pixbuf-2.0-0 libffi-dev shared-mime-info

echo "[2/7] Deploying application to ${APP_DIR}..."
mkdir -p "${APP_DIR}"
if [ -n "${SOURCE_TAR}" ] && [ -f "${SOURCE_TAR}" ]; then
  tar -xzf "${SOURCE_TAR}" -C "${APP_DIR}"
elif [ -n "${REPO_URL}" ]; then
  if [ ! -d "${APP_DIR}/.git" ]; then
    rm -rf "${APP_DIR}"
    git clone "${REPO_URL}" "${APP_DIR}"
  else
    git -C "${APP_DIR}" pull --ff-only
  fi
elif [ -f "${APP_DIR}/manage.py" ]; then
  echo "  -> Using existing files in ${APP_DIR}."
else
  echo "ERROR: Provide SOURCE_TAR, REPO_URL, or pre-populate ${APP_DIR}." >&2
  exit 1
fi

cd "${APP_DIR}"

echo "[3/7] Creating virtual environment and installing Python packages..."
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "[4/7] Preparing environment configuration..."
if [ ! -f .env ]; then
  cp .env.example .env
  SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(50))')"
  CT_IP="$(hostname -I | awk '{print $1}')"
  sed -i "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=${SECRET}|" .env
  sed -i "s|^DJANGO_DEBUG=.*|DJANGO_DEBUG=false|" .env
  sed -i "s|^DJANGO_ALLOWED_HOSTS=.*|DJANGO_ALLOWED_HOSTS=${CT_IP},localhost,127.0.0.1|" .env
  sed -i "s|^DJANGO_CSRF_TRUSTED_ORIGINS=.*|DJANGO_CSRF_TRUSTED_ORIGINS=https://${CT_IP}:8443,https://localhost:8443|" .env
  chmod 600 .env
  echo "  -> Created .env (edit PROXMOX_* credentials or use /settings/ in the GUI)."
fi

echo "[5/7] Generating self-signed TLS certificate (if missing)..."
mkdir -p "${CERT_DIR}"
if [ ! -f "${CERT_DIR}/server.crt" ] || [ ! -f "${CERT_DIR}/server.key" ]; then
  CT_IP="$(hostname -I | awk '{print $1}')"
  CT_HOST="$(hostname)"
  openssl req -x509 -nodes -days 825 -newkey rsa:2048 \
    -keyout "${CERT_DIR}/server.key" \
    -out "${CERT_DIR}/server.crt" \
    -subj "/CN=${CT_HOST}" \
    -addext "subjectAltName=DNS:localhost,DNS:${CT_HOST},IP:${CT_IP},IP:127.0.0.1" >/dev/null 2>&1
  chmod 600 "${CERT_DIR}/server.key"
  chmod 644 "${CERT_DIR}/server.crt"
fi

echo "[6/7] Running migrations, collectstatic, and initializing roles..."
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py init_app

echo "[7/7] Installing and starting systemd services..."
cp deploy/pmx-saver-web.service /etc/systemd/system/
cp deploy/pmx-saver-scheduler.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now pmx-saver-web.service pmx-saver-scheduler.service

CT_IP="$(hostname -I | awk '{print $1}')"
echo "Installation complete!"
echo "  - Web GUI: https://${CT_IP}:8443/dashboard/"
echo "  - Metrics: https://${CT_IP}:8443/metrics"
echo "  - TUI:     ${APP_DIR}/.venv/bin/python ${APP_DIR}/manage.py run_tui"
