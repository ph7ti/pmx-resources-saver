from datetime import datetime, time as dt_time, timedelta, timezone as dt_timezone

from django.test import TestCase

from core.models import (
    ActionLog,
    AuditLog,
    GlobalRule,
    Resource,
    ResourceRuleOverride,
    TemporaryHold,
    WhitelistEntry,
)
from rules.engine import SECONDS_PER_DAY, evaluate_all_resources, is_schedule_due
from rules.executor import execute_rule_cycle
from rules.whitelist_io import export_whitelist_data, import_whitelist_data


class FakePowerClient:
    def __init__(self, stop_after_polls: int | None = 1):
        """If stop_after_polls is None, resource never stops gracefully."""
        self.stop_after_polls = stop_after_polls
        self.calls: list[tuple[str, int]] = []
        self._polls = 0

    def shutdown_resource(self, node: str, resource_type: str, vmid: int, timeout: int = 120):
        self.calls.append(("shutdown", vmid))
        return f"UPID:{node}:qmshutdown:{vmid}"

    def get_resource_status(self, node: str, resource_type: str, vmid: int):
        self._polls += 1
        if self.stop_after_polls is not None and self._polls >= self.stop_after_polls:
            return {"status": "stopped"}
        return {"status": "running"}

    def stop_resource(self, node: str, resource_type: str, vmid: int):
        self.calls.append(("stop", vmid))
        return f"UPID:{node}:qmstop:{vmid}"


class RulesEngineTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 24, 2, 0, 0, tzinfo=dt_timezone.utc)
        self.rule = GlobalRule.objects.create(
            default_max_days=3,
            schedule_mode=GlobalRule.ScheduleMode.FIXED_TIME,
            schedule_time=dt_time(23, 0),
            checks_per_day=4,
            window_start=dt_time(0, 0),
            window_end=dt_time(23, 59),
            shutdown_timeout_sec=0,
            notify_before_hours=12,
            dry_run=True,
        )

    def _make_resource(self, vmid: int, status="running", uptime_sec=0, downtime_sec=0, is_template=False):
        return Resource.objects.create(
            vmid=vmid,
            proxmox_id=f"qemu/{vmid}",
            resource_type="qemu",
            node="lab02",
            name=f"vm-{vmid}",
            status=status,
            uptime_sec=uptime_sec,
            downtime_sec=downtime_sec,
            is_template=is_template,
            present_in_cluster=True,
        )

    def test_precedence_whitelist_hold_override_global(self):
        # 4 days running -> exceeds global 3d
        r_global = self._make_resource(100, uptime_sec=4 * SECONDS_PER_DAY)
        # 4 days running, override 7d -> NOT eligible
        r_override = self._make_resource(101, uptime_sec=4 * SECONDS_PER_DAY)
        ResourceRuleOverride.objects.create(resource=r_override, max_days_override=7)
        # 10 days running, override 7d, BUT active whitelist -> NOT eligible
        r_wl = self._make_resource(102, uptime_sec=10 * SECONDS_PER_DAY)
        ResourceRuleOverride.objects.create(resource=r_wl, max_days_override=7)
        WhitelistEntry.objects.create(
            scope=WhitelistEntry.Scope.RANGE,
            vmid_start=102,
            vmid_end=105,
            justification="Lab fixo",
            expires_at=self.now + timedelta(days=5),
        )
        # 5 days running, active hold -> NOT eligible
        r_hold = self._make_resource(106, uptime_sec=5 * SECONDS_PER_DAY)
        TemporaryHold.objects.create(
            resource=r_hold,
            until=self.now + timedelta(hours=6),
            reason="Teste cliente",
        )
        # 4 days PAUSED (measured by downtime_sec) -> ELIGIBLE
        r_paused = self._make_resource(107, status="paused", uptime_sec=0, downtime_sec=4 * SECONDS_PER_DAY)
        # Template -> NEVER eligible
        r_tpl = self._make_resource(108, uptime_sec=10 * SECONDS_PER_DAY, is_template=True)
        # Stopped -> NEVER eligible
        r_stopped = self._make_resource(109, status="stopped", downtime_sec=10 * SECONDS_PER_DAY)

        results = {ev.resource.vmid: ev for ev in evaluate_all_resources(rule=self.rule, now=self.now)}
        self.assertTrue(results[r_global.vmid].eligible)
        self.assertFalse(results[r_override.vmid].eligible)
        self.assertEqual(results[r_override.vmid].source, "override")
        self.assertFalse(results[r_wl.vmid].eligible)
        self.assertEqual(results[r_wl.vmid].source, "whitelist")
        self.assertFalse(results[r_hold.vmid].eligible)
        self.assertEqual(results[r_hold.vmid].source, "hold")
        self.assertTrue(results[r_paused.vmid].eligible)
        self.assertFalse(results[r_tpl.vmid].eligible)
        self.assertEqual(results[r_tpl.vmid].source, "template")
        self.assertFalse(results[r_stopped.vmid].eligible)

    def test_schedule_modes(self):
        # 2026-12-24 02:00 UTC == 2026-12-23 23:00 America/Sao_Paulo
        self.assertTrue(is_schedule_due(self.rule, now=self.now))
        self.assertFalse(is_schedule_due(self.rule, now=self.now + timedelta(hours=2)))

        self.rule.schedule_mode = GlobalRule.ScheduleMode.TIMES_PER_DAY
        self.rule.checks_per_day = 4
        self.rule.window_start = dt_time(0, 0)
        self.rule.window_end = dt_time(23, 59)
        self.assertTrue(is_schedule_due(self.rule, now=datetime(2026, 12, 23, 3, 0, tzinfo=dt_timezone.utc)))  # 00:00 BRT
        self.assertTrue(is_schedule_due(self.rule, now=datetime(2026, 12, 23, 9, 0, tzinfo=dt_timezone.utc)))  # 06:00 BRT
        self.assertFalse(is_schedule_due(self.rule, now=datetime(2026, 12, 23, 6, 0, tzinfo=dt_timezone.utc))) # 03:00 BRT

    def test_executor_dry_run_and_shutdown_fallback(self):
        self._make_resource(200, uptime_sec=4 * SECONDS_PER_DAY)

        # Dry-run logs without calling client
        client_dry = FakePowerClient()
        summary_dry = execute_rule_cycle(client=client_dry, rule=self.rule, now=self.now, dry_run=True, force=True)
        self.assertEqual(summary_dry.dry_run_logged, 1)
        self.assertEqual(client_dry.calls, [])
        self.assertTrue(ActionLog.objects.filter(action="dry_run_shutdown", vmid=200).exists())
        self.assertTrue(AuditLog.objects.filter(action="dry_run_shutdown").exists())

        # Graceful shutdown succeeds -> no forced stop
        client_grace = FakePowerClient(stop_after_polls=1)
        summary_grace = execute_rule_cycle(
            client=client_grace, rule=self.rule, now=self.now, dry_run=False, force=True, poll_interval_sec=0
        )
        self.assertEqual(summary_grace.shutdown_succeeded, 1)
        self.assertEqual(summary_grace.forced_stops, 0)
        self.assertEqual(client_grace.calls, [("shutdown", 200)])

        # Graceful shutdown times out -> forced stop
        client_force = FakePowerClient(stop_after_polls=None)
        summary_force = execute_rule_cycle(
            client=client_force, rule=self.rule, now=self.now, dry_run=False, force=True, poll_interval_sec=0
        )
        self.assertEqual(summary_force.shutdown_succeeded, 0)
        self.assertEqual(summary_force.forced_stops, 1)
        self.assertEqual(client_force.calls, [("shutdown", 200), ("stop", 200)])

    def test_whitelist_yaml_and_json_io(self):
        yaml_payload = """
whitelist:
  - vmid_start: 300
    vmid_end: 305
    justification: Infra fixa
    expires_at: "2027-01-31T23:59:59+00:00"
"""
        created = import_whitelist_data(yaml_payload, fmt="yaml", created_by="admin")
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].matches(303))

        exported_json = export_whitelist_data(fmt="json")
        self.assertIn('"vmid_start": 300', exported_json)
        exported_yaml = export_whitelist_data(fmt="yaml")
        self.assertIn("Infra fixa", exported_yaml)
