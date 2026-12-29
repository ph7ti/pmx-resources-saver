from __future__ import annotations

from django.core.management.base import BaseCommand

from rules.deletion import execute_due_deletions


class Command(BaseCommand):
    help = "Evaluate auto-deletions, dispatch notices, and execute due scheduled deletions."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Force dry-run simulation regardless of GlobalRule.dry_run.",
        )

    def handle(self, *args, **options) -> None:
        dry_run = True if options["dry_run"] else None
        summary = execute_due_deletions(dry_run=dry_run)
        self.stdout.write(
            self.style.SUCCESS(
                f"Exclusões processadas: auto_scheduled={summary.auto_scheduled}, "
                f"notices={summary.notices_sent}, dry_run={summary.dry_run_logged}, "
                f"executed={summary.executed}, protected={summary.skipped_protected}, "
                f"failures={summary.failures}"
            )
        )
