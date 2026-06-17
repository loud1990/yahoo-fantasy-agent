"""Roster valuation and trade-target analysis.

Pure functions over the normalized player dicts produced by
``yfa.yahoo.client``. These provide *structured signals* — positional
surplus/deficit, player value vs. replacement, and candidate trade pairings —
that the LLM agent reasons over. They are deliberately transparent heuristics,
not a black-box projection model.

Player "value" uses Yahoo ``percent_owned`` (rostered % across all Yahoo
leagues) as a universal market proxy, optionally blended with season points
when present. Higher = more valuable.
"""

from __future__ import annotations

from typing import Any

# Roster slots that are not real on-field positions.
_NON_POSITIONS = {"BN", "IR", "IR+", "IR-", "NA"}
# Flex-style slots: useful for depth but ambiguous for surplus math.
_FLEX = {"W/R/T", "W/R", "Q/W/R/T", "W/T", "R/W/T", "UTIL", "P", "G", "F", "Util"}


def player_value(p: dict[str, Any]) -> float:
    """A single comparable value score for a player (higher = better)."""
    po = p.get("percent_owned")
    pts = p.get("season_points")
    val = 0.0
    if isinstance(po, (int, float)):
        val += float(po)  # 0..100 market ownership
    if isinstance(pts, (int, float)):
        val += float(pts) * 0.1  # mild season-production nudge
    return round(val, 2)


def _eligible(p: dict[str, Any]) -> list[str]:
    pos = p.get("positions") or []
    if isinstance(pos, str):
        pos = [x.strip() for x in pos.replace("/", ",").split(",") if x.strip()]
    return [x for x in pos if x not in _NON_POSITIONS]


def starting_requirements(positions: dict[str, int]) -> dict[str, int]:
    """Real starting slots per position (drops bench/IR; keeps flex separately)."""
    return {
        pos: n
        for pos, n in positions.items()
        if pos not in _NON_POSITIONS
    }


def evaluate_roster(
    players: list[dict[str, Any]], positions: dict[str, int]
) -> dict[str, Any]:
    """Assess a roster's strength by position.

    For each non-flex starting position returns required slots, eligible depth,
    the value of the projected starters vs. the bench, and a status label of
    ``need`` / ``ok`` / ``surplus``.
    """
    reqs = starting_requirements(positions)
    by_pos: dict[str, list[dict[str, Any]]] = {}
    for p in players:
        for pos in _eligible(p):
            by_pos.setdefault(pos, []).append(p)

    report: dict[str, Any] = {}
    for pos, required in reqs.items():
        if pos in _FLEX:
            continue
        pool = sorted(by_pos.get(pos, []), key=player_value, reverse=True)
        starters = pool[:required]
        bench = pool[required:]
        depth = len(pool)
        surplus = depth - required
        starter_val = round(sum(player_value(x) for x in starters), 2)
        best_bench_val = max((player_value(x) for x in bench), default=0.0)

        if surplus <= 0 or (starters and player_value(starters[-1]) < 25):
            status = "need"
        elif surplus >= 2 and best_bench_val >= 40:
            status = "surplus"
        else:
            status = "ok"

        report[pos] = {
            "required": required,
            "depth": depth,
            "surplus": surplus,
            "starter_value": starter_val,
            "best_bench_value": round(best_bench_val, 2),
            "status": status,
            "starters": [_brief(x) for x in starters],
            "bench": [_brief(x) for x in bench],
        }
    return report


def evaluate_player_value(
    player: dict[str, Any], position_pool: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Value a player, and (if a position free-agent/replacement pool is given)
    flag whether they are over- or under-valued vs. replacement level."""
    val = player_value(player)
    out = {"player": _brief(player), "value": val}
    if position_pool:
        repl = sorted((player_value(x) for x in position_pool), reverse=True)
        replacement = repl[min(2, len(repl) - 1)] if repl else 0.0
        out["replacement_value"] = round(replacement, 2)
        edge = val - replacement
        out["value_over_replacement"] = round(edge, 2)
        out["assessment"] = (
            "undervalued / strong asset" if edge > 15
            else "overvalued / sell-high candidate" if edge < -10
            else "fairly valued"
        )
    return out


def find_trade_targets(
    rosters: dict[str, dict[str, Any]],
    positions: dict[str, int],
    max_per_team: int = 2,
) -> list[dict[str, Any]]:
    """Identify mutually-beneficial trades vs. each opposing team.

    ``rosters`` is the output of ``client.all_rosters``. Returns ranked trade
    proposals where you send from a position of surplus into the opponent's
    need, and receive from their surplus into your need.
    """
    mine = next((t for t in rosters.values() if t.get("is_mine")), None)
    if mine is None:
        return [{"error": "Could not identify your team in this league."}]

    my_eval = evaluate_roster(mine["players"], positions)
    my_needs = {p for p, d in my_eval.items() if d["status"] == "need"}
    my_surplus = {p for p, d in my_eval.items() if d["status"] == "surplus"}

    proposals: list[dict[str, Any]] = []
    for tkey, team in rosters.items():
        if team.get("is_mine"):
            continue
        their_eval = evaluate_roster(team["players"], positions)
        their_needs = {p for p, d in their_eval.items() if d["status"] == "need"}
        their_surplus = {p for p, d in their_eval.items() if d["status"] == "surplus"}

        # I give from (my surplus ∩ their need); I get from (their surplus ∩ my need).
        give_positions = my_surplus & their_needs
        recv_positions = their_surplus & my_needs
        if not (give_positions and recv_positions):
            continue

        team_proposals = []
        for recv_pos in recv_positions:
            for give_pos in give_positions:
                give_p = _most_expendable(my_eval[give_pos])
                recv_p = _best_available(their_eval[recv_pos])
                if not give_p or not recv_p:
                    continue
                gv, rv = give_p["value"], recv_p["value"]
                fairness = round(rv - gv, 2)
                team_proposals.append(
                    {
                        "with_team": team["name"],
                        "team_key": tkey,
                        "you_give": give_p,
                        "you_receive": recv_p,
                        "give_position": give_pos,
                        "receive_position": recv_pos,
                        "value_delta_to_you": fairness,
                        "rationale": (
                            f"You have surplus at {give_pos} and need {recv_pos}; "
                            f"{team['name']} is the mirror image."
                        ),
                        "score": round(rv + (10 - abs(fairness)), 2),
                    }
                )
        team_proposals.sort(key=lambda x: x["score"], reverse=True)
        proposals.extend(team_proposals[:max_per_team])

    proposals.sort(key=lambda x: x["score"], reverse=True)
    return proposals


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _brief(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "player_id": p.get("player_id"),
        "name": p.get("name"),
        "team": p.get("team"),
        "positions": p.get("positions"),
        "percent_owned": p.get("percent_owned"),
        "value": player_value(p),
    }


def _most_expendable(pos_eval: dict[str, Any]) -> dict[str, Any] | None:
    """Best bench piece you can afford to trade from a surplus position."""
    bench = pos_eval.get("bench") or []
    return bench[0] if bench else None


def _best_available(pos_eval: dict[str, Any]) -> dict[str, Any] | None:
    """The opponent's most expendable startable asset at a surplus position."""
    bench = pos_eval.get("bench") or []
    if bench:
        return bench[0]
    starters = pos_eval.get("starters") or []
    return starters[-1] if starters else None
