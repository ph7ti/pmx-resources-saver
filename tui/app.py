from __future__ import annotations

from django.contrib.auth import authenticate
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Static, TabbedContent, TabPane

from core.models import Resource, WhitelistEntry
from core.roles import is_admin, is_operator_or_admin
from reports.generator import build_report_rows
from rules.engine import evaluate_all_resources, get_or_create_global_rule
from rules.executor import execute_rule_cycle


class PmxSaverTUI(App):
    """Interactive Textual TUI for SSH operation of pmx-resources-saver."""

    TITLE = "pmx-resources-saver (TUI)"
    BINDINGS = [
        Binding("r", "refresh", "Atualizar"),
        Binding("d", "dry_run", "Dry-Run"),
        Binding("q", "quit", "Sair"),
    ]

    def __init__(self, username: str = "cli"):
        super().__init__()
        self.username = username

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent():
            with TabPane("Status", id="tab-status"):
                yield Static(id="status-summary")
                yield DataTable(id="tbl-resources")
            with TabPane("Relatórios", id="tab-reports"):
                yield DataTable(id="tbl-reports")
            with TabPane("Whitelist", id="tab-whitelist"):
                yield DataTable(id="tbl-whitelist")
            with TabPane("Ações", id="tab-actions"):
                with Vertical():
                    yield Static("Execute dry-run ou recarregue dados pelos atalhos (r / d / q).")
                    yield Button("Executar Dry-Run agora", id="btn-dry-run", variant="warning")
                    yield Static(id="action-output")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_all()

    def refresh_all(self) -> None:
        rule = get_or_create_global_rule()
        evals = evaluate_all_resources(rule=rule)
        eligible = sum(1 for e in evals if e.eligible)
        qs = Resource.objects.filter(present_in_cluster=True)
        self.query_one("#status-summary", Static).update(
            f"Total: {qs.count()} | Running: {qs.filter(status='running').count()} | "
            f"Stopped: {qs.filter(status='stopped').count()} | Paused: {qs.filter(status='paused').count()} | "
            f"Elegíveis: {eligible} | Dry-Run: {rule.dry_run}"
        )

        tbl_res = self.query_one("#tbl-resources", DataTable)
        tbl_res.clear(columns=True)
        tbl_res.add_columns("VMID", "Nome", "Tipo", "Node", "Status", "Owner", "Regra")
        for ev in evals:
            r = ev.resource
            tbl_res.add_row(str(r.vmid), r.name, r.resource_type, r.node, r.status, r.owner, ev.source)

        tbl_rep = self.query_one("#tbl-reports", DataTable)
        tbl_rep.clear(columns=True)
        tbl_rep.add_columns("VMID", "Status", "Owner", "Uptime", "Downtime", "S/P/Sh/St")
        for row in build_report_rows(window_days=7):
            tbl_rep.add_row(
                str(row.vmid),
                row.status,
                row.owner,
                row.uptime or "-",
                row.downtime or "-",
                f"{row.count_start}/{row.count_pause}/{row.count_shutdown}/{row.count_stop}",
            )

        tbl_wl = self.query_one("#tbl-whitelist", DataTable)
        tbl_wl.clear(columns=True)
        tbl_wl.add_columns("ID/Faixa", "Justificativa", "Expira em", "Ativa")
        for entry in WhitelistEntry.objects.all().order_by("vmid_start"):
            rng = f"{entry.vmid_start}-{entry.vmid_end}" if entry.vmid_end else str(entry.vmid_start)
            tbl_wl.add_row(rng, entry.justification, entry.expires_at.strftime("%Y-%m-%d"), str(entry.is_active()))

    def action_refresh(self) -> None:
        self.refresh_all()

    def action_dry_run(self) -> None:
        summary = execute_rule_cycle(dry_run=True, force=True)
        self.query_one("#action-output", Static).update(
            f"Dry-run concluído: evaluated={summary.evaluated}, eligible={summary.eligible}, notify_due={summary.notify_due}"
        )
        self.refresh_all()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-dry-run":
            self.action_dry_run()
