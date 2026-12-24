<div align="center">
  <img src="static/img/icon.png" alt="pmx-resources-saver" width="84" />
  <h1>pmx-resources-saver</h1>
  <p><strong>Apagado automático, informes y auditoría de VMs y contenedores LXC inactivos en clústeres Proxmox VE 8.x / 9.x.</strong></p>
  <p>
    <a href="README.md">English</a> ·
    <a href="README.pt-BR.md">Português (BR)</a> ·
    <a href="README.es.md"><strong>Español</strong></a> ·
    <a href="docs/README.md"><strong>Manual de Uso</strong></a>
  </p>
  <p>
    <img alt="Version" src="https://img.shields.io/badge/version-v1.0.0-blue" />
    <img alt="License" src="https://img.shields.io/badge/license-MITNC-orange" />
    <img alt="Proxmox" src="https://img.shields.io/badge/Proxmox%20VE-8.x%20%7C%209.x-E57000" />
    <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB" />
  </p>
</div>

---

## Descripción General y Alcance

Los entornos de prueba y laboratorio en Proxmox VE suelen acumular VMs y LXCs encendidos durante semanas, consumiendo CPU, RAM y almacenamiento. **pmx-resources-saver** supervisa el clúster, rastrea propietarios y contadores de acciones, notifica antes del vencimiento y apaga de forma segura los recursos que superan el límite configurado.

- **En alcance:** recolección periódica, reglas de apagado, whitelist/overrides/holds temporales, `shutdown` ordenado → timeout → `stop` forzado, informes HTML/PDF/CSV, notificaciones SMTP y Microsoft Teams (Power Automate Adaptive Card), GUI Web, API REST, TUI SSH, Prometheus `/metrics`, RBAC, AD/LDAP, Proxmox Auth, MFA TOTP, auditoría y backup exportable.
- **Fuera de alcance:** encendido automático de VMs, redimensionamiento de recursos, migración de VMs o gestión de snapshots/backups de guests.

---

## Características Principales

- **Colector Inteligente:** consulta `/cluster/resources` y `/cluster/tasks` (sin retroactividad; excluye el propio token del servicio de los contadores; elimina contadores si el recurso desaparece).
- **Propietario Automático:** asigna al primer usuario (no servicio) que interactuó con el recurso como `owner` (editable manualmente).
- **Precedencia de Reglas:** `Whitelist activa` > `Hold temporal` > `Override por ID` > `Estándar global (Y días)`. Los recursos pausados se evalúan por *downtime* con el mismo límite; las plantillas siempre se ignoran.
- **Modos de Programación:** mutuamente excluyentes — hora fija (`fixed_time`) o `X veces/día` (`times_per_day`) dentro de una ventana.
- **Ejecución Segura:** modo `dry-run`, `shutdown` ordenado con respaldo a `stop` forzado y reintentos configurables.
- **GUI Web Moderna:** barra lateral vertical colapsable (se expande al pasar el mouse), tema claro/oscuro, KPIs interactivos en Dashboard, selector de columnas en Recursos, i18n (`en`, `pt-br`, `es`) y página de **Ayuda** (`/help/`).
- **Autenticación y Seguridad:** cuentas locales, **Proxmox Auth**, **AD/OpenLDAP** (`ldap3`), **MFA TOTP** opcional (RFC 6238), RBAC (`admin`, `operator`, `viewer`), sesión de 10 min con *Recordarme* y pruebas de conexión en `/settings/`.
- **Informes y Alertas:** **HTML / PDF (A4 horizontal vía WeasyPrint) / CSV** bajo demanda (sin retención en disco), programaciones semanales/mensuales, SMTP y webhook (soporte nativo para **Adaptive Card v1.4** de Microsoft Teams vía Power Automate).
- **Operación:** **TUI Textual** vía SSH, `/metrics` Prometheus y exportación de backup JSON/YAML.

---

## Escenarios de Despliegue

### 1. LXC (Debian 12 no privilegiado — estilo Community Scripts)

Recursos recomendados: **1 vCPU / 512 MB RAM / 8 GB disco** (`unprivileged=1`, `nesting=1`).

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ph7ti/pmx-resources-saver/main/deploy/install.sh)"
```

Cree su usuario administrador:

```bash
cd /opt/pmx-resources-saver
.venv/bin/python manage.py createsuperuser
```

### 2. Docker / Docker Compose

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git
cd pmx-resources-saver
cp .env.example .env   # Configure DJANGO_SECRET_KEY y PROXMOX_*
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

### 3. VM / Bare-metal (Debian 12 / Ubuntu 22.04–24.04)

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git /opt/pmx-resources-saver
bash /opt/pmx-resources-saver/deploy/install.sh
```

---

## Configuración y Seguridad

- **Permisos mínimos necesarios para el token Proxmox:** `VM.Audit`, `VM.PowerMgmt`, `Sys.Audit`.
- **Nunca suba secretos:** `.env`, `db.sqlite3` y `certs/` están excluidos en `.gitignore`.
- **Modo seguro:** mantenga `dry_run` habilitado hasta revisar los recursos elegibles en `/dashboard/` y `/audit/`.

---

## Comandos Útiles y Pruebas

```bash
python manage.py collect_proxmox                  # Ciclo de recolección (solo lectura)
python manage.py run_rules --dry-run --force      # Simulación segura de reglas
python manage.py run_scheduler [--once]           # Bucle de colector + alertas + reglas
python manage.py run_tui                          # Interfaz TUI Textual (SSH)
python manage.py export_backup --format json|yaml # Exportar backup de configuración
python manage.py test tests                       # Ejecutar pruebas automatizadas (21 pruebas)
```

---

## Licencia

Publicado bajo la licencia **MIT Non-Commercial License (MITNC)** — consulte [LICENSE](LICENSE).
Copyright (c) 2026 Raphael Matheus (`ph7ti`).
