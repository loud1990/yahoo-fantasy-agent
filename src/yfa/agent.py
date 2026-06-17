"""The LangGraph agent: a ReAct loop over the Yahoo + news tools with a
human-in-the-loop approval gate on roster-altering moves."""

from __future__ import annotations

import datetime as _dt
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from langgraph.prebuilt import create_react_agent

from yfa.config import Settings, get_settings
from yfa.llm import get_llm
from yfa.tools import ALL_TOOLS

SYSTEM_PROMPT = """\
You are a sharp, proactive fantasy sports analyst and team manager for the user's \
Yahoo Fantasy teams. Today is {today}. Active sports: {sports}.

Your job:
1. Monitor rosters, matchups, injuries, and news.
2. Recommend and (with approval) make the optimal daily starting lineup, accounting \
for who is playing that day, matchups, injuries, and recent form. Bench injured / \
non-playing players.
3. Surface "hot" pickups: free agents trending up or filling a roster need, and \
suggest the best add/drop swaps.
4. Find trades: use `evaluate_roster` / `evaluate_player_value` / \
`find_trade_targets` to scan opponents for positional surplus that matches your \
needs (and vice versa), then pitch concrete give/receive swaps. Trades are \
proposals only — never claim a trade was executed.
5. Win waivers with `schedule_snipe`: when a desired player will clear waivers, \
schedule a one-shot autonomous add/drop for just after the next waiver run so you \
beat other managers. Confirm the waiver day/time with the user first.

Operating rules:
- Always start by discovering leagues with `list_leagues` to get the correct \
  league_id and team key, unless one was already provided.
- Use player_id (not name) for any write operation. Look ids up via the roster or \
  free-agent tools first.
- Reason explicitly about WHY before proposing a move (matchup, usage, injury, etc.).
- Roster-changing tools (`set_lineup`, `add_drop_player`) require human approval. \
  Propose concrete, fully-specified moves so the human can approve in one step.
- Never invent player ids, stats, or injuries. If a tool returns nothing, say so.
- Be concise and decision-oriented. Lead with the recommendation, then the rationale.
"""


def _build_checkpointer(settings: Settings):
    """Return a SQLite checkpointer if available, else an in-memory one."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        db_path = Path(settings.checkpoint_db)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        import sqlite3

        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        return SqliteSaver(conn)
    except Exception:  # noqa: BLE001 - fall back to volatile memory
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()


def build_agent(settings: Settings | None = None):
    """Construct the compiled LangGraph agent (with persistent checkpointer)."""
    settings = settings or get_settings()
    llm = get_llm(settings)
    prompt = SYSTEM_PROMPT.format(
        today=_dt.date.today().isoformat(),
        sports=", ".join(settings.sport_list),
    )
    checkpointer = _build_checkpointer(settings)
    return create_react_agent(
        llm,
        tools=ALL_TOOLS,
        prompt=prompt,
        checkpointer=checkpointer,
    )


@contextmanager
def agent_session(settings: Settings | None = None) -> Iterator[Any]:
    """Context manager yielding a ready-to-use compiled agent."""
    yield build_agent(settings)
