from datetime import datetime, timedelta, timezone as dt_timezone

from django.test import TestCase

from core.models import ActionLog, CollectorState, Counter, Resource, StatusSnapshot
from proxmox.collector import CUTOFF_STATE_KEY, run_collection


class FakeProxmoxClient:
    def __init__(self, resources, tasks):
        self._resources = resources
        self._tasks = tasks

    def get_cluster_resources(self, resource_type: str = "vm"):
        return self._resources

    def get_cluster_tasks(self):
        return self._tasks


class CollectorTests(TestCase):
    def setUp(self):
        self.t0 = datetime(2026, 12, 23, 20, 0, 0, tzinfo=dt_timezone.utc)
        CollectorState.objects.create(
            key=CUTOFF_STATE_KEY,
            value=str(int(self.t0.timestamp())),
        )

    def test_collects_resources_owner_changed_by_and_ignores_service_token(self):
        resources = [
            {
                "id": "qemu/101",
                "vmid": 101,
                "type": "qemu",
                "node": "lab02",
                "name": "vm-teste",
                "status": "running",
                "uptime": 3600,
                "template": 0,
                "maxcpu": 2,
                "maxmem": 2147483648,
                "maxdisk": 34359738368,
            },
            {
                "id": "lxc/202",
                "vmid": 202,
                "type": "lxc",
                "node": "lab03",
                "name": "ct-pausado",
                "status": "paused",
                "uptime": 0,
                "template": 0,
            },
        ]
        tasks = [
            # Before cutoff: should set owner and changed_by, NOT increment counter
            {
                "upid": "UPID:lab02:1:qmcreate:101",
                "id": "101",
                "type": "qmcreate",
                "user": "joao@pve",
                "tokenid": "",
                "starttime": int((self.t0 - timedelta(hours=2)).timestamp()),
                "status": "OK",
            },
            # After cutoff by human user: MUST increment count_start
            {
                "upid": "UPID:lab02:2:qmstart:101",
                "id": "101",
                "type": "qmstart",
                "user": "maria@pve",
                "tokenid": "",
                "starttime": int((self.t0 + timedelta(minutes=5)).timestamp()),
                "status": "OK",
            },
            # After cutoff by service token: MUST NOT increment count_stop
            {
                "upid": "UPID:lab02:3:qmstop:101",
                "id": "101",
                "type": "qmstop",
                "user": "otimizador@pve",
                "tokenid": "pmx-saver",
                "starttime": int((self.t0 + timedelta(minutes=10)).timestamp()),
                "status": "OK",
            },
        ]

        client = FakeProxmoxClient(resources, tasks)
        result = run_collection(
            client=client,
            now=self.t0 + timedelta(minutes=15),
            service_user="otimizador@pve",
            service_token_name="pmx-saver",
        )

        self.assertEqual(result.resources_seen, 2)
        self.assertEqual(result.resources_created, 2)
        self.assertEqual(result.snapshots_created, 2)
        self.assertEqual(result.tasks_processed, 3)
        self.assertEqual(result.counters_incremented, 1)

        vm = Resource.objects.get(vmid=101)
        self.assertEqual(vm.owner, "joao@pve")
        self.assertEqual(vm.changed_by, "otimizador@pve")
        self.assertIsNotNone(vm.born_at)
        self.assertEqual(vm.counter.count_start, 1)
        self.assertEqual(vm.counter.count_stop, 0)

        ct = Resource.objects.get(vmid=202)
        self.assertEqual(ct.owner, "desconhecido")
        self.assertEqual(StatusSnapshot.objects.count(), 2)
        self.assertEqual(ActionLog.objects.count(), 3)

    def test_removes_counter_when_resource_disappears(self):
        client_initial = FakeProxmoxClient(
            [{"id": "qemu/105", "vmid": 105, "type": "qemu", "node": "lab02", "status": "stopped"}],
            [],
        )
        run_collection(client=client_initial, now=self.t0, service_user="", service_token_name="")
        self.assertTrue(Counter.objects.filter(resource__vmid=105).exists())

        client_empty = FakeProxmoxClient([], [])
        result = run_collection(
            client=client_empty,
            now=self.t0 + timedelta(minutes=5),
            service_user="",
            service_token_name="",
        )
        self.assertEqual(result.resources_removed, 1)
        self.assertFalse(Counter.objects.filter(resource__vmid=105).exists())
        self.assertFalse(Resource.objects.get(vmid=105).present_in_cluster)
