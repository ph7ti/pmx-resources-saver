from django.core.management.base import BaseCommand

from proxmox.collector import run_collection


class Command(BaseCommand):
    help = "Collect resources, snapshots, tasks, and counters from the Proxmox VE API."

    def handle(self, *args, **options) -> None:
        result = run_collection()
        self.stdout.write(
            self.style.SUCCESS(
                f"Coleta concluída: seen={result.resources_seen}, "
                f"created={result.resources_created}, "
                f"updated={result.resources_updated}, "
                f"removed={result.resources_removed}, "
                f"snapshots={result.snapshots_created}, "
                f"tasks={result.tasks_processed}, "
                f"counters+={result.counters_incremented}"
            )
        )
