from django.core.management.base import BaseCommand

from rules.executor import execute_rule_cycle


class Command(BaseCommand):
    help = "Evaluate shutdown rules and execute actions (respects dry-run setting)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Force dry-run mode without executing any power actions.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run evaluation even if outside the configured schedule window.",
        )

    def handle(self, *args, **options) -> None:
        dry_run = True if options["dry_run"] else None
        summary = execute_rule_cycle(dry_run=dry_run, force=options["force"])

        if summary.schedule_skipped:
            self.stdout.write("Fora da janela de agendamento — ciclo ignorado.")
            return

        mode_label = "DRY-RUN" if summary.dry_run else "EXECUÇÃO"
        self.stdout.write(
            self.style.SUCCESS(
                f"[{mode_label}] evaluated={summary.evaluated}, eligible={summary.eligible}, "
                f"notify_due={summary.notify_due}, dry_run_logged={summary.dry_run_logged}, "
                f"shutdown={summary.shutdown_succeeded}, forced_stop={summary.forced_stops}, "
                f"failures={summary.failures}"
            )
        )
        for line in summary.actions[:20]:
            self.stdout.write(f"  - {line}")
