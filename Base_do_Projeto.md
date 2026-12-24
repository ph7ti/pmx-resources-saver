# pmx-resources-saver — Planejamento do Projeto

> **Documento de planejamento** — gerado a partir da entrevista de requisitos.

---

## 1. Visão Geral

**pmx-resources-saver** é um serviço de gerenciamento avançado de recursos para Proxmox VE, cujo propósito principal é **desligar VMs e containers LXC que permanecem ligados por tempo além do permitido** em ambientes de testes/laboratório, com foco em economia de recursos.

| Item | Valor |
|---|---|
| Nome do projeto | `pmx-resources-saver` (renomeado de `pmx-optimization-resources`) |
| Tipo de entrega | Aplicação web + TUI, empacotada como LXC |
| Alvo de deploy | LXC unprivileged em Proxmox VE 8.x/9.x |
| Modelo de distribuição | Community Scripts (script de instalação) |
| Acesso à API Proxmox | API Token dedicado (`otimizador@pve`) |
| Escopo funcional | Desligamento automático, whitelist, relatórios, auditoria |
| Fora de escopo | Ligar VMs automaticamente, redimensionar recursos, migrar VMs, gerenciar snapshots/backups |

### 1.1 Problema resolvido
Ambientes de testes acumulam VMs/LXCs ligadas por longos períodos sem uso, consumindo CPU, RAM e armazenamento. O `pmx-resources-saver` monitora, reporta e desliga automaticamente esses recursos conforme regras configuráveis, mantendo visibilidade total (owners, uptime, contadores de ações) e respeitando recursos fixos/whitelist.

---

## 2. Escopo

### 2.1 Dentro do escopo
- Monitoramento periódico de VMs e LXCs (cluster com 2+ nodes).
- Regras de desligamento por tempo ligado, com janela/horário e override por ID.
- Whitelist (recursos fixos) com justificativa e expiração.
- Shutdown gracioso com fallback para `stop` forçado.
- Coleta e persistência de contadores (`start`, `pause`, `shutdown`, `stop`) e histórico de status/uptime.
- Relatórios HTML/PDF/CSV, diários/semanais/mensais, com entrega via GUI e e-mail.
- GUI Web multilíngue (en/pt/es) com autenticação local + AD/LDAP opcional + MFA opcional.
- TUI via SSH.
- Auditoria completa das ações do serviço.
- Observabilidade (`/metrics` Prometheus) e alertas (e-mail/webhook).
- Backup do estado do serviço.

### 2.2 Fora do escopo
- Ligar VMs automaticamente.
- Redimensionar recursos (CPU/RAM/disco).
- Migrar VMs entre nodes.
- Gerenciar snapshots ou backups das VMs/LXCs monitoradas.

---

## 3. Requisitos Funcionais

### 3.1 Coleta de dados
- **Fonte primária**: API Proxmox (`/cluster/resources`, `/nodes/{node}/qemu`, `/nodes/{node}/lxc`, `/cluster/tasks`, `/cluster/audit`).
- **Frequência de coleta**: configurável (1 min, 5 min ou 15 min).
- **Owner**: campo `owner` da VM/LXC; se vazio → `desconhecido`.
- **Changed by**: correlação `UPID → user` via `cluster/tasks` + `cluster/audit`, restrita a ações de **start/stop/shutdown/pause/suspend**.
- **Contadores**: iniciam na instalação do serviço (sem retroatividade); ações executadas pelo próprio token do serviço **não** incrementam contadores; contadores são removidos se o recurso for removido/substituído.
  - `count_start`
  - `count_pause`
  - `count_shutdown` (gracioso)
  - `count_stop` (forçado)
- **Snapshots históricos**: granularidade minuto/hora/dia; retenção padrão de **90 dias detalhado + 2 anos agregado** (configurável).

### 3.2 Regras de desligamento
- **X vezes ao dia**: configurável por GUI (ex.: 4x/dia = a cada 6h).
- **Horário determinado**: horário fixo (ex.: 23:00) ou janela, usando timezone do container.
- **Y dias**: padrão global (ex.: 3 dias) + override por ID (ex.: VM 105 pode ficar 7 dias).
- **Whitelist** (recursos fixos): via GUI, arquivo ou faixa de ID; exige **justificativa/comentário** e **data de expiração**.
- **VM pausada**: **não conta** como ligada para fins de Y dias; deve ser desligada após expiração do prazo.
- **Sequência de desligamento**: `shutdown` gracioso → aguardar timeout (padrão 120s, configurável) → `stop` forçado.
- **Sem confirmação humana** (100% automático).
- **Notificação prévia**: e-mail customizável ao owner/operador X dias/horas antes do desligamento.
- **Dry-run / simulação**: valida regras sem executar ações.
- **Proteção temporária** (“segurar” VM): operador pode estender por N horas via GUI, sem alterar a whitelist.
- **Resiliência a falha da API**: 5 tentativas com intervalo de 30 min entre elas.

