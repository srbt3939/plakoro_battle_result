"""Character detail (G5) aggregation (手順6 §5)."""

from __future__ import annotations

from typing import Any


def _side_matches_character(side: dict[str, Any], character_id: int) -> bool:
    return (
        int(side["pokemon_id"]) == character_id
        or (side.get("end_pokemon_id") is not None and int(side["end_pokemon_id"]) == character_id)
    )


def _extract_character_side(battle: dict[str, Any], character_id: int) -> dict[str, Any]:
    """Match character.js getCharacterSide() (checks player1 first even in mirrors)."""
    fp = battle.get("first_player")
    if _side_matches_character(battle["player1"], character_id):
        order_bucket = "first" if fp == 1 else ("second" if fp == 2 else "unknown")
        return {
            "battle": battle,
            "player": battle["player1"],
            "opponent": battle["player2"],
            "order_bucket": order_bucket,
        }
    order_bucket = "first" if fp == 2 else ("second" if fp == 1 else "unknown")
    return {
        "battle": battle,
        "player": battle["player2"],
        "opponent": battle["player1"],
        "order_bucket": order_bucket,
    }


def _build_evolved_matchups(
    pokemon: dict[str, Any],
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    cid = int(pokemon["id"])
    by_opp: dict[int, dict[str, Any]] = {}
    for rec in records:
        opp = rec["opponent"]
        opp_id = int(opp.get("end_pokemon_id") or opp["pokemon_id"])
        opp_name = opp.get("end_pokemon") or opp["pokemon"]
        entry = by_opp.setdefault(
            opp_id,
            {
                "pokemon1": {
                    "id": cid,
                    "name": pokemon["name"],
                    "type1": pokemon.get("type1"),
                    "type2": pokemon.get("type2"),
                    "weaknesses": pokemon.get("weaknesses") or [],
                },
                "pokemon2": {
                    "id": opp_id,
                    "name": opp_name,
                    "type1": opp.get("type1"),
                    "type2": opp.get("type2"),
                    "weaknesses": opp.get("weaknesses") or [],
                },
                "battles": 0,
                "pokemon1_wins": 0,
                "pokemon2_wins": 0,
            },
        )
        entry["battles"] += 1
        if rec["player"]["result"] == "win":
            entry["pokemon1_wins"] += 1
        else:
            entry["pokemon2_wins"] += 1

    result = []
    for m in by_opp.values():
        b_cnt = m["battles"]
        result.append(
            {
                **m,
                "pokemon1_win_rate": round(m["pokemon1_wins"] / b_cnt * 100, 1) if b_cnt else 0,
                "pokemon2_win_rate": round(m["pokemon2_wins"] / b_cnt * 100, 1) if b_cnt else 0,
            }
        )
    result.sort(key=lambda x: (-x["battles"], x["pokemon2"]["id"]))
    return result


def compute_character_detail(
    pokemon: dict[str, Any],
    formatted_battles: list[dict[str, Any]],
    matchups: list[dict[str, Any]],
    usage_pokemon: list[dict[str, Any]],
    players_by_id: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    cid = int(pokemon["id"])
    char_battles = [
        b
        for b in formatted_battles
        if _side_matches_character(b["player1"], cid) or _side_matches_character(b["player2"], cid)
    ]
    records = [_extract_character_side(b, cid) for b in char_battles]

    wins = sum(1 for r in records if r["player"]["result"] == "win")
    usage_entry = next((u for u in usage_pokemon if int(u["pokemon_id"]) == cid), None)
    usage_count = int(usage_entry["usage_count"]) if usage_entry else len(records)

    char_matchups = [
        m
        for m in matchups
        if int(m["pokemon1"]["id"]) == cid or int(m["pokemon2"]["id"]) == cid
    ]
    if not char_matchups and records:
        char_matchups_sorted = _build_evolved_matchups(pokemon, records)
    else:
        char_matchups_sorted = sorted(char_matchups, key=lambda m: m["battles"], reverse=True)
    top_matchup = char_matchups_sorted[0] if char_matchups_sorted else None
    top_opponent = None
    if top_matchup is not None:
        opp = (
            top_matchup["pokemon2"]
            if int(top_matchup["pokemon1"]["id"]) == cid
            else top_matchup["pokemon1"]
        )
        top_opponent = {
            "id": opp["id"],
            "name": opp["name"],
            "battles": top_matchup["battles"],
        }

    order_stats = {
        "first": {"battles": 0, "wins": 0},
        "second": {"battles": 0, "wins": 0},
        "unknown": {"battles": 0, "wins": 0},
    }
    player_counts: dict[int, int] = {}
    for rec in records:
        bucket = order_stats[rec["order_bucket"]]
        bucket["battles"] += 1
        if rec["player"]["result"] == "win":
            bucket["wins"] += 1

        pid = rec["player"].get("id")
        if pid is not None and int(pid) in players_by_id:
            pid_int = int(pid)
            player_counts[pid_int] = player_counts.get(pid_int, 0) + 1

    player_usage = [
        {
            "id": pid,
            "name": players_by_id[pid]["name"],
            "count": count,
        }
        for pid, count in player_counts.items()
    ]

    recent_battles = sorted(char_battles, key=lambda b: int(b["id"]), reverse=True)[:8]

    return {
        "pokemon": {
            "id": cid,
            "name": pokemon["name"],
            "type1": pokemon.get("type1"),
            "type2": pokemon.get("type2"),
        },
        "usage_count": usage_count,
        "summary": {
            "battles": len(records),
            "wins": wins,
            "top_opponent": top_opponent,
        },
        "order": order_stats,
        "player_usage": player_usage,
        "matchups": char_matchups_sorted,
        "recent_battles": recent_battles,
    }
