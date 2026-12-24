# 04 — Reports & Notifications

[← Rules & Automation](03-regras-e-automacao.md) · [Manual Index](README.md) · [Next: Authentication & Security →](05-autenticacao-seguranca.md)

---

## 1. On-Demand Reports (No Disk Retention)

Navigate to **Reports** (`/reports/`), pick a time window (`1`, `7`, `15`, `30`, `60`, or `90` days) and format:
- **HTML:** opens in a new tab with the full report table.
- **PDF:** rendered in **A4 Landscape** via **WeasyPrint** using the exact HTML template (opens inline in a new tab, repeating headers across pages).
- **CSV:** downloads immediately for Excel/BI analysis.

Required columns included in every report: `vmid`, `name`, `status`, `owner`, `born`, `changed_by`, `uptime` (running only), `downtime` (stopped/paused only), `count_start`, `count_pause`, `count_shutdown`, `count_stop`.

![Reports Dark](images/reports-dark.png)

---

## 2. Scheduled Reports

Admins can configure **weekly** or **monthly** report schedules with custom weekdays, execution time, window, format, and comma-separated recipient list.

---

## 3. SMTP Email Configuration

In **Reports → Notification Settings**:
1. Check **SMTP enabled**.
2. Enter `SMTP Host`, `Port` (usually `587` with TLS), `User`, `Password` (blank keeps current saved value), `Sender`, and `Default recipients`.
3. Save and click **Test SMTP** — a test email is sent and the result is shown at the top of the page.

---

## 4. Microsoft Teams Webhook (Power Automate Workflows)

**pmx-resources-saver** natively supports the new **Microsoft Teams Power Automate Workflow** trigger URLs (`powerplatform.com`, `logic.azure.com`, `webhook.office.com`).

1. In Teams, open your channel → **Workflows** → **Post to a channel when a webhook request is received**.
2. Copy the generated HTTP POST URL.
3. Paste it into **Webhook URL** in **Reports → Notification Settings**, enable **Webhook enabled**, and click **Save notifications**.
4. Click **Test Webhook** — the app automatically detects the Microsoft URL and sends an **Adaptive Card v1.4** (`HTTP 202 Accepted`).

For non-Microsoft webhooks (Slack, n8n, custom APIs), a clean JSON payload `{ "event": "...", ... }` is sent instead.

> Long recipient URLs in **Recent notifications** are automatically truncated to 60 characters (hover to inspect the full URL).