### 3.3 Relatórios
- **Formatos**: HTML (visual) com exportação para PDF ou CSV.
- **Entrega**: download via GUI e envio por e-mail (SMTP configurável).
- **Periodicidade**: semanal e/ou mensal, configurável.
  - Ex.: semanal toda segunda/ter/qua/qui/sex às 08:00.
  - Ex.: mensal toda primeira/última segunda… do mês.
- **Janela do relatório**: 24h, 7, 15, 30, 60 ou 90 dias.
- **Destinatários**: configuráveis pela GUI.
- **Sem retenção de arquivos de relatório** (dados já persistidos no DB); geração sob demanda disponível via GUI e TUI.
- **Colunas obrigatórias**:
  - `status` (ligada/desligada/pausada)
  - `owner`
  - `born` (data de criação)
  - `changed_by` (quem ligou/desligou/pausou)
  - `uptime` (apenas para ligadas; dias/horas)
  - `downtime` (apenas para desligadas/pausadas; dias/horas)
  - `count_start`, `count_pause`, `count_shutdown`, `count_stop`

### 3.4 Interface Web (GUI)
- Dashboard: totais de ligadas/desligadas/pausadas, próximas a desligar.
- CRUD de regras, whitelist e overrides por ID.
- Configuração de SMTP, AD/LDAP, MFA.
- Visualização e execução de relatórios (sob demanda e agendados).
- Ações manuais: ligar, desligar, pausar.
- Logs/auditoria.
- HTTPS: self-signed e/ou atrás de reverse proxy (Traefik/Nginx).
- Porta padrão configurável (ex.: 8443).
- Multilíngue: **en, pt, es**.
- Autenticação: local (gerida no app) + reuso de usuários Proxmox + AD/LDAP opcional/configurável.
- MFA TOTP opcional.
- Sessões: timeout de 10 min, “lembrar-me”, política de senha forte (≥12 caracteres, alfanuméricos + especiais) para contas locais.
- Perfis: `admin` (regras, whitelist), `operator` (ações manuais), `viewer` (somente relatórios).

### 3.5 Interface TUI (console/SSH)
- Monitorar status.
- Listar relatórios.
- Acionar ações manuais.
- Editar whitelist.
- Acesso por SSH direto no LXC executando o binário.

### 3.6 Auditoria
- Toda ação do próprio serviço (desligamento, dry-run, alteração de regra, whitelist, login, ação manual) registrada com **quem / quando / por quê / o quê**.

---

## 4. Requisitos Não Funcionais

| Categoria | Requisito |
|---|---|
| Desempenho | Coleta incremental; impacto mínimo na API (rate limit interno) |
| Disponibilidade | Operação resiliente a falhas da API (retry 5x/30min) |
| Segurança | Token dedicado com permissões mínimas (`VM.Audit`, `VM.PowerMgmt`, `Sys.Audit`) |
| Segurança | LXC unprivileged; HTTPS; senha forte; MFA opcional |
| Observabilidade | Endpoint `/metrics` (Prometheus); logs estruturados |
| Alertas | E-mail e/ou webhook (API fora, shutdown falhou, etc.) |
| Portabilidade | Base Debian 12 / Ubuntu 22.04–24.04 / Alpine |
| i18n | en, pt, es |
| Resiliência | Dry-run antes de ativar regras |
| Backup | Estado do serviço exportável (SCP/SMTP), periodicidade configurável |

---

## 5. Arquitetura Proposta

### 5.1 Visão de alto nível

