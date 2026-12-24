<div align="center">
  <img src="static/img/icon.png" alt="pmx-resources-saver" width="84" />
  <h1>pmx-resources-saver</h1>
  <p><strong>Desligamento automático, relatórios e auditoria de VMs e containers LXC ociosos em clusters Proxmox VE 8.x / 9.x.</strong></p>
  <p>
    <a href="README.md">English</a> ·
    <a href="README.pt-BR.md"><strong>Português (BR)</strong></a> ·
    <a href="README.es.md">Español</a> ·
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

## Visão Geral e Escopo

Ambientes de testes e laboratório em Proxmox VE acumulam VMs e LXCs ligados por longos períodos, desperdiçando CPU, RAM e armazenamento. O **pmx-resources-saver** monitora o cluster, acompanha owners e contadores de ações, notifica antes do prazo e desliga com segurança recursos que ultrapassam o limite configurado.

- **Dentro do escopo:** coleta periódica de inventário/tasks, regras de desligamento, whitelist/overrides/holds temporários, `shutdown` gracioso → timeout → `stop` forçado, relatórios HTML/PDF/CSV, notificações SMTP e Microsoft Teams (Power Automate Adaptive Card), GUI Web, API REST, TUI via SSH, Prometheus `/metrics`, RBAC, AD/LDAP, Proxmox Auth, MFA TOTP, auditoria e backup exportável.
- **Fora do escopo:** ligar VMs automaticamente, redimensionar CPU/RAM/disco, migrar VMs ou gerenciar snapshots/backups de guests.

---

## Principais Funcionalidades

- **Coletor Inteligente:** consome `/cluster/resources` e `/cluster/tasks` (sem retroatividade; ignora ações do próprio token do serviço nos contadores; remove contadores quando o guest sai do inventário).
- **Rastreamento de Owner:** define o primeiro usuário não-serviço que interagiu com o recurso como `owner` (editável manualmente na GUI/API).
- **Precedência de Regras:** `Whitelist ativa` > `Hold temporário` > `Override por ID` > `Padrão global (Y dias)`. Guests pausados usam o mesmo limite `Y dias` medido em *downtime*; templates são sempre ignorados.
- **Modos de Agendamento:** mutuamente exclusivos — horário fixo (`fixed_time`) ou `X vezes/dia` (`times_per_day`) dentro de uma janela.
- **Execução Segura:** modo `dry-run` nativo, `shutdown` gracioso com timeout configurável e fallback para `stop` forçado, além de política de retry.
- **GUI Web Moderna:** sidebar vertical recolhível (expande no hover), alternância claro/escuro, KPIs clicáveis no Dashboard, seletor de colunas em Recursos, i18n (`pt-br`, `en`, `es`) e página de **Ajuda** (`/help/`).
- **Autenticação e Segurança:** contas locais, **Proxmox Auth**, **AD/OpenLDAP** (`ldap3`), **MFA TOTP** opcional (RFC 6238), RBAC (`admin`, `operator`, `viewer`), sessão de 10 min com *Lembrar-me* e botões de teste de conexão em `/settings/`.
- **Relatórios e Alertas:** **HTML / PDF (A4 paisagem via WeasyPrint) / CSV** sob demanda (sem retenção em disco), agendamentos semanal/mensal, SMTP e webhook (suporte nativo a **Adaptive Card v1.4** para Microsoft Teams via Power Automate).
- **Operação:** **TUI Textual** via SSH, `/metrics` Prometheus e backup exportável em JSON/YAML.

---

## Arquitetura e Stack

| Camada | Tecnologia |
|---|---|
| Backend | Django + Django REST Framework |
| WSGI / Estáticos | Gunicorn (HTTPS) + WhiteNoise |
| Banco de Dados | SQLite (padrão; pronto para PostgreSQL/MariaDB) |
| Cliente HTTP | `httpx` |
| Autenticação | ModelBackend, Proxmox `/access/ticket`, `ldap3`, TOTP em Python puro |
| PDF | WeasyPrint (HTML → PDF A4 paisagem, com fallback puro em Python) |
| TUI | Textual |
| Observabilidade | `/metrics` (formato Prometheus) |

---

## Cenários de Deploy

### 1. LXC (Debian 12 unprivileged — padrão Community Scripts)

Recursos recomendados: **1 vCPU / 512 MB RAM / 8 GB disco** (`unprivileged=1`, `nesting=1`, DHCP ou IP fixo).

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ph7ti/pmx-resources-saver/main/deploy/install.sh)"
```

O script instala dependências (incluindo libs do WeasyPrint), cria `.venv`, gera `.env` e certificado TLS self-signed (`certs/`), executa `migrate`, `collectstatic`, `init_app` e ativa `pmx-saver-web.service` (Gunicorn HTTPS na porta `:8443`) e `pmx-saver-scheduler.service`.

Crie seu usuário administrador:

```bash
cd /opt/pmx-resources-saver
.venv/bin/python manage.py createsuperuser
```

### 2. Docker / Docker Compose

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git
cd pmx-resources-saver
cp .env.example .env   # Ajuste DJANGO_SECRET_KEY e variáveis PROXMOX_*
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

- GUI Web: `http://<host>:8443/dashboard/` (recomendado Traefik/Nginx para HTTPS)
- Métricas: `http://<host>:8443/metrics`

### 3. VM / Bare-metal (Debian 12 / Ubuntu 22.04–24.04)

```bash
git clone https://github.com/ph7ti/pmx-resources-saver.git /opt/pmx-resources-saver
bash /opt/pmx-resources-saver/deploy/install.sh
```

---

## Configuração e Segurança

- **Permissões mínimas necessárias para o token Proxmox:** `VM.Audit`, `VM.PowerMgmt`, `Sys.Audit`.
- **Nunca versione segredos:** `.env`, `db.sqlite3` e `certs/` estão ignorados no `.gitignore`.
- **Configuração via GUI:** Proxmox, Proxmox Auth, AD/LDAP, SMTP e webhook podem ser configurados e testados diretamente em `/settings/` e `/reports/`.
- **Comece com segurança:** mantenha `dry_run` ativo até revisar os recursos elegíveis em `/dashboard/` e `/audit/`.

---

## Comandos Úteis e Testes

```bash
python manage.py collect_proxmox                  # Executa um ciclo de coleta (somente leitura)
python manage.py run_rules --dry-run --force      # Simula avaliação de regras
python manage.py run_scheduler [--once]           # Loop de coleta + notificações + regras
python manage.py run_tui                          # Abre a TUI Textual (SSH)
python manage.py export_backup --format json|yaml # Exporta estado/configuração
python manage.py test tests                       # Executa a suíte de testes (21 testes)
```

---

## Licença

Distribuído sob a licença **MIT Non-Commercial License (MITNC)** — veja [LICENSE](LICENSE).
Copyright (c) 2026 Raphael Matheus (`ph7ti`).
