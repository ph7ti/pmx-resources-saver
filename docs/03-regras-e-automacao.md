# 03 — Rules & Automation

[← Basic Usage](02-guia-basico.md) · [Manual Index](README.md) · [Next: Reports & Notifications →](04-relatorios-e-notificacoes.md)

This chapter explains how **pmx-resources-saver** decides which guests to shut down and how to protect critical workloads.

---

## 1. Rule Precedence (Highest → Lowest)

1. **Active Whitelist** — ignores overrides and global rules until expiration.
2. **Temporary Hold** — shields a guest for `N` hours without touching the whitelist.
3. **Per-ID Override** — applies a custom `Y days` limit to a specific VM/Container.
4. **Global Rule** — default `Y days` limit for all remaining guests.

> **Always ignored:** templates (`template=1`), missing/deleted guests, and guests already `stopped`.
> **Paused guests:** evaluated by **downtime** using the same `Y days` limit.

---

## 2. Global Rules (`/rules/`)

Key parameters:
- **Max days (`Y days`):** runtime limit for running (uptime) and paused (downtime) guests.
- **Schedule mode** (mutually exclusive):
  - **Fixed time:** runs once per day at the configured time (e.g., `23:00`).
  - **Times per day:** runs `X` times evenly spaced within `[window_start, window_end]`.
- **Collector interval (min):** how often inventory and tasks are polled (1, 5, or 15 min).
- **Shutdown timeout (sec):** graceful ACPI/LXC shutdown wait before forced `stop` (default `120s`).
- **Pre-shutdown notice (hours before):** triggers owner/operator alert before the limit is reached.
- **Retry policy:** default `5` attempts, `30` minutes apart if the Proxmox API fails.
- **Dry-Run mode:** simulates decisions and logs them in Audit without calling any power API endpoints.

![Rules Dark (collapsed sidebar)](images/rules-dark.png)

### Recommended Rollout Workflow
1. Keep **Dry-Run** enabled.
2. Click **Run Dry-Run** and inspect the results in **Dashboard** and **Audit**.
3. Add critical lab machines to **Whitelist** or **Overrides**.
4. Only disable **Dry-Run** once the eligible list matches your expectations.

---

## 3. Whitelist (`/whitelist/`)

Every whitelist entry requires a **justification** and an **expiration date** (once expired, the guest automatically becomes eligible again).

- Add a single guest by picking it from the **Select VM / Container** dropdown (auto-fills `VMID start`).
- Add a range by filling both `VMID start` and `VMID end` (e.g., `9000`–`9010` for golden templates).
- **Bulk Import/Export (YAML & JSON):** click **Generate YAML template** or **Generate JSON template** to pre-fill the editor with a ready-to-edit example.

![Whitelist Light](images/whitelist-light.png)

Example YAML:
```yaml
whitelist:
  - vmid_start: 103
    vmid_end: null
    justification: "Fixed lab database"
    expires_at: "2027-06-30T23:59:59Z"
  - vmid_start: 9000
    vmid_end: 9010
    justification: "Golden templates range"
    expires_at: "2027-12-31T23:59:59Z"
```

---

## 4. Overrides & Temporary Holds

- **Overrides (`/overrides/`):** ideal for long-running benchmarks (e.g., allow VM `109` up to `30 days`).
- **Holds (`/holds/`):** ideal for short-term protection (e.g., customer demo for `48h`). Operators can apply holds without admin privileges.
