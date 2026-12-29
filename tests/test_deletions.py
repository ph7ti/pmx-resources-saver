from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.utils import timezone

from core.models import ExtensionToken, Resource, ScheduledDeletion, TemporaryHold
from core.roles import ROLE_ADMIN, ensure_roles
from rules.deletion import (
    evaluate_auto_deletions,
    execute_due_deletions,
    review_extension_request,
    schedule_manual_deletion,
)
from rules.engine import SECONDS_PER_DAY, get_or_create_global_rule


class ScheduledDeletionTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_user(username="del_admin", password="secret")
        self.admin.groups.add(Group.objects.get(name=ROLE_ADMIN))
        self.client = Client()
        self.client.force_login(self.admin)

        self.res_stopped = Resource.objects.create(
            proxmox_id="qemu/701",
            vmid=701,
            name="old-lab-vm",
            resource_type=Resource.ResourceType.QEMU,
            node="pve01",
            owner="user@lab.local",
            status=Resource.Status.STOPPED,
            downtime_sec=40 * SECONDS_PER_DAY,
        )

    def test_auto_delete_scheduling_and_ephemeral_extension_without_login(self):
        rule = get_or_create_global_rule()
        rule.auto_delete_enabled = True
        rule.auto_delete_after_stopped_days = 30
        rule.auto_delete_notice_days = 7
        rule.dry_run = False
        rule.save()

        created = evaluate_auto_deletions(rule=rule)
        self.assertEqual(created, 1)

        deletion = ScheduledDeletion.objects.get(vmid=701)
        tok = deletion.extension_tokens.first()
        self.assertIsNotNone(tok)

        # Anonymous user accesses ephemeral link without login
        anon = Client()
        resp_get = anon.get(f"/extend/{tok.token}/")
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, "old-lab-vm")

        resp_post = anon.post(
            f"/extend/{tok.token}/",
            {
                "requester_name": "user@lab.local",
                "requested_days": "15",
                "justification": "Preciso coletar logs antes de remover",
            },
        )
        self.assertEqual(resp_post.status_code, 200)
        self.assertContains(resp_post, "Solicitação registrada com sucesso")

        tok.refresh_from_db()
        self.assertEqual(tok.status, ExtensionToken.Status.SUBMITTED)

        # Even if scheduled_for is now in the past, pending extension blocks execution
        deletion.scheduled_for = timezone.now() - timedelta(hours=1)
        deletion.save()
        mock_client = MagicMock()
        summary = execute_due_deletions(client=mock_client, rule=rule, dry_run=False)
        self.assertEqual(summary.skipped_protected, 1)
        self.assertEqual(summary.executed, 0)
        mock_client.delete_resource.assert_not_called()

        # Admin approves extension -> extends scheduled_for and creates TemporaryHold
        review_extension_request(tok, approve=True, admin_username="del_admin")
        deletion.refresh_from_db()
        self.assertEqual(deletion.status, ScheduledDeletion.Status.EXTENDED)
        self.assertTrue(TemporaryHold.objects.filter(resource=self.res_stopped).exists())

    def test_manual_deletion_dry_run_and_real_execution(self):
        past = timezone.now() - timedelta(minutes=10)
        deletion = schedule_manual_deletion(
            resource=self.res_stopped,
            scheduled_for=past,
            reason="Limpeza manual",
            created_by="del_admin",
            send_initial_notice=False,
        )

        # Dry-run does not call Proxmox delete
        mock_client = MagicMock()
        mock_client.delete_resource.return_value = "UPID:pve01:delete:701"
        s_dry = execute_due_deletions(client=mock_client, dry_run=True)
        self.assertEqual(s_dry.dry_run_logged, 1)
        mock_client.delete_resource.assert_not_called()

        # Real execution calls Proxmox delete and marks executed
        s_real = execute_due_deletions(client=mock_client, dry_run=False)
        self.assertEqual(s_real.executed, 1)
        mock_client.delete_resource.assert_called_once()
        deletion.refresh_from_db()
        self.assertEqual(deletion.status, ScheduledDeletion.Status.EXECUTED)

    def test_deletions_view_and_api(self):
        resp = self.client.get("/deletions/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Programar Exclusão")

        resp_api = self.client.get("/api/deletions/")
        self.assertEqual(resp_api.status_code, 200)
