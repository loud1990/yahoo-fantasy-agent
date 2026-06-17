"""Player news & injury signals from ESPN's public (key-less) JSON endpoints.

These are best-effort, unofficial endpoints. Everything is wrapped so a failure
degrades gracefully to an empty list rather than breaking the agent.
"""

from __future__ import annotations

from typing import Any

import httpx

# Yahoo game code -> ESPN sport/league path
_ESPN_PATH = {
    "nfl": "football/nfl",
    "nba": "basketball/nba",
    "mlb": "baseball/mlb",
    "nhl": "hockey/nhl",
}

_BASE = "https://site.api.espn.com/apis/site/v2/sports"
_TIMEOUT = httpx.Timeout(10.0)


def _get(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        resp = httpx.get(url, params=params, timeout=_TIMEOUT, follow_redirects=True)
        resp.raise_for_status()
        return resp.json()
    except Exception:  # noqa: BLE001 - best-effort source
        return {}


def league_news(sport: str, limit: int = 20) -> list[dict[str, Any]]:
    """Recent league-wide headlines for a sport."""
    path = _ESPN_PATH.get(sport.lower())
    if not path:
        return []
    data = _get(f"{_BASE}/{path}/news", {"limit": limit})
    out: list[dict[str, Any]] = []
    for art in data.get("articles", [])[:limit]:
        out.append(
            {
                "headline": art.get("headline"),
                "description": art.get("description"),
                "published": art.get("published"),
                "type": art.get("type"),
                "link": (art.get("links", {}).get("web", {}) or {}).get("href"),
            }
        )
    return out


def injuries(sport: str) -> list[dict[str, Any]]:
    """Current injury report for a sport, keyed by team."""
    path = _ESPN_PATH.get(sport.lower())
    if not path:
        return []
    data = _get(f"{_BASE}/{path}/injuries")
    out: list[dict[str, Any]] = []
    for team in data.get("injuries", []):
        team_name = team.get("displayName") or team.get("team", {}).get("displayName")
        for item in team.get("injuries", []):
            athlete = item.get("athlete", {}) or {}
            out.append(
                {
                    "team": team_name,
                    "player": athlete.get("displayName"),
                    "position": (athlete.get("position", {}) or {}).get("abbreviation"),
                    "status": item.get("status"),
                    "detail": (item.get("details", {}) or {}).get("type")
                    or item.get("shortComment")
                    or item.get("longComment"),
                    "date": item.get("date"),
                }
            )
    return out


def player_news(sport: str, player_name: str, limit: int = 5) -> list[dict[str, Any]]:
    """Filter league news for mentions of a specific player (cheap heuristic)."""
    name_l = player_name.lower()
    hits = []
    for art in league_news(sport, limit=50):
        blob = f"{art.get('headline','')} {art.get('description','')}".lower()
        if name_l in blob:
            hits.append(art)
        if len(hits) >= limit:
            break
    return hits
