# pmx-resources-saver — Complete User Manual & Guide

> Navigation: [Back to main README](../README.md) · [Português](../README.pt-BR.md) · [Español](../README.es.md)

This manual is organized by **topic**, **skill level**, and **real-world scenario** — from first-time users to cluster administrators and automation engineers.

---

## Choose Your Path

| Level | Audience | Recommended Chapters |
|---|---|---|
| **Beginner** | Operators & Viewers who check status, hold VMs, or download reports | [02 — Basic Usage & Interface](02-guia-basico.md) |
| **Intermediate** | Admins configuring Proxmox, rules, whitelists, reports, and Teams/SMTP alerts | [01 — Installation & Deployment](01-instalacao.md) · [03 — Rules & Automation](03-regras-e-automacao.md) · [04 — Reports & Notifications](04-relatorios-e-notificacoes.md) |
| **Advanced** | Security, SSO/AD/LDAP, MFA, REST API, SSH TUI, Prometheus, and backups | [05 — Authentication & Security](05-autenticacao-seguranca.md) · [06 — Advanced Operations & Troubleshooting](06-operacao-avancada.md) |

---

## Table of Contents

1. **[01 — Installation & Deployment](01-instalacao.md)** — LXC Debian 12, Docker Compose, VM/Bare-metal, TLS/HTTPS, first admin user, and upgrades.
2. **[02 — Basic Usage & Interface](02-guia-basico.md)** — Login, collapsible sidebar, Light/Dark themes, Dashboard KPIs, Resources, customizable columns, manual actions, and built-in Help.
3. **[03 — Rules & Automation](03-regras-e-automacao.md)** — Precedence model, `Y days` (running & paused), scheduling modes, Dry-Run, Whitelist (UI + YAML/JSON), Overrides, and Temporary Holds.
4. **[04 — Reports & Notifications](04-relatorios-e-notificacoes.md)** — On-demand HTML/PDF (A4 landscape)/CSV, schedules, SMTP, and **Microsoft Teams via Power Automate (Adaptive Card v1.4)**.
5. **[05 — Authentication & Security](05-autenticacao-seguranca.md)** — RBAC roles, Users management, Proxmox Auth, AD/OpenLDAP, TOTP MFA, minimal Proxmox token permissions, and connection tests.
6. **[06 — Advanced Operations & Troubleshooting](06-operacao-avancada.md)** — REST API (DRF), Textual TUI via SSH, Prometheus `/metrics`, state backup export, CLI commands, and common fixes.

---

## Visual Preview (Light & Dark Themes)

All screenshots below use **anonymized demo data** (`pve-node-01..03`, `example.com`).

### Dashboard — Light vs Dark
| Light Theme | Dark Theme |
|---|---|
| ![Dashboard Light](images/dashboard-light.png) | ![Dashboard Dark](images/dashboard-dark.png) |

### Resources — Light vs Dark
| Light Theme | Dark Theme |
|---|---|
| ![Resources Light](images/resources-light.png) | ![Resources Dark](images/resources-dark.png) |