```
┌──────────────────────────────────────────────────────────────┐
│  Proxmox VE Cluster (2+ nodes, v8.x/9.x)                     │
│  ├─ Node 1 ─ VMs/LXCs                                        │
│  ├─ Node 2 ─ VMs/LXCs                                        │
│  └─ API :8006 (token otimizador@pve)                         │
└───────────────▲──────────────────────────────────────────────┘
                │ HTTPS (8006) — CA instalada ou validação ignorada
┌───────────────┴──────────────────────────────────────────────┐
│  LXC pmx-resources-saver  (1 vCPU / 512 MB RAM / 8 GB disco) │
│  ┌────────────────────────────────────────────────────────┐  │
│  │  Núcleo (scheduler + collectors + rules engine)        │  │
│  │  ├─ Coletor de status/uptime                           │  │
│  │  ├─ Coletor de tasks/audit (contadores + changed_by)   │  │
│  │  ├─ Motor de regras (X/dia, Y dias, janela, override)  │  │
│  │  ├─ Executor (shutdown → timeout → stop)               │  │
│  │  ├─ Notificador (SMTP / webhook)                       │  │
│  │  └─ Gerador de relatórios (HTML/PDF/CSV)               │  │
│  ├────────────────────────────────────────────────────────┤  │
│  │  Persistência: SQLite (opção Postgres/MariaDB)         │  │
│  ├────────────────────────────────────────────────────────┤  │
│  │  Interface Web (Django ou FastAPI+SPA)  :8443          │  │
│  │  Interface TUI (SSH)                                   │  │
│  │  /metrics (Prometheus)                                 │  │
│  └────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────┘
```

### 5.2 Stack

| Camada | Stack |
|---|---|---|
| Backend | **Django** (auth, admin, ORM, i18n nativos — facilita AD/LDAP, perfis e sessões) |
| Frontend | Templates Django + HTMX/Alpine.js |
| Agendamento | APScheduler |
| BD | SQLite (padrão) / PostgreSQL / MariaDB |
| TUI | Textual ou Rich |

> **Motivo**: Django por já entregar autenticação, perfis, sessões, i18n e admin prontos, reduzindo esforço no gerenciamento de acesso.

### 5.3 Componentes

1. **Collector** — consulta periódica à API (intervalo configurável) e persiste snapshots.
2. **Audit/Task Collector** — correlaciona UPIDs para derivar `changed_by` e contadores.
3. **Rules Engine** — avalia X/dia, Y dias, janela/horário, overrides por ID, whitelist, proteção temporária e expiração.
4. **Executor** — aplica `shutdown` gracioso, aguarda timeout, aplica `stop` forçado; registra auditoria.
5. **Notifier** — e-mails (SMTP) e webhooks; alertas e notificações prévias.
6. **Reporter** — gera relatórios HTML/PDF/CSV sob demanda e agendados.
7. **Scheduler** — orquestra coleta, regras, relatórios e backup.
8. **Web App** — GUI com autenticação, CRUD, dashboard, auditoria.
9. **TUI** — operação via SSH.
10. **Métricas/Alertas** — `/metrics` Prometheus + alertas.
11. **Backup** — exportação periódica do estado (SCP/SMTP).

---

## 6. Modelo de Dados (rascunho conceitual)

### 6.1 Entidades principais

| Entidade | Campos-chave |
|---|---|
| `resource` | id (vmid), type (qemu/lxc), node, name, owner, born_at, status |
| `resource_rule_override` | resource_id, max_days_override, note, updated_by, updated_at |
| `whitelist_entry` | id, escopo (id/faixa/arquivo), resource_id/range, justification, expires_at, created_by |
| `temporary_hold` | id, resource_id, until, reason, created_by |
| `status_snapshot` | resource_id, status, uptime_sec, downtime_sec, collected_at |
| `counter` | resource_id, count_start, count_pause, count_shutdown, count_stop, updated_at |
| `action_log` | id, resource_id, action, actor (user/token), source (manual/auto), reason, timestamp, upid |
| `rule_global` | default_max_days, checks_per_day, schedule_time, timezone, shutdown_timeout_sec, dry_run |
| `notification` | id, resource_id, type, scheduled_at, sent_at, channel, payload |
| `report_schedule` | id, periodicity, weekdays, nth_week, time, window_days, recipients |
| `user` (local) | username, password_hash, role, mfa_secret, failed_attempts, locked_until |
| `auth_provider` | type (local/proxmox/ad/ldap), config (host, bind, base_dn, etc.), enabled |
| `audit_log` | id, actor, action, entity, before/after, timestamp, ip |
| `backup_config` | frequency, target (scp/smtp), credentials_ref |

### 6.2 Regras de negócio
- Contadores são removidos quando o recurso desaparece do inventário.
- `owner` vazio → `desconhecido` na exibição e relatórios.
- Ações cujo token pertence ao próprio serviço **não** incrementam contadores.
- VM pausada: `downtime` cresce, não entra no cômputo de Y dias, e deve ser desligada após expirar o prazo.
- Whitelist expirada → recurso volta a ser elegível automaticamente.
- Override por ID vence o padrão global; whitelist vence override.

---

## 7. Fluxos Principais

