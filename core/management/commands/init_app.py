from django.core.management.base import BaseCommand

from core.roles import ensure_roles
from rules.engine import get_or_create_global_rule


class Command(BaseCommand):
    help = "Initialize default roles (admin, operator, viewer) and global rule."

    def handle(self, *args, **options) -> None:
        ensure_roles()
        rule = get_or_create_global_rule()
        self.stdout.write(
            self.style.SUCCESS(
                f"Roles e regra global inicializados (default_max_days={rule.default_max_days}, dry_run={rule.dry_run})."
            )
        )
