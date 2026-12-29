from __future__ import annotations

import logging
import time
from datetime import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from notifications.service import send_pre_shutdown_notifications
from proxmox.client import ProxmoxAPIError
from proxmox.collector import run_collection
from rules.deletion import execute_due_deletions
from rules.engine import get_or_create_global_rule
from rules.executor import execute_rule_cycle

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run periodic collector, pre-shutdown notifications, and rule cycles."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--once",
            action="store_true",
            help="Run a single scheduler tick and exit.",
        )
        parser.add_argument(
            "--tick-seconds",
            type=int,
            default=60,
            help="Loop sleep interval in seconds.",
        )

    def handle(self, *args, **options) -> None:
        once = options["once"]
        tick_sec = max(10, int(options["tick_seconds"]))
        last_collect: datetime | None = None
        last_rules: datetime | None = None

        self.stdout.write(self.style.SUCCESS("Scheduler pmx-resources-saver iniciado."))
        while True:
            now = timezone.now()
            rule = get_or_create_global_rule()

            collect_due = last_collect is None or (now - last_collect).total_seconds() >= rule.collector_interval_min * 60
            if collect_due:
                try:
                    run_collection(now=now)
                    last_collect = now
                except ProxmoxAPIError as exc:
                    logger.error("Collector failed: %s", exc)

            # Check notifications & rules at most every 5 minutes
            rules_due = last_rules is None or (now - last_rules).total_seconds() >= 300
            if rules_due:
                try:
                    send_pre_shutdown_notifications(rule=rule, now=now)
                    execute_rule_cycle(rule=rule, now=now)
                    execute_due_deletions(rule=rule, now=now)
                    last_rules = now
                except Exception as exc:
                    logger.error("Rule/notification cycle failed: %s", exc)

            if once:
                break
            time.sleep(tick_sec)