### 7.1 Ciclo de coleta
```
Scheduler (1/5/15 min)
  → Coletor consulta API (resources + tasks + audit)
  → Correlaciona UPID→user → atualiza changed_by e contadores
  → Persiste snapshots de status/uptime/downtime
  → Se nova ação manual detectada → log de auditoria
```

### 7.2 Ciclo de desligamento
```
Scheduler (X vezes/dia, na janela/horário configurado)
  → Carrega regras, whitelist, overrides, holds
  → Para cada recurso elegível:
      ├─ dry-run? → apenas registra
      ├─ notificação prévia vencida? → envia e-mail ao owner/operador
      ├─ executa shutdown gracioso
      ├─ aguarda timeout (padrão 120s)
      └─ ainda ligado? → executa stop forçado
  → Registra auditoria e atualiza contadores
  → Se API falhar: retry 5x a cada 30 min
```

### 7.3 Relatórios
```
Scheduler (semanal/mensal) OU ação sob demanda (GUI/TUI)
  → Consulta snapshots no período (24h..90d)
  → Monta HTML → exporta PDF/CSV
  → Disponibiliza download e/ou envia e-mail
```

---

## 8. Interfaces

### 8.1 Web (GUI)
- **Rotas conceituais**: `/dashboard`, `/resources`, `/rules`, `/whitelist`, `/overrides`, `/holds`, `/reports`, `/audit`, `/settings/{auth,smtp,notifications,backup,general}`.
- **Auth**: local + Proxmox + AD/LDAP (provider configurável), MFA TOTP opcional, sessão 10 min com “lembrar-me”.
- **Roles**: `admin`, `operator`, `viewer`.
- **i18n**: en/pt/es.
- **HTTPS**: self-signed ou reverse proxy; porta configurável (ex.: 8443).

### 8.2 TUI (SSH)
- Menu: Status | Relatórios | Ações manuais | Whitelist | Sair.
- Autenticação com o mesmo backend da GUI.

### 8.3 API (interna)
- Não há requisito explícito de API pública; recomendar API REST interna para GUI/TUI e futuras integrações (a validar).

---

## 9. Segurança

- **Token Proxmox dedicado**: `otimizador@pve` com `VM.Audit`, `VM.PowerMgmt`, `Sys.Audit` (mínimo privilégio).
- **Certificado Proxmox**: instalar CA ou ignorar validação (configurável).
- **LXC unprivileged**; isolamento de rede.
- **Senhas locais**: ≥12 caracteres alfanuméricos + especiais; hash forte (ex.: Argon2/bcrypt).
- **Sessões**: timeout 10 min; “lembrar-me”; proteção contra força bruta.
- **MFA TOTP** opcional.
- **Auditoria** de todas as ações administrativas e do serviço.
- **Segredos** (SMTP, tokens, bind DN) armazenados fora do repositório (variáveis de ambiente/arquivo protegido).

---

## 10. Operação e Ciclo de Vida

| Item | Definição |
|---|---|
| Base do LXC | Debian 12 / Ubuntu 22.04–24.04 / Alpine (definir na implementação) |
| Recursos | 1 vCPU / 512 MB RAM / 8 GB disco |
| Tipo | Unprivileged |
| Deploy | Script baseado no padrão **Community Scripts** |
| Atualizações | `git pull` + restart do serviço |
| Métricas | `/metrics` (Prometheus) |
| Alertas | E-mail e/ou webhook |
| Backup | Periódico (SCP/SMTP), configurável |
| Janela de manutenção | Sem restrição |

---

## 11. Fases de Implementação (sugestão)

### Fase 0 — Descoberta técnica
- Confirmar comportamento de `cluster/audit` e `cluster/tasks` na v8/v9.
- Definir esquema de permissões do token Proxmox.

### Fase 1 — Núcleo de coleta
- Integração com API (resources, tasks, audit).
- Persistência (SQLite), snapshots e contadores.
- Correlação `UPID → user` (changed_by).

### Fase 2 — Motor de regras e executor
- Regras X/dia, Y dias, janela/horário, overrides, whitelist, holds.
- Execução shutdown → timeout → stop.
- Retry 5x/30min; dry-run; auditoria.

### Fase 3 — Autenticação e GUI
- Local + Proxmox + AD/LDAP opcional; MFA; roles; i18n.
- Dashboard, CRUD, ações manuais, auditoria.

### Fase 4 — Relatórios e notificações
- HTML/PDF/CSV; agendamento semanal/mensal; SMTP; webhooks; notificação prévia.

### Fase 5 — TUI, métricas e backup
- TUI via SSH; `/metrics`; backup SCP/SMTP.

