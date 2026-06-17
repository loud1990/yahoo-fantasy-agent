"""Thin, agent-friendly wrapper over the Yahoo Fantasy Sports API.

Wraps ``yahoo_fantasy_api`` to expose the read + write operations the agent
needs, normalizing return shapes into plain dicts that are easy to serialize
into LLM tool results.
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from typing import Any

import yahoo_fantasy_api as yapi

from yfa.config import Settings, get_settings
from yfa.yahoo.auth import get_oauth


class YahooClient:
    """High-level client bound to an authenticated Yahoo session."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._oauth = get_oauth(self.settings)
        self._league_cache: dict[str, yapi.League] = {}

    # -- internals -----------------------------------------------------------
    def _refresh(self) -> None:
        if not self._oauth.token_is_valid():
            self._oauth.refresh_access_token()

    def _game(self, sport: str) -> yapi.Game:
        self._refresh()
        return yapi.Game(self._oauth, sport)

    def league(self, league_id: str) -> yapi.League:
        if league_id not in self._league_cache:
            self._refresh()
            self._league_cache[league_id] = yapi.League(self._oauth, league_id)
        return self._league_cache[league_id]

    # -- discovery -----------------------------------------------------------
    def list_leagues(self) -> list[dict[str, Any]]:
        """Return every active league across configured sports for this user."""
        leagues: list[dict[str, Any]] = []
        for sport in self.settings.sport_list:
            try:
                gm = self._game(sport)
                for lid in gm.league_ids():
                    try:
                        lg = self.league(lid)
                        s = lg.settings()
                        leagues.append(
                            {
                                "sport": sport,
                                "league_id": lid,
                                "name": s.get("name", lid),
                                "current_week": _safe(lg.current_week),
                                "my_team_key": _safe(lg.team_key),
                            }
                        )
                    except Exception as exc:  # noqa: BLE001 - league may be archived
                        leagues.append(
                            {"sport": sport, "league_id": lid, "error": str(exc)}
                        )
            except Exception as exc:  # noqa: BLE001 - sport not played by user
                leagues.append({"sport": sport, "error": str(exc)})
        return leagues

    def my_team(self, league_id: str) -> yapi.Team:
        lg = self.league(league_id)
        return lg.to_team(lg.team_key())

    # -- roster / lineup -----------------------------------------------------
    def get_roster(self, league_id: str, day: str | None = None) -> list[dict[str, Any]]:
        """Return the user's roster for a given day (YYYY-MM-DD; default today)."""
        tm = self.my_team(league_id)
        kwargs = {}
        if day:
            kwargs["day"] = _parse_day(day)
        roster = tm.roster(**kwargs)
        return [_player_summary(p) for p in roster]

    def get_positions(self, league_id: str) -> dict[str, int]:
        """Roster position slots and counts, e.g. {'QB': 1, 'RB': 2, 'BN': 6}."""
        lg = self.league(league_id)
        out: dict[str, int] = {}
        for slot in lg.settings().get("roster_positions", []):
            pos = slot.get("position")
            out[pos] = out.get(pos, 0) + int(slot.get("count", 1))
        return out

    def set_lineup(
        self, league_id: str, changes: list[dict[str, str]], day: str | None = None
    ) -> dict[str, Any]:
        """Apply lineup position changes.

        ``changes`` is a list of {"player_id": "1234", "position": "RB"|"BN"|...}.
        """
        tm = self.my_team(league_id)
        modified = [
            {"player_id": int(c["player_id"]), "selected_position": c["position"]}
            for c in changes
        ]
        target_day = _parse_day(day) if day else _dt.date.today()
        tm.change_positions(target_day, modified)
        return {"status": "ok", "applied": changes, "day": target_day.isoformat()}

    # -- waivers / free agents ----------------------------------------------
    def free_agents(
        self, league_id: str, position: str | None = None, limit: int = 25
    ) -> list[dict[str, Any]]:
        lg = self.league(league_id)
        players = lg.free_agents(position) if position else lg.free_agents("")
        return [_player_summary(p) for p in players[:limit]]

    def player_details(
        self, league_id: str, players: list[str | int]
    ) -> list[dict[str, Any]]:
        lg = self.league(league_id)
        details = lg.player_details(list(players))
        return [_player_summary(p) for p in details]

    def percent_owned(self, league_id: str, player_ids: list[int]) -> list[dict[str, Any]]:
        lg = self.league(league_id)
        return lg.percent_owned(player_ids)

    # -- transactions (write) -----------------------------------------------
    def add_drop(
        self,
        league_id: str,
        add_player_id: int | None = None,
        drop_player_id: int | None = None,
    ) -> dict[str, Any]:
        """Add and/or drop a player. Pass both for a swap, or one for a single move."""
        tm = self.my_team(league_id)
        if add_player_id and drop_player_id:
            tm.add_and_drop_players(int(add_player_id), int(drop_player_id))
            action = "add_and_drop"
        elif add_player_id:
            tm.add_player(int(add_player_id))
            action = "add"
        elif drop_player_id:
            tm.drop_player(int(drop_player_id))
            action = "drop"
        else:
            raise ValueError("Provide add_player_id and/or drop_player_id.")
        return {
            "status": "ok",
            "action": action,
            "add": add_player_id,
            "drop": drop_player_id,
        }

    # -- league-wide rosters (for trade analysis) ---------------------------
    def teams(self, league_id: str) -> dict[str, dict[str, Any]]:
        """All teams in the league, keyed by team_key."""
        lg = self.league(league_id)
        return lg.teams()

    def team_roster(self, league_id: str, team_key: str) -> list[dict[str, Any]]:
        lg = self.league(league_id)
        return [_player_summary(p) for p in lg.to_team(team_key).roster()]

    def all_rosters(self, league_id: str) -> dict[str, dict[str, Any]]:
        """Every team's roster, with each player enriched with percent_owned.

        Returns {team_key: {"name", "is_mine", "players": [...]}}.
        """
        lg = self.league(league_id)
        my_key = _safe(lg.team_key)
        teams = lg.teams()
        out: dict[str, dict[str, Any]] = {}
        all_ids: list[int] = []
        for tkey, tinfo in teams.items():
            players = [_player_summary(p) for p in lg.to_team(tkey).roster()]
            out[tkey] = {
                "name": tinfo.get("name", tkey),
                "is_mine": tkey == my_key,
                "players": players,
            }
            all_ids.extend(int(p["player_id"]) for p in players if p.get("player_id"))

        # Enrich with market value (percent owned), batched.
        owned: dict[int, Any] = {}
        for i in range(0, len(all_ids), 25):
            try:
                for rec in lg.percent_owned(all_ids[i : i + 25]):
                    owned[int(rec.get("player_id"))] = rec.get("percent_owned")
            except Exception:  # noqa: BLE001 - value enrichment is best-effort
                continue
        for team in out.values():
            for p in team["players"]:
                pid = p.get("player_id")
                if pid is not None and int(pid) in owned:
                    p["percent_owned"] = owned[int(pid)]
        return out

    # -- matchups ------------------------------------------------------------
    def matchup(self, league_id: str, week: int | None = None) -> dict[str, Any]:
        lg = self.league(league_id)
        wk = week or _safe(lg.current_week)
        try:
            raw = lg.matchups(week=wk)
        except Exception as exc:  # noqa: BLE001
            return {"week": wk, "error": str(exc)}
        return {"week": wk, "raw": raw}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _safe(fn: Any) -> Any:
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def _parse_day(day: str) -> _dt.date:
    return _dt.datetime.strptime(day, "%Y-%m-%d").date()


def _player_summary(p: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Yahoo player dict to the fields the agent cares about."""
    pos = p.get("selected_position")
    if isinstance(pos, list):  # sometimes nested
        pos = next((d.get("position") for d in pos if isinstance(d, dict)), None)
    return {
        "player_id": p.get("player_id"),
        "name": p.get("name"),
        "team": p.get("editorial_team_abbr") or p.get("team"),
        "positions": p.get("eligible_positions") or p.get("display_position"),
        "selected_position": pos,
        "status": p.get("status") or p.get("status_full") or "",
        "injury_note": p.get("injury_note", ""),
        "percent_owned": p.get("percent_owned"),
        "season_points": p.get("player_points", {}).get("total")
        if isinstance(p.get("player_points"), dict)
        else None,
    }


@lru_cache
def get_client() -> YahooClient:
    return YahooClient()
