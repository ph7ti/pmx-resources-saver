# 02 — Basic Usage & Interface

[← Installation](01-instalacao.md) · [Manual Index](README.md) · [Next: Rules & Automation →](03-regras-e-automacao.md)

This chapter is for **all users** (`viewer`, `operator`, and `admin`).

---

## 1. Signing In (Light & Dark Themes)

- Default session timeout is **10 minutes**.
- Check **Remember me (14 days)** on trusted workstations.
- Use the **sun/moon icon** in the top-right corner at any time to switch between Light and Dark modes (saved per browser).

| Login (Light) | Login (Dark) |
|---|---|
| ![Login Light](images/login-light.png) | ![Login Dark](images/login-dark.png) |

---

## 2. Navigation (Collapsible Vertical Sidebar)

The sidebar organizes all features into three groups:

- **Monitoring:** *Dashboard*, *Resources*, *Reports*
- **Automation:** *Rules*, *Whitelist*, *Overrides*, *Holds*
- **Administration:** *Users*, *Settings*, *Audit*, *Help*

Click **Collapse menu** at the bottom to shrink the sidebar to **64px icons**. When collapsed on desktop, **hovering over the sidebar automatically expands it**. On mobile, tap the `≡` button in the top bar.

---

## 3. Dashboard

The Dashboard gives an instant overview of your cluster:
- **Dry-Run / Live Badge** in the top-right corner.
- **Clickable KPI cards** — click any card to jump straight to **Resources** with the matching filter applied:
  - *Total Resources* → all guests
  - *Running* → `?status=running`
  - *Stopped* → `?status=stopped`
  - *Paused* → `?status=paused`
  - *Eligible for shutdown* → `?rule=eligible`
  - *Pre-shutdown notice* → `?rule=notify_due`
- Durations ≥ 24 hours are automatically displayed in **days and hours** (e.g., `12d 0h`).

![Dashboard Dark](images/dashboard-dark.png)

---

## 4. Resources

The **Resources** page displays every VM (`VM`) and LXC container (`Container`) discovered in your cluster.

- **Filters:** free-text search (name or owner), **Status**, **Type** (`VM` / `Container`), and **Rule** (*Eligible*, *Not eligible*, *Pre-shutdown notice*, *Whitelist*, *Hold*, *Override*, *Template*, *Stopped*).
- **Column Picker (`Columns ▾`):** customize which columns are shown (saved automatically in your browser). Default view shows: **VMID, Name, Status, Owner, Rule, and Actions**. Optional columns include *Type/Node*, *Changed by*, *Created at*, *Last modified*, and *Counters (S/P/Sh/St)*.
- **Actions (operators & admins):**
  - Edit **Owner** inline (`OK` button) — marks it as manually assigned so the collector won't overwrite it.
  - **Hold 24h** — temporarily shields the guest from auto-shutdown.
  - **Start / Shutdown** — sends power commands directly to Proxmox (all logged in Audit).

![Resources Light](images/resources-light.png)
