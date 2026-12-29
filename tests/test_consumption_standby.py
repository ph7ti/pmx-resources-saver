from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.utils import timezone

from capacity.analytics import evaluate_standby_resources, get_top_consumers
from core.models import Resource, ResourceMetricSnapshot, WhitelistEntry
from core.roles import ROLE_ADMIN, ensure_roles
from rules.engine import evaluate_all_resources, get_or_create_global_rule


class ConsumptionAndStandbyTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="cons_admin", password="secret")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))
        self.client = Client()
        self.client.force_login(self.admin)

        now = timezone.now()
        self.vm_idle = Resource.objects.create(
            proxmox_id="qemu/601",
            vmid=601,
            name="lab-idle",
            resource_type=Resource.ResourceType.QEMU,
            node="pve01",
            owner="alice@lab",
            tags="lab;homolog",
            status=Resource.Status.RUNNING,
            uptime_sec=30 * 3600,
            maxcpu=4,
            maxmem=8 * (1024 ** 3),
            maxdisk=80 * (1024 ** 3),
        )
        self.vm_busy = Resource.objects.create(
            proxmox_id="lxc/602",
            vmid=602,
            name="lab-busy",
            resource_type=Resource.ResourceType.LXC,
            node="pve02",
            owner="bob@lab",
            tags="prod",
            status=Resource.Status.RUNNING,
            uptime_sec=30 * 3600,
            maxcpu=8,
            maxmem=16 * (1024 ** 3),
            maxdisk=120 * (1024 ** 3),
        )

        # Create 24h+ span of metric samples
        for hours_ago in (24, 12, 1):
            ResourceMetricSnapshot.objects.create(
                resource=self.vm_idle,
                status=Resource.Status.RUNNING,
                cpu_pct=1.2,
                mem_used=2 * (1024 ** 3),
                collected_at=now - timedelta(hours=hours_ago),
            )
            ResourceMetricSnapshot.objects.create(
                resource=self.vm_busy,
                status=Resource.Status.RUNNING,
                cpu_pct=42.0,
                mem_used=10 * (1024 ** 3),
                collected_at=now - timedelta(hours=hours_ago),
            )

    def test_top_consumers_grouping_modes(self):
        by_node = get_top_consumers("node")
        self.assertEqual(len(by_node), 2)
        self.assertEqual(by_node[0]["group_key"], "pve02")  # higher RAM allocated

        by_owner = get_top_consumers("owner")
        self.assertEqual({g["group_key"] for g in by_owner}, {"alice@lab", "bob@lab"})

        by_tags = get_top_consumers("tags")
        self.assertEqual({g["group_key"] for g in by_tags}, {"lab", "homolog", "prod"})

    def test_standby_detection_and_rule_engine_integration(self):
        rule = get_or_create_global_rule()
        rule.default_max_days = 45
        rule.standby_enabled = True
        rule.standby_cpu_threshold_pct = 5.0
        rule.standby_min_hours = 24
        rule.save()

        st = evaluate_standby_resources(rule)
        self.assertTrue(st[self.vm_idle.id].in_standby)
        self.assertFalse(st[self.vm_busy.id].in_standby)

        evals = {ev.resource.id: ev for ev in evaluate_all_resources(rule=rule)}
        self.assertTrue(evals[self.vm_idle.id].eligible)
        self.assertEqual(evals[self.vm_idle.id].source, "standby")
        self.assertFalse(evals[self.vm_busy.id].eligible)

        # Whitelist must override standby auto-shutdown
        WhitelistEntry.objects.create(
            vmid_start=601,
            justification="Protegida",
            expires_at=timezone.now() + timedelta(days=5),
            created_by="admin",
        )
        evals_wl = {ev.resource.id: ev for ev in evaluate_all_resources(rule=rule)}
        self.assertFalse(evals_wl[self.vm_idle.id].eligible)
        self.assertEqual(evals_wl[self.vm_idle.id].source, "whitelist")

    def test_consumption_view_and_api(self):
        for mode in ("node", "owner", "tags"):
            resp = self.client.get(f"/consumption/?group_by={mode}")
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Top Consumidores")

        resp_api = self.client.get("/api/consumption/?group_by=owner")
        self.assertEqual(resp_api.status_code, 200)
        self.assertEqual(resp_api.json()["group_by"], "owner")

        resp_st = self.client.get("/api/standby/")
        self.assertEqual(resp_st.status_code, 200)
        self.assertEqual(resp_st.json()["count"], 2)
