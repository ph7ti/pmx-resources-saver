from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.utils import timezone

from capacity.service import (
    evaluate_spec_change_and_alert,
    get_growth_series,
    get_or_create_capacity_alert_config,
    update_daily_capacity,
)
from core.models import (
    ClusterDailyCapacity,
    NodeSnapshot,
    NotificationLog,
    Resource,
    ResourceSpecChange,
    StorageSnapshot,
)
from core.roles import ROLE_ADMIN, ensure_roles


class CapacityTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="cap_admin", password="secret")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))
        self.client = Client()
        self.client.force_login(self.admin)

        now = timezone.now()
        NodeSnapshot.objects.create(
            node="pve01",
            status="online",
            maxcpu=16,
            used_cpu_pct=20.0,
            maxmem=64 * (1024 ** 3),
            used_mem=16 * (1024 ** 3),
            collected_at=now,
        )
        StorageSnapshot.objects.create(
            node="pve01",
            storage="local-lvm",
            plugintype="lvmthin",
            maxdisk=1000 * (1024 ** 3),
            used_disk=200 * (1024 ** 3),
            shared=False,
            collected_at=now,
        )

    def test_overallocation_separate_thresholds_created_and_updated(self):
        cfg = get_or_create_capacity_alert_config()
        cfg.enabled = True
        cfg.max_node_cpu_pct = 50.0   # > 8 vCPU of 16
        cfg.max_node_ram_pct = 25.0   # > 16 GB of 64 GB
        cfg.max_storage_pct = 30.0    # > 300 GB of 1000 GB
        cfg.save()

        res = Resource.objects.create(
            proxmox_id="qemu/501",
            vmid=501,
            name="vm-heavy",
            resource_type=Resource.ResourceType.QEMU,
            node="pve01",
            status=Resource.Status.RUNNING,
            maxcpu=4,
            maxmem=32 * (1024 ** 3),  # 50% RAM -> breaches 25%
            maxdisk=400 * (1024 ** 3),  # 40% storage -> breaches 30%
        )

        # Creation breach
        now = timezone.now()
        ch1 = evaluate_spec_change_and_alert(
            resource=res,
            change_type=ResourceSpecChange.ChangeType.CREATED,
            actor="alice@pve",
            old_specs=(0, 0, 0),
            new_specs=(4, 32 * (1024 ** 3), 400 * (1024 ** 3)),
            storage_name="local-lvm",
            node_map={},
            storage_map={},
            now=now,
        )
        self.assertTrue(ch1.alert_triggered)
        self.assertIn("RAM", ch1.alert_details)
        self.assertIn("Storage", ch1.alert_details)
        self.assertNotIn("CPU", ch1.alert_details)
        self.assertTrue(NotificationLog.objects.filter(notification_type="overallocation_alert").exists())

        # Edit breach on CPU as well
        res.maxcpu = 12  # 75% of 16 -> breaches 50%
        res.save()
        ch2 = evaluate_spec_change_and_alert(
            resource=res,
            change_type=ResourceSpecChange.ChangeType.UPDATED,
            actor="bob@pve",
            old_specs=(4, 32 * (1024 ** 3), 400 * (1024 ** 3)),
            new_specs=(12, 32 * (1024 ** 3), 400 * (1024 ** 3)),
            storage_name="local-lvm",
            node_map={},
            storage_map={},
            now=now,
        )
        self.assertTrue(ch2.alert_triggered)
        self.assertIn("CPU", ch2.alert_details)
        self.assertEqual(ch2.old_maxcpu, 4)
        self.assertEqual(ch2.new_maxcpu, 12)

    def test_growth_series_and_capacity_view(self):
        Resource.objects.create(
            proxmox_id="qemu/502",
            vmid=502,
            name="vm-growth",
            resource_type=Resource.ResourceType.QEMU,
            node="pve01",
            status=Resource.Status.RUNNING,
            maxcpu=4,
            maxmem=8 * (1024 ** 3),
            maxdisk=100 * (1024 ** 3),
        )
        update_daily_capacity()
        yesterday = timezone.localdate() - timedelta(days=1)
        ClusterDailyCapacity.objects.create(
            date=yesterday,
            node="__cluster__",
            total_vcpu=2,
            total_ram_bytes=4 * (1024 ** 3),
            total_disk_bytes=50 * (1024 ** 3),
            resource_count=1,
        )

        series = get_growth_series(days=30, node="__cluster__")
        self.assertEqual(len(series), 2)
        self.assertEqual(series[-1]["vcpu"], 4)

        resp = self.client.get("/capacity/?days=30&node=__cluster__")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Capacidade, Crescimento")

        resp_api = self.client.get("/api/capacity/growth/?days=30")
        self.assertEqual(resp_api.status_code, 200)
        self.assertEqual(len(resp_api.json()["series"]), 2)