### Fase 6 — Empacotamento e Community Scripts
- Script de instalação no padrão Community Scripts.
- Documentação, testes, publicação no catálogo.

---

## 12. Riscos e Mitigações

| Risco | Impacto | Mitigação |
|---|---|---|
| API Proxmox indisponível | Regras não executam | Retry 5x/30min + alerta |
| Correlação UPID→user incompleta | `changed_by` impreciso | Auditar limitações; fallback “desconhecido” |
| Contadores sem retroatividade | Histórico parcial no início | Comunicar; opção de importação futura (fora de escopo) |
| Desligamento acidental de recurso crítico | Perda de serviço | Whitelist + dry-run + notificação prévia + hold temporário |
| Whitelist esquecida expirada | Recurso elegível inesperado | Alertar antes da expiração |
| Ações do serviço inflando contadores | Métricas distorcidas | Ignorar token do próprio serviço |
| Crescimento do SQLite | Degradação | Agregação + retenção 90d/2a; opção Postgres/MariaDB |
| Vazamento de segredos | Comprometimento | Variáveis de ambiente; arquivo protegido; menor privilégio |

---

## 13. Critérios de Aceite (macro)

- [ ] Coleta funcionando em cluster 2+ nodes (VMs e LXCs).
- [ ] Contadores (`start`, `pause`, `shutdown`, `stop`) e `changed_by` populados corretamente, ignorando token do serviço.
- [ ] Regras X/dia, Y dias, janela, overrides, whitelist e holds aplicadas.
- [ ] Shutdown gracioso com fallback para stop após timeout.
- [ ] Dry-run funcional.
- [ ] Notificação prévia e alertas enviados.
- [ ] Relatórios HTML/PDF/CSV com todas as colunas obrigatórias e janelas configuráveis.
- [ ] GUI multilíngue com roles, MFA opcional, sessão 10 min e “lembrar-me”.
- [ ] TUI operacional via SSH.
- [ ] `/metrics` exposto.
- [ ] Backup do estado configurável.
- [ ] Script de instalação no padrão Community Scripts.

---

## 14. Pontos em Aberto (Resolvidos)

1. **Base do LXC**: Debian 12 (definido).
2. **Banco padrão**: SQLite com suporte opcional a Postgres/MariaDB.
3. **API pública**: Sim (REST via Django REST Framework).
4. **Granularidade exata de agregação**: Detalhado (minuto/hora) por 90 dias + agregado diário por 2 anos.
5. **Limite de tentativas/configuração de retry**: Padrão `5x / 30 min`, configurável.
6. **Formato do arquivo de whitelist**: YAML e JSON.
7. **Provedores de autenticação**: Local + Proxmox + AD/OpenLDAP; arquitetura plugável para FreeIPA/OIDC futuro.

### Decisões Técnicas Adicionais (Fase 0 — 2026-12-23)
- **Fonte de tasks/auditoria**: `/cluster/tasks` (e `/nodes/{node}/tasks` quando aplicável), pois o Proxmox VE 8.x/9.x não possui endpoint `/cluster/audit` nativo.
- **Campo `owner`**: derivado do primeiro usuário (`user`, ignorando o token do serviço) que criou ou interagiu com o recurso em tasks; editável manualmente pela GUI/API.
- **VM pausada**: utiliza o mesmo prazo `Y dias`, medido em `downtime`.
- **Agendamento**: dois modos mutuamente exclusivos — horário fixo (ex.: `23:00`) **ou** `X vezes/dia` dentro de uma janela.
- **TUI**: `Textual` (interativo).
- **Validação Fase 0 (Lab)**: Proxmox VE `9.1.2`, 4 nodes (`lab02`, `lab03`, `lab04`, `lab05`), 103 recursos (91 QEMU, 12 LXC; 30 running, 72 stopped, 1 paused), `/cluster/tasks` retorna `upid`, `user`, `tokenid`, `type`, `id`, `node`, `starttime`, `endtime`, `status`.

---

## 15. Glossário

| Termo | Definição |
|---|---|
| UPID | Identificador único de task no Proxmox |
| Owner | Usuário associado à VM/LXC (campo `owner`) |
| Whitelist | Recursos fixos que não devem ser desligados |
| Override | Exceção individual ao prazo Y dias |
| Hold | Proteção temporária concedida por operador |
| Dry-run | Execução simulada sem ações reais |
| Y dias | Tempo máximo ligado antes do desligamento |
| X vezes/dia | Frequência de verificação das regras |

---

**Fim do documento.**