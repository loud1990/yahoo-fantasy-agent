"""Command-line interface for the Yahoo Fantasy Agent."""

from __future__ import annotations

import uuid
from typing import Any

import typer
from langgraph.types import Command
from rich.console import Console
from rich.json import JSON
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from yfa.config import get_settings

app = typer.Typer(
    help="Yahoo Fantasy Agent — monitor teams and manage lineups with AI + approval.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


# ---------------------------------------------------------------------------
# Auth / discovery commands
# ---------------------------------------------------------------------------
@app.command()
def login() -> None:
    """Authenticate with Yahoo (one-time interactive OAuth login)."""
    from yfa.yahoo.auth import login as do_login

    console.print("[bold]Starting Yahoo OAuth login…[/bold]")
    console.print(
        "A URL will be shown (or opened). Approve access, then paste the code here."
    )
    do_login()
    console.print("[green]✓ Logged in. Token cached.[/green]")


@app.command()
def leagues() -> None:
    """List your active fantasy leagues."""
    from yfa.yahoo.client import get_client

    data = get_client().list_leagues()
    table = Table(title="Your Fantasy Leagues")
    for col in ("Sport", "League ID", "Name", "Week", "Team Key"):
        table.add_column(col)
    for lg in data:
        if "error" in lg:
            table.add_row(lg.get("sport", "?"), lg.get("league_id", "—"),
                          f"[red]{lg['error'][:40]}[/red]", "—", "—")
        else:
            table.add_row(
                lg["sport"], lg["league_id"], str(lg.get("name")),
                str(lg.get("current_week")), str(lg.get("my_team_key")),
            )
    console.print(table)


@app.command()
def roster(league_id: str, day: str = typer.Option(None, help="YYYY-MM-DD")) -> None:
    """Show your roster for a league."""
    from yfa.yahoo.client import get_client

    players = get_client().get_roster(league_id, day)
    table = Table(title=f"Roster — {league_id}" + (f" ({day})" if day else ""))
    for col in ("Slot", "Player", "Team", "Pos", "Status"):
        table.add_column(col)
    for p in players:
        status = p.get("status") or ""
        style = "red" if status else ""
        table.add_row(
            str(p.get("selected_position")), str(p.get("name")), str(p.get("team")),
            str(p.get("positions")), f"[{style}]{status}[/{style}]" if status else "",
        )
    console.print(table)


# ---------------------------------------------------------------------------
# Agent commands
# ---------------------------------------------------------------------------
def _render_message(msg: Any) -> None:
    role = getattr(msg, "type", "")
    content = getattr(msg, "content", "")
    if role == "ai" and content:
        console.print(Panel(Markdown(str(content)), title="Agent", border_style="cyan"))
    tool_calls = getattr(msg, "tool_calls", None)
    if tool_calls:
        for tc in tool_calls:
            console.print(f"  [dim]→ {tc['name']}({_short(tc.get('args'))})[/dim]")


def _short(args: Any, limit: int = 120) -> str:
    s = str(args)
    return s if len(s) <= limit else s[:limit] + "…"


def _handle_interrupt(intr: Any) -> Command:
    """Render an approval request and collect the human decision."""
    payload = intr.value if hasattr(intr, "value") else intr
    action = payload.get("action", payload) if isinstance(payload, dict) else payload
    console.print(
        Panel(JSON.from_data(action), title="⚠  Approval required", border_style="yellow")
    )
    if Confirm.ask("Approve this move?", default=False):
        return Command(resume={"approved": True})
    feedback = Prompt.ask("Reason for rejecting (optional)", default="not approved")
    return Command(resume={"approved": False, "feedback": feedback})


def _run_turn(agent: Any, payload: Any, config: dict) -> None:
    """Invoke the agent and drive any human-in-the-loop interrupts to completion."""
    result = agent.invoke(payload, config)
    while True:
        interrupts = result.get("__interrupt__") if isinstance(result, dict) else None
        if not interrupts:
            break
        command = _handle_interrupt(interrupts[0])
        result = agent.invoke(command, config)
    # Render the final assistant message.
    msgs = result.get("messages", []) if isinstance(result, dict) else []
    if msgs:
        _render_message(msgs[-1])


@app.command()
def run(task: str, thread: str = typer.Option(None, help="Conversation thread id")) -> None:
    """Run a one-shot task, e.g. 'optimize my lineups for today'."""
    from yfa.agent import build_agent

    agent = build_agent()
    config = {"configurable": {"thread_id": thread or str(uuid.uuid4())}}
    _run_turn(agent, {"messages": [("user", task)]}, config)


@app.command()
def chat(thread: str = typer.Option(None, help="Conversation thread id")) -> None:
    """Start an interactive chat session with the agent."""
    from yfa.agent import build_agent

    agent = build_agent()
    config = {"configurable": {"thread_id": thread or str(uuid.uuid4())}}
    console.print("[bold cyan]Fantasy agent ready.[/bold cyan] Type 'exit' to quit.\n")
    while True:
        try:
            user = Prompt.ask("[bold green]you[/bold green]")
        except (EOFError, KeyboardInterrupt):
            break
        if user.strip().lower() in {"exit", "quit", ":q"}:
            break
        _run_turn(agent, {"messages": [("user", user)]}, config)


@app.command()
def daily(
    thread: str = typer.Option("daily", help="Thread id for the daily routine"),
) -> None:
    """Run the daily routine: review every league, fix lineups, flag pickups."""
    from yfa.agent import build_agent

    agent = build_agent()
    config = {"configurable": {"thread_id": thread}}
    task = (
        "Run the daily check across ALL my leagues. For each: review today's "
        "lineup against injuries, who's actually playing today, and matchups; "
        "propose lineup fixes; then list the top 1-3 hot free-agent pickups with a "
        "suggested add/drop. Walk me through each proposed roster move for approval."
    )
    _run_turn(agent, {"messages": [("user", task)]}, config)


@app.command()
def snipe(
    league_id: str,
    add_player_id: int = typer.Option(..., help="Player id to add"),
    drop_player_id: int = typer.Option(None, help="Player id to drop (optional)"),
    at_time: str = typer.Option(None, "--at", help="Explicit ISO datetime, e.g. 2026-06-18T03:01"),
    weekday: str = typer.Option(None, help="Waiver run weekday, e.g. wednesday"),
    waiver_time: str = typer.Option(None, help="Waiver run time HH:MM (24h local)"),
    offset: int = typer.Option(1, help="Minutes after waiver run to fire"),
) -> None:
    """Schedule a one-shot waiver snipe (autonomous add/drop just after waivers run)."""
    from yfa import snipe as snipe_mod

    spec = snipe_mod.schedule_snipe(
        league_id=league_id, add_player_id=add_player_id, drop_player_id=drop_player_id,
        snipe_at=at_time, waiver_weekday=weekday, waiver_time=waiver_time,
        offset_minutes=offset,
    )
    console.print(
        Panel(JSON.from_data(spec), title=f"🎯 Snipe scheduled ({spec['method']})",
              border_style="green")
    )
    console.print(f"[dim]Cancel with: yfa snipe-cancel {spec['id']}[/dim]")


@app.command()
def snipes() -> None:
    """List scheduled and completed snipes."""
    from yfa import snipe as snipe_mod

    table = Table(title="Snipes")
    for col in ("ID", "League", "Add", "Drop", "Fire At", "Status"):
        table.add_column(col)
    for s in snipe_mod.list_snipes():
        color = {"scheduled": "yellow", "done": "green", "failed": "red",
                 "cancelled": "dim"}.get(s.get("status", ""), "")
        table.add_row(
            s["id"], s["league_id"], str(s.get("add_player_id")),
            str(s.get("drop_player_id") or "—"), s.get("fire_at", ""),
            f"[{color}]{s.get('status')}[/{color}]",
        )
    console.print(table)


@app.command()
def snipe_cancel(snipe_id: str) -> None:
    """Cancel a scheduled snipe by id."""
    from yfa import snipe as snipe_mod

    spec = snipe_mod.cancel_snipe(snipe_id)
    console.print(f"[green]Snipe {snipe_id} → {spec['status']}[/green]")


@app.command(hidden=True)
def run_snipe(snipe_id: str) -> None:
    """Execute a scheduled snipe NOW. Invoked by the one-shot OS job; not for manual use."""
    from yfa import snipe as snipe_mod

    spec = snipe_mod.execute_snipe(snipe_id)
    console.print(f"[snipe {snipe_id}] status={spec['status']} result={spec['result']}")


@app.command()
def config_show() -> None:
    """Show the effective configuration (secrets masked)."""
    from yfa.yahoo import auth

    s = get_settings()
    table = Table(title="Configuration")
    table.add_column("Key")
    table.add_column("Value")
    table.add_row("sports", ", ".join(s.sport_list))
    table.add_row("require_approval", str(s.require_approval))
    table.add_row("llm_model", s.llm_model)
    table.add_row("openai_base_url", s.openai_base_url)
    table.add_row("yahoo_creds", "set" if s.yahoo_consumer_key else "[red]missing[/red]")
    table.add_row("token_cached", str(auth.has_cached_token(s)))
    table.add_row("checkpoint_db", s.checkpoint_db)
    console.print(table)


if __name__ == "__main__":
    app()
