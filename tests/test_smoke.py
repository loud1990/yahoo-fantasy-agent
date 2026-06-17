"""Smoke tests that don't require Yahoo credentials or network access."""

from __future__ import annotations

import os

os.environ.setdefault("YAHOO_CONSUMER_KEY", "test-key")
os.environ.setdefault("YAHOO_CONSUMER_SECRET", "test-secret")
os.environ.setdefault("OPENAI_API_KEY", "test")


def test_settings_sport_list():
    from yfa.config import Settings

    s = Settings(YFA_SPORTS="nfl, nba ,mlb")
    assert s.sport_list == ["nfl", "nba", "mlb"]


def test_tools_registered():
    from yfa.tools import ALL_TOOLS, READ_TOOLS, WRITE_TOOLS

    names = {t.name for t in ALL_TOOLS}
    assert {"list_leagues", "get_roster", "set_lineup", "add_drop_player"} <= names
    assert len(ALL_TOOLS) == len(READ_TOOLS) + len(WRITE_TOOLS)


def test_player_summary_normalization():
    from yfa.yahoo.client import _player_summary

    out = _player_summary(
        {
            "player_id": 5,
            "name": "Test Player",
            "editorial_team_abbr": "SF",
            "selected_position": [{"position": "RB"}],
            "status": "Q",
        }
    )
    assert out["player_id"] == 5
    assert out["selected_position"] == "RB"
    assert out["team"] == "SF"


def test_news_unknown_sport_returns_empty():
    from yfa.data import news

    assert news.league_news("cricket") == []
    assert news.injuries("cricket") == []


def _pl(pid, name, pos, owned):
    return {"player_id": pid, "name": name, "positions": [pos],
            "team": "X", "percent_owned": owned}


def test_evaluate_roster_flags_need_and_surplus():
    from yfa.analysis import evaluate_roster

    positions = {"QB": 1, "RB": 2, "WR": 2, "BN": 3}
    # Deep at RB (4), thin at WR (1).
    players = [
        _pl(1, "QB1", "QB", 80),
        _pl(2, "RB1", "RB", 90), _pl(3, "RB2", "RB", 85),
        _pl(4, "RB3", "RB", 70), _pl(5, "RB4", "RB", 60),
        _pl(6, "WR1", "WR", 75),
    ]
    rep = evaluate_roster(players, positions)
    assert rep["RB"]["status"] == "surplus"
    assert rep["WR"]["status"] == "need"


def test_find_trade_targets_matches_mirror_needs():
    from yfa.analysis import find_trade_targets

    positions = {"QB": 1, "RB": 2, "WR": 2, "BN": 3}
    rosters = {
        "me": {"name": "Me", "is_mine": True, "players": [
            _pl(1, "QB1", "QB", 80),
            _pl(2, "RB1", "RB", 90), _pl(3, "RB2", "RB", 85),
            _pl(4, "RB3", "RB", 70), _pl(5, "RB4", "RB", 60),
            _pl(6, "WR1", "WR", 55),
        ]},
        "opp": {"name": "Rivals", "is_mine": False, "players": [
            _pl(11, "QBx", "QB", 78),
            _pl(12, "WRa", "WR", 92), _pl(13, "WRb", "WR", 88),
            _pl(14, "WRc", "WR", 72), _pl(15, "WRd", "WR", 64),
            _pl(16, "RBx", "RB", 50),
        ]},
    }
    proposals = find_trade_targets(rosters, positions)
    assert proposals, "expected at least one trade proposal"
    top = proposals[0]
    assert top["give_position"] == "RB"
    assert top["receive_position"] == "WR"
    assert top["with_team"] == "Rivals"


def test_llm_factory_builds(monkeypatch):
    from yfa.llm import get_llm

    llm = get_llm()
    assert llm.model_name == os.environ.get("LLM_MODEL", "gpt-4o-mini")
