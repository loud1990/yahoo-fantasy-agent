"""LangChain tools the agent uses to read and modify Yahoo Fantasy teams.

Read tools run freely. Write tools (lineup changes, add/drop) route through a
human-in-the-loop approval gate using LangGraph's ``interrupt`` so a human can
approve, edit, or reject the move before it touches the real account.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool
from langgraph.types import interrupt

from yfa import snipe as snipe_mod
from yfa.config import get_settings
from yfa.data import news
from yfa.yahoo.client import get_client


def _require_approval(action: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    """Pause for human approval if enabled.

    Returns ``(approved, action, feedback)`` where ``action`` may contain
    human-supplied edits. Returning (rather than raising) on rejection lets the
    agent report the outcome and keep going instead of crashing the run.
    """
    if not get_settings().require_approval:
        return True, action, ""

    decision = interrupt({"type": "approval_request", "action": action})
    if decision is True:
        return True, action, ""
    if isinstance(decision, dict):
        approved = bool(decision.get("approved", False))
        # Allow the human to override fields (e.g. swap which player to drop).
        edited = {**action, **decision.get("edits", {})}
        return approved, edited, str(decision.get("feedback", ""))
    return False, action, "rejected"


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------
@tool
def list_leagues() -> list[dict[str, Any]]:
    """List all of the user's active fantasy leagues across configured sports,
    including each league_id, name, current week, and the user's team key."""
    return get_client().list_leagues()


@tool
def get_roster(league_id: str, day: str | None = None) -> list[dict[str, Any]]:
    """Get the user's current roster for a league. ``day`` is optional YYYY-MM-DD
    (defaults to today). Returns players with positions, lineup slot, and status."""
    return get_client().get_roster(league_id, day)


@tool
def get_roster_positions(league_id: str) -> dict[str, int]:
    """Get the league's roster slot structure (e.g. how many QB/RB/BN slots)."""
    return get_client().get_positions(league_id)


@tool
def list_free_agents(
    league_id: str, position: str | None = None, limit: int = 25
) -> list[dict[str, Any]]:
    """List available free agents in a league, optionally filtered by position
    (e.g. 'RB', 'PG'). Useful for finding pickup candidates."""
    return get_client().free_agents(league_id, position, limit)


@tool
def get_player_details(league_id: str, players: list[str]) -> list[dict[str, Any]]:
    """Look up detailed info for players by name or id within a league."""
    return get_client().player_details(league_id, players)


@tool
def get_matchup(league_id: str, week: int | None = None) -> dict[str, Any]:
    """Get the user's matchup for a given week (defaults to current week)."""
    return get_client().matchup(league_id, week)


@tool
def get_injuries(sport: str) -> list[dict[str, Any]]:
    """Get the current league-wide injury report for a sport
    (one of: nfl, nba, mlb, nhl)."""
    return news.injuries(sport)


@tool
def get_news(sport: str, limit: int = 20) -> list[dict[str, Any]]:
    """Get recent league-wide news headlines for a sport (nfl, nba, mlb, nhl)."""
    return news.league_news(sport, limit)


@tool
def get_player_news(sport: str, player_name: str) -> list[dict[str, Any]]:
    """Find recent news mentioning a specific player."""
    return news.player_news(sport, player_name)


# ---------------------------------------------------------------------------
# Write tools (human-in-the-loop)
# ---------------------------------------------------------------------------
@tool
def set_lineup(
    league_id: str, changes: list[dict[str, str]], day: str | None = None
) -> dict[str, Any]:
    """Set/optimize the starting lineup. ``changes`` is a list of
    {"player_id": "1234", "position": "RB"} entries (use "BN" to bench).
    Requires human approval before applying."""
    action = {
        "tool": "set_lineup",
        "league_id": league_id,
        "changes": changes,
        "day": day,
    }
    approved, action, feedback = _require_approval(action)
    if not approved:
        return {"status": "rejected", "feedback": feedback, "proposed": action}
    return get_client().set_lineup(
        action["league_id"], action["changes"], action.get("day")
    )


@tool
def add_drop_player(
    league_id: str,
    add_player_id: int | None = None,
    drop_player_id: int | None = None,
) -> dict[str, Any]:
    """Add and/or drop a player (a waiver claim / free-agent pickup or a swap).
    Pass both ids for a swap, or just one for a single add or drop.
    Requires human approval before applying."""
    action = {
        "tool": "add_drop_player",
        "league_id": league_id,
        "add_player_id": add_player_id,
        "drop_player_id": drop_player_id,
    }
    approved, action, feedback = _require_approval(action)
    if not approved:
        return {"status": "rejected", "feedback": feedback, "proposed": action}
    return get_client().add_drop(
        action["league_id"],
        action.get("add_player_id"),
        action.get("drop_player_id"),
    )


