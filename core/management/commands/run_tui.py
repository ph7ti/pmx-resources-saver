import getpass

from django.contrib.auth import authenticate
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Launch the interactive Textual TUI (SSH console)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--no-auth",
            action="store_true",
            help="Skip interactive login prompt (use only in trusted local shells).",
        )

    def handle(self, *args, **options) -> None:
        username = "local"
        if not options["no_auth"]:
            username = input("Usuário: ").strip()
            password = getpass.getpass("Senha: ")
            user = authenticate(username=username, password=password)
            if user is None:
                raise CommandError("Autenticação falhou.")

        try:
            from tui.app import PmxSaverTUI
        except ImportError as exc:
            raise CommandError("Pacote 'textual' não instalado. Execute: pip install textual") from exc

        app = PmxSaverTUI(username=username)
        app.run()
