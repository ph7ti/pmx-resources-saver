from django.db import models
from django.utils import timezone


class Resource(models.Model):
    class ResourceType(models.TextChoices):
        QEMU = "qemu", "VM (QEMU)"
        LXC = "lxc", "Container (LXC)"

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        STOPPED = "stopped", "Stopped"
        PAUSED = "paused", "Paused"
        UNKNOWN = "unknown", "Unknown"

    vmid = models.PositiveIntegerField(unique=True, db_index=True)
    proxmox_id = models.CharField(max_length=64, unique=True)  # e.g. qemu/100
    resource_type = models.CharField(max_length=16, choices=ResourceType.choices)
    node = models.CharField(max_length=128, db_index=True)
    name = models.CharField(max_length=255, blank=True, default="")
    tags = models.CharField(max_length=512, blank=True, default="")
    is_template = models.BooleanField(default=False)

    # Owner: first non-service user interacting with the resource; editable manually
    owner = models.CharField(max_length=255, default="desconhecido", db_index=True)
    owner_manual = models.BooleanField(default=False)

    # Last user who performed start/stop/shutdown/pause/suspend
    changed_by = models.CharField(max_length=255, default="desconhecido")
    last_action = models.CharField(max_length=64, blank=True, default="")
    last_action_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=32, choices=Status.choices, default=Status.UNKNOWN, db_index=True)
    uptime_sec = models.BigIntegerField(default=0)
    downtime_sec = models.BigIntegerField(default=0)
    status_since = models.DateTimeField(default=timezone.now)

    maxcpu = models.PositiveIntegerField(default=0)
    maxmem = models.BigIntegerField(default=0)
    maxdisk = models.BigIntegerField(default=0)

    born_at = models.DateTimeField(null=True, blank=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    present_in_cluster = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["vmid"]
        verbose_name = "Resource"
        verbose_name_plural = "Resources"

    def __str__(self) -> str:
        label = self.name or self.proxmox_id
        return f"{self.vmid} ({label}) [{self.status}]"


class Counter(models.Model):
    """Action counters starting from installation time (excluding service token)."""

    resource = models.OneToOneField(
        Resource,
        on_delete=models.CASCADE,
        related_name="counter",
    )
    count_start = models.PositiveIntegerField(default=0)
    count_pause = models.PositiveIntegerField(default=0)
    count_shutdown = models.PositiveIntegerField(default=0)
    count_stop = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Counter"
        verbose_name_plural = "Counters"

    def __str__(self) -> str:
        return (
            f"Counters vmid={self.resource.vmid} "
            f"(start={self.count_start}, pause={self.count_pause}, "
            f"shutdown={self.count_shutdown}, stop={self.count_stop})"
        )


class StatusSnapshot(models.Model):
    class Granularity(models.TextChoices):
        RAW = "raw", "Raw (collection interval)"
        HOUR = "hour", "Hourly aggregate"
        DAY = "day", "Daily aggregate"

    resource = models.ForeignKey(
        Resource,
        on_delete=models.CASCADE,
        related_name="snapshots",
    )
    status = models.CharField(max_length=32, choices=Resource.Status.choices)
    uptime_sec = models.BigIntegerField(default=0)
    downtime_sec = models.BigIntegerField(default=0)
    granularity = models.CharField(
        max_length=16,
        choices=Granularity.choices,
        default=Granularity.RAW,
        db_index=True,
    )
    collected_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [
            models.Index(fields=["resource", "granularity", "-collected_at"]),
        ]
        verbose_name = "Status Snapshot"
        verbose_name_plural = "Status Snapshots"


class ActionLog(models.Model):
    class Source(models.TextChoices):
        PROXMOX_TASK = "proxmox_task", "Proxmox Task"
        MANUAL = "manual", "Manual (GUI/TUI)"
        AUTO = "auto", "Automated Rule"

    resource = models.ForeignKey(
        Resource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="action_logs",
    )
    vmid = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    action = models.CharField(max_length=64, db_index=True)
    actor = models.CharField(max_length=255, default="desconhecido")
    tokenid = models.CharField(max_length=128, blank=True, default="")
    is_service_token = models.BooleanField(default=False)
    source = models.CharField(max_length=32, choices=Source.choices, default=Source.PROXMOX_TASK)
    reason = models.TextField(blank=True, default="")
    status = models.CharField(max_length=255, blank=True, default="")
    upid = models.CharField(max_length=255, unique=True, null=True, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-timestamp"]
        verbose_name = "Action Log"
        verbose_name_plural = "Action Logs"

    def __str__(self) -> str:
        return f"{self.action} vmid={self.vmid} by {self.actor} @ {self.timestamp:%Y-%m-%d %H:%M}"


class GlobalRule(models.Model):
    class ScheduleMode(models.TextChoices):
        FIXED_TIME = "fixed_time", "Horário fixo"
        TIMES_PER_DAY = "times_per_day", "X vezes ao dia"

    default_max_days = models.PositiveIntegerField(default=3)
    schedule_mode = models.CharField(
        max_length=32,
        choices=ScheduleMode.choices,
        default=ScheduleMode.FIXED_TIME,
    )
    schedule_time = models.TimeField(default="23:00:00")
    checks_per_day = models.PositiveIntegerField(default=4)
    window_start = models.TimeField(default="00:00:00")
    window_end = models.TimeField(default="23:59:00")
    collector_interval_min = models.PositiveIntegerField(default=5)
    shutdown_timeout_sec = models.PositiveIntegerField(default=120)
    notify_before_hours = models.PositiveIntegerField(default=12)
    retry_max_attempts = models.PositiveIntegerField(default=5)
    retry_interval_min = models.PositiveIntegerField(default=30)
    dry_run = models.BooleanField(default=True)

    # Standby auto-shutdown (Delivery 2)
    standby_enabled = models.BooleanField(default=False)
    standby_cpu_threshold_pct = models.FloatField(default=5.0)
    standby_min_hours = models.PositiveIntegerField(default=24)

    # Scheduled & automatic deletion (Delivery 3)
    auto_delete_enabled = models.BooleanField(default=False)
    auto_delete_after_stopped_days = models.PositiveIntegerField(default=30)
    auto_delete_notice_days = models.PositiveIntegerField(default=7)
    auto_delete_purge = models.BooleanField(default=True)
    auto_delete_destroy_unreferenced = models.BooleanField(default=False)
    public_base_url = models.CharField(max_length=255, blank=True, default="")

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Global Rule"
        verbose_name_plural = "Global Rules"


class ResourceRuleOverride(models.Model):
    resource = models.OneToOneField(
        Resource,
        on_delete=models.CASCADE,
        related_name="rule_override",
    )
    max_days_override = models.PositiveIntegerField()
    note = models.TextField(blank=True, default="")
    updated_by = models.CharField(max_length=255, default="")
    updated_at = models.DateTimeField(auto_now=True)


class WhitelistEntry(models.Model):
    class Scope(models.TextChoices):
        SINGLE = "id", "ID específico"
        RANGE = "range", "Faixa de IDs"
        FILE = "file", "Importado de arquivo"

    scope = models.CharField(max_length=16, choices=Scope.choices, default=Scope.SINGLE)
    vmid_start = models.PositiveIntegerField(db_index=True)
    vmid_end = models.PositiveIntegerField(null=True, blank=True)
    justification = models.TextField()
    expires_at = models.DateTimeField(db_index=True)
    created_by = models.CharField(max_length=255, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def matches(self, vmid: int) -> bool:
        end = self.vmid_end if self.vmid_end is not None else self.vmid_start
        return self.vmid_start <= vmid <= end

    def is_active(self, now=None) -> bool:
        now = now or timezone.now()
        return self.expires_at > now


class TemporaryHold(models.Model):
    resource = models.ForeignKey(
        Resource,
        on_delete=models.CASCADE,
        related_name="holds",
    )
    until = models.DateTimeField(db_index=True)
    reason = models.TextField()
    created_by = models.CharField(max_length=255, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def is_active(self, now=None) -> bool:
        now = now or timezone.now()
        return self.until > now


class AuditLog(models.Model):
    actor = models.CharField(max_length=255)
    action = models.CharField(max_length=128, db_index=True)
    entity = models.CharField(max_length=128, blank=True, default="")
    before_state = models.JSONField(null=True, blank=True)
    after_state = models.JSONField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-timestamp"]


class CollectorState(models.Model):
    """Stores service metadata like installation cutoff timestamp."""

    key = models.CharField(max_length=64, unique=True)
    value = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.key}={self.value}"


class ReportSchedule(models.Model):
    class Periodicity(models.TextChoices):
        WEEKLY = "weekly", "Semanal"
        MONTHLY = "monthly", "Mensal"

    class Format(models.TextChoices):
        HTML = "html", "HTML"
        PDF = "pdf", "PDF"
        CSV = "csv", "CSV"

    name = models.CharField(max_length=128)
    periodicity = models.CharField(max_length=16, choices=Periodicity.choices, default=Periodicity.WEEKLY)
    weekdays = models.CharField(max_length=32, default="0")  # 0=Mon .. 6=Sun
    nth_week = models.IntegerField(default=1)  # 1..4 or -1 (last)
    run_time = models.TimeField(default="08:00:00")
    window_days = models.PositiveIntegerField(default=7)  # 1, 7, 15, 30, 60, 90
    format = models.CharField(max_length=8, choices=Format.choices, default=Format.HTML)
    recipients = models.TextField(blank=True, default="")  # comma-separated emails
    enabled = models.BooleanField(default=True)
    created_by = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.name} ({self.periodicity}, {self.window_days}d, {self.format})"


class NotificationConfig(models.Model):
    smtp_enabled = models.BooleanField(default=False)
    smtp_host = models.CharField(max_length=255, blank=True, default="")
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_use_tls = models.BooleanField(default=True)
    smtp_user = models.CharField(max_length=255, blank=True, default="")
    smtp_password = models.CharField(max_length=255, blank=True, default="")
    smtp_from = models.EmailField(blank=True, default="")
    default_recipients = models.TextField(blank=True, default="")
    webhook_enabled = models.BooleanField(default=False)
    webhook_url = models.URLField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)


class NotificationLog(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "E-mail"
        WEBHOOK = "webhook", "Webhook"

    resource = models.ForeignKey(
        Resource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    notification_type = models.CharField(max_length=64, db_index=True)
    channel = models.CharField(max_length=16, choices=Channel.choices)
    recipient = models.CharField(max_length=255, blank=True, default="")
    subject = models.CharField(max_length=255, blank=True, default="")
    payload = models.TextField(blank=True, default="")
    status = models.CharField(max_length=32, default="sent")
    error = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-sent_at"]


class ProxmoxConfig(models.Model):
    """Runtime Proxmox VE API connection settings (overrides .env when configured)."""

    host = models.CharField(max_length=255, blank=True, default="")
    port = models.PositiveIntegerField(default=8006)
    token_id = models.CharField(max_length=255, blank=True, default="")
    token_secret = models.CharField(max_length=255, blank=True, default="")
    verify_ssl = models.BooleanField(default=False)
    timeout_sec = models.FloatField(default=15.0)
    last_test_ok = models.BooleanField(null=True, blank=True)
    last_test_at = models.DateTimeField(null=True, blank=True)
    last_test_message = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"ProxmoxConfig({self.host}:{self.port})"


class AuthProviderConfig(models.Model):
    """Configuration for optional Proxmox VE and AD/LDAP authentication backends."""

    proxmox_auth_enabled = models.BooleanField(default=False)
    proxmox_default_realm = models.CharField(max_length=64, default="pve")
    proxmox_default_role = models.CharField(max_length=16, default="viewer")

    ldap_enabled = models.BooleanField(default=False)
    ldap_host = models.CharField(max_length=255, blank=True, default="")
    ldap_port = models.PositiveIntegerField(default=389)
    ldap_use_ssl = models.BooleanField(default=False)
    ldap_bind_dn = models.CharField(max_length=255, blank=True, default="")
    ldap_bind_password = models.CharField(max_length=255, blank=True, default="")
    ldap_base_dn = models.CharField(max_length=255, blank=True, default="")
    ldap_user_filter = models.CharField(max_length=255, default="(sAMAccountName={username})")
    ldap_default_role = models.CharField(max_length=16, default="viewer")

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"AuthProviderConfig(proxmox={self.proxmox_auth_enabled}, ldap={self.ldap_enabled})"


class UserMFA(models.Model):
    """Optional TOTP MFA configuration per user."""

    user = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name="mfa")
    secret = models.CharField(max_length=64)
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"UserMFA({self.user.username}, enabled={self.enabled})"


class NodeSnapshot(models.Model):
    node = models.CharField(max_length=128, db_index=True)
    status = models.CharField(max_length=32, default="online")
    maxcpu = models.PositiveIntegerField(default=0)
    maxmem = models.BigIntegerField(default=0)
    used_cpu_pct = models.FloatField(default=0.0)
    used_mem = models.BigIntegerField(default=0)
    collected_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [models.Index(fields=["node", "-collected_at"])]


class StorageSnapshot(models.Model):
    node = models.CharField(max_length=128, db_index=True)
    storage = models.CharField(max_length=128, db_index=True)
    plugintype = models.CharField(max_length=64, blank=True, default="")
    shared = models.BooleanField(default=False)
    maxdisk = models.BigIntegerField(default=0)
    used_disk = models.BigIntegerField(default=0)
    collected_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [models.Index(fields=["storage", "-collected_at"])]


class ResourceMetricSnapshot(models.Model):
    resource = models.ForeignKey(
        Resource,
        on_delete=models.CASCADE,
        related_name="metric_snapshots",
    )
    status = models.CharField(max_length=32, default="running")
    cpu_pct = models.FloatField(default=0.0)  # 0..100
    mem_used = models.BigIntegerField(default=0)
    maxmem = models.BigIntegerField(default=0)
    disk_used = models.BigIntegerField(default=0)
    maxdisk = models.BigIntegerField(default=0)
    netin = models.BigIntegerField(default=0)
    netout = models.BigIntegerField(default=0)
    diskread = models.BigIntegerField(default=0)
    diskwrite = models.BigIntegerField(default=0)
    collected_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-collected_at"]
        indexes = [models.Index(fields=["resource", "-collected_at"])]


class ResourceSpecChange(models.Model):
    class ChangeType(models.TextChoices):
        CREATED = "created", "Criado"
        UPDATED = "updated", "Editado"

    resource = models.ForeignKey(
        Resource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="spec_changes",
    )
    vmid = models.PositiveIntegerField(db_index=True)
    resource_name = models.CharField(max_length=255, blank=True, default="")
    node = models.CharField(max_length=128, blank=True, default="")
    storage_name = models.CharField(max_length=128, blank=True, default="")
    change_type = models.CharField(max_length=16, choices=ChangeType.choices, default=ChangeType.UPDATED)
    actor = models.CharField(max_length=255, default="desconhecido")

    old_maxcpu = models.PositiveIntegerField(default=0)
    new_maxcpu = models.PositiveIntegerField(default=0)
    old_maxmem = models.BigIntegerField(default=0)
    new_maxmem = models.BigIntegerField(default=0)
    old_maxdisk = models.BigIntegerField(default=0)
    new_maxdisk = models.BigIntegerField(default=0)

    alert_triggered = models.BooleanField(default=False)
    alert_details = models.TextField(blank=True, default="")
    collected_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-collected_at"]


class ClusterDailyCapacity(models.Model):
    date = models.DateField(db_index=True)
    node = models.CharField(max_length=128, db_index=True)  # node name or "__cluster__"
    total_vcpu = models.PositiveIntegerField(default=0)
    total_ram_bytes = models.BigIntegerField(default=0)
    total_disk_bytes = models.BigIntegerField(default=0)
    resource_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("date", "node")]
        ordering = ["date", "node"]


class CapacityAlertConfig(models.Model):
    """Separate thresholds for node CPU%, node RAM%, and storage% over-allocation alerts."""

    enabled = models.BooleanField(default=True)
    max_node_cpu_pct = models.FloatField(default=50.0)
    max_node_ram_pct = models.FloatField(default=50.0)
    max_storage_pct = models.FloatField(default=40.0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return (
            f"CapacityAlertConfig(enabled={self.enabled}, "
            f"cpu={self.max_node_cpu_pct}%, ram={self.max_node_ram_pct}%, storage={self.max_storage_pct}%)"
        )


class ScheduledDeletion(models.Model):
    class Source(models.TextChoices):
        MANUAL = "manual", "Manual"
        AUTO = "auto", "Regra automática"

    class Status(models.TextChoices):
        PENDING = "pending", "Agendada"
        EXTENDED = "extended", "Prorrogada"
        CANCELLED = "cancelled", "Cancelada"
        EXECUTED = "executed", "Executada"
        FAILED = "failed", "Falhou"

    resource = models.ForeignKey(
        Resource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scheduled_deletions",
    )
    vmid = models.PositiveIntegerField(db_index=True)
    resource_name = models.CharField(max_length=255, blank=True, default="")
    node = models.CharField(max_length=128, blank=True, default="")
    resource_type = models.CharField(max_length=16, default="qemu")
    owner = models.CharField(max_length=255, default="desconhecido")

    source = models.CharField(max_length=16, choices=Source.choices, default=Source.MANUAL)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    scheduled_for = models.DateTimeField(db_index=True)
    reason = models.TextField(blank=True, default="")
    purge = models.BooleanField(default=True)
    destroy_unreferenced = models.BooleanField(default=False)

    notified_7d = models.BooleanField(default=False)
    notified_3d = models.BooleanField(default=False)
    notified_24h = models.BooleanField(default=False)

    created_by = models.CharField(max_length=255, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["scheduled_for"]

    def __str__(self) -> str:
        return f"ScheduledDeletion(vmid={self.vmid}, status={self.status}, for={self.scheduled_for:%Y-%m-%d})"


class ExtensionToken(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Aberto (aguardando usuário)"
        SUBMITTED = "submitted", "Solicitação enviada"
        APPROVED = "approved", "Aprovada"
        REJECTED = "rejected", "Rejeitada"

    deletion = models.ForeignKey(
        ScheduledDeletion,
        on_delete=models.CASCADE,
        related_name="extension_tokens",
    )
    token = models.CharField(max_length=128, unique=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    requester_name = models.CharField(max_length=255, blank=True, default="")
    requested_days = models.PositiveIntegerField(default=7)
    justification = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    reviewed_by = models.CharField(max_length=255, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_valid_for_submission(self, now=None) -> bool:
        now = now or timezone.now()
        return self.status == self.Status.OPEN and self.used_at is None and self.expires_at > now

    def __str__(self) -> str:
        return f"ExtensionToken(vmid={self.deletion.vmid}, status={self.status})"