@tool
def evaluate_roster(league_id: str, team_key: str | None = None) -> dict[str, Any]:
    """Assess a team's strength by position (your team if team_key omitted).
    Returns per-position required slots, depth, starter value, and a status of
    need/ok/surplus — the basis for identifying trade fits."""
    from yfa import analysis

    client = get_client()
    positions = client.get_positions(league_id)
    if team_key:
        players = client.team_roster(league_id, team_key)
    else:
        players = client.get_roster(league_id)
    return analysis.evaluate_roster(players, positions)


@tool
def evaluate_player_value(league_id: str, player: str) -> dict[str, Any]:
    """Estimate a player's trade value and whether they are over- or under-valued
    relative to replacement-level free agents at their position."""
    from yfa import analysis

    client = get_client()
    details = client.player_details(league_id, [player])
    if not details:
        return {"error": f"No player found for {player!r}"}
    p = details[0]
    pool = []
    positions = p.get("positions") or []
    primary = positions[0] if isinstance(positions, list) and positions else None
    if primary:
        try:
            pool = client.free_agents(league_id, primary, limit=15)
        except Exception:  # noqa: BLE001
            pool = []
    return analysis.evaluate_player_value(p, pool)


@tool
def find_trade_targets(league_id: str, max_per_team: int = 2) -> list[dict[str, Any]]:
    """Scan every opposing roster in the league and surface mutually-beneficial
    trades: where you have positional surplus the opponent needs, and they have
    surplus at a position you need. Returns ranked, concrete give/receive pairs.
    (Proposes trades only — executing a trade remains a manual step.)"""
    from yfa import analysis

    client = get_client()
    positions = client.get_positions(league_id)
    rosters = client.all_rosters(league_id)
    return analysis.find_trade_targets(rosters, positions, max_per_team)


@tool
def list_snipes() -> list[dict[str, Any]]:
    """List all scheduled/completed waiver snipes and their status."""
    return snipe_mod.list_snipes()


@tool
def schedule_snipe(
    league_id: str,
    add_player_id: int,
    drop_player_id: int | None = None,
    snipe_at: str | None = None,
    waiver_weekday: str | None = None,
    waiver_time: str | None = None,
    offset_minutes: int = 1,
) -> dict[str, Any]:
    """Schedule a one-shot "snipe": automatically add ``add_player_id`` (and drop
    ``drop_player_id`` if given) the moment a player clears waivers and becomes a
    free agent — the instant after the next waiver run — to beat other managers.

    Specify the time EITHER as an explicit ``snipe_at`` ISO datetime
    (e.g. "2026-06-18T03:01"), OR as the recurring waiver run via
    ``waiver_weekday`` ("wednesday") + ``waiver_time`` ("03:00", 24h local);
    ``offset_minutes`` (default 1) is added so it fires just after processing.

    This fires UNATTENDED at that future time via a one-shot OS job, so it
    requires human approval now."""
    # Resolve the time up front so the human approves the real fire moment.
    fire_at = snipe_mod.compute_snipe_time(
        snipe_at, waiver_weekday, waiver_time, offset_minutes
    ).isoformat(timespec="minutes")
    action = {
        "tool": "schedule_snipe",
        "league_id": league_id,
        "add_player_id": add_player_id,
        "drop_player_id": drop_player_id,
        "fire_at": fire_at,
        "note": "Unattended add/drop will execute at fire_at without further prompts.",
    }
    approved, action, feedback = _require_approval(action)
    if not approved:
        return {"status": "rejected", "feedback": feedback, "proposed": action}
    return snipe_mod.schedule_snipe(
        league_id=action["league_id"],
        add_player_id=action["add_player_id"],
        drop_player_id=action.get("drop_player_id"),
        snipe_at=fire_at,
    )


@tool
def cancel_snipe(snipe_id: str) -> dict[str, Any]:
    """Cancel a previously scheduled snipe by its id and remove its OS job."""
    return snipe_mod.cancel_snipe(snipe_id)


READ_TOOLS = [
    list_leagues,
    get_roster,
    get_roster_positions,
    list_free_agents,
    get_player_details,
    get_matchup,
    get_injuries,
    get_news,
    get_player_news,
    evaluate_roster,
    evaluate_player_value,
    find_trade_targets,
    list_snipes,
]

WRITE_TOOLS = [set_lineup, add_drop_player, schedule_snipe, cancel_snipe]

ALL_TOOLS = READ_TOOLS + WRITE_TOOLS
