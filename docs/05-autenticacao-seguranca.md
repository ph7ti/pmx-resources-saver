# 05 — Authentication & Security

[← Reports & Notifications](04-relatorios-e-notificacoes.md) · [Manual Index](README.md) · [Next: Advanced Operations →](06-operacao-avancada.md)

---

## 1. Role-Based Access Control (RBAC)

| Role | Capabilities |
|---|---|
| `admin` | Full access: Proxmox/Auth/SMTP/Webhook settings, global rules, whitelist, overrides, user management, dry-run/collect triggers, backups. |
| `operator` | View everything, apply **temporary holds**, edit resource **owner**, execute manual `start` / `shutdown` / `stop`. |
| `viewer` | Read-only access to Dashboard, Resources, Audit, and Reports. |

Manage users and assign roles in **Users** (`/users/`). Newly imported external users (from Proxmox or AD/LDAP) automatically appear here and can be promoted/demoted or deactivated by admins.

![Users Light](images/users-light.png)

---

## 2. Proxmox Cluster & Auth Providers (`/settings/`)

Configure and test both the API connection and external authentication directly in the GUI:
- **Save & Test Connection** verifies Proxmox VE version, online nodes, and VM/LXC count.
- **Test Proxmox Auth** checks `/access/domains` and confirms the configured default realm exists.
- **Test AD/LDAP** verifies TCP connectivity, bind DN/password, and Base DN search.
- Stored secrets (`token_secret`, `ldap_bind_password`) are never displayed back in the UI; leaving the input blank preserves the existing secret.

![Settings Dark](images/settings-dark.png)

---

## 3. Optional TOTP Multi-Factor Authentication (MFA)

Any user can enable RFC 6238 TOTP MFA (Google Authenticator, Authy, Bitwarden, FreeOTP):
1. Go to **Settings → Configure my MFA (TOTP)** (`/mfa/setup/`).
2. Add the Base32 key (or `otpauth://` URI) to your authenticator app.
3. Confirm with a valid 6-digit code.
4. On future logins, you will be prompted at `/login/mfa/` after entering your password.

---

## 4. Audit Logs (`/audit/`)

Every sensitive action — logins, rule changes, whitelist edits, manual power commands, owner updates, dry-run decisions, connection tests — is recorded with actor, action, entity, timestamp, and IP address.

- Page size selector: **20, 50, 100, 200, or 500** rows per page.
- Independent pagination for **Service Audit** and **Resource Action History**.
- One-click export in **CSV** or **JSON** (`/audit/export/`).

![Audit Light](images/audit-light.png)
