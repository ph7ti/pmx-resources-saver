from pathlib import Path

from django.core.management.base import BaseCommand

from core.backup import export_backup_str, send_backup_by_email


class Command(BaseCommand):
    help = "Export pmx-resources-saver configuration and state backup (JSON/YAML)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--format", default="json", choices=["json", "yaml"])
        parser.add_argument("--output", default="", help="Optional output file path.")
        parser.add_argument("--email", default="", help="Optional comma-separated recipients.")

    def handle(self, *args, **options) -> None:
        fmt = options["format"]
        data = export_backup_str(fmt=fmt)
        output = options["output"]
        if output:
            Path(output).write_text(data, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Backup salvo em {output}"))
        else:
            self.stdout.write(data)

        recipients = [r.strip() for r in options["email"].split(",") if r.strip()]
        if recipients:
            send_backup_by_email(recipients=recipients, fmt=fmt)
            self.stdout.write(self.style.SUCCESS(f"Backup enviado para: {', '.join(recipients)}"))
