"""List builders: battles, battle_matches, battle_trend, players, recent_feed (手順6 §3・§4)."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..battle_matches import calculate_series_result
from .cells import is_battle_deleted
from .stats import parse_weaknesses

JST = timezone(timedelta(hours=9))


def today_jst() -> date:
    return datetime.now(JST).date()


def _ascii_lower(text: str) -> str:
    """Reproduce SQLite's built-in COLLATE NOCASE (ASCII A-Z folding only)."""
    return "".join(chr(ord(ch) + 32) if "A" <= ch <= "Z" else ch for ch in text)


def _format_battle_side(
    player_id: Any,
    player_name: str | None,
    pokemon_id: int,
    pokemon_by_id: dict[int, dict],
    result: str,
) -> dict[str, Any]:
    poke = pokemon_by_id[pokemon_id]
    return {
        "id": int(player_id) if player_id is not None else None,
        "name": player_name,
        "pokemon_id": pokemon_id,
        "pokemon": poke["name"],
        "type1": poke.get("type1"),
        "type2": poke.get("type2"),
        "weaknesses": parse_weaknesses(poke.get("weaknesses")),
        "result": result,
    }


def _resolve_player_name(
    player_id: Any,
    players_by_id: dict[int, dict],
    fallback: str | None = None,
) -> str | None:
    if player_id is not None and int(player_id) in players_by_id:
        return players_by_id[int(player_id)]["name"]
    return fallback


def build_battles_json(
    battles: list[dict],
    matches_by_id: dict[int, dict],
    pokemon_by_id: dict[int, dict],
    players_by_id: dict[int, dict],
    allowed_pokemon_ids: set[int] | tuple[int, ...] | list[int],
) -> dict[str, list[dict[str, Any]]]:
    allowed = set(int(x) for x in allowed_pokemon_ids)
    filtered = [
        b
        for b in battles
        if not is_battle_deleted(b)
        and int(b["player1_pokemon_id"]) in allowed
        and int(b["player2_pokemon_id"]) in allowed
        and int(b["player1_pokemon_id"]) in pokemon_by_id
        and int(b["player2_pokemon_id"]) in pokemon_by_id
    ]
    filtered.sort(
        key=lambda b: (int(b["battle_message_id"]), int(b["battle_number"]), int(b["id"]))
    )

    output: list[dict[str, Any]] = []
    for row in filtered:
        match_id = row.get("match_id")
        match_row = matches_by_id.get(int(match_id)) if match_id is not None else None
        p1_name = _resolve_player_name(row.get("player1_id"), players_by_id)
        p2_name = _resolve_player_name(
            row.get("player2_id"),
            players_by_id,
            fallback=match_row.get("opponent") if match_row is not None else None,
        )

        p1_side = _format_battle_side(
            row.get("player1_id"),
            p1_name,
            int(row["player1_pokemon_id"]),
            pokemon_by_id,
            row["player1_result"],
        )
        p1_end_id = row.get("player1_end_pokemon_id")
        if p1_end_id is not None and int(p1_end_id) != int(row["player1_pokemon_id"]) and int(p1_end_id) in pokemon_by_id:
            p1_side["end_pokemon_id"] = int(p1_end_id)
            p1_side["end_pokemon"] = pokemon_by_id[int(p1_end_id)]["name"]

        p2_side = _format_battle_side(
            row.get("player2_id"),
            p2_name,
            int(row["player2_pokemon_id"]),
            pokemon_by_id,
            row["player2_result"],
        )
        p2_end_id = row.get("player2_end_pokemon_id")
        if p2_end_id is not None and int(p2_end_id) != int(row["player2_pokemon_id"]) and int(p2_end_id) in pokemon_by_id:
            p2_side["end_pokemon_id"] = int(p2_end_id)
            p2_side["end_pokemon"] = pokemon_by_id[int(p2_end_id)]["name"]

        entry: dict[str, Any] = {
            "id": int(row["id"]),
            "battle_message_id": int(row["battle_message_id"]),
            "battle_number": int(row["battle_number"]),
            "player1": p1_side,
            "player2": p2_side,
            "first_player": int(row["first_player"]) if row.get("first_player") is not None else None,
            "battle_type": row.get("battle_type") or "normal",
            "season_id": int(row["season_id"]),
        }
        if match_id is not None and match_row is not None:
            entry.update(
                {
                    "match_id": int(match_id),
                    "game_number": int(row["game_number"]) if row.get("game_number") is not None else None,
                    "tournament_name": match_row.get("tournament_name"),
                    "match_opponent": match_row.get("opponent"),
                    "match_result": match_row.get("match_result"),
                    "player_score": int(match_row["player_score"]),
                    "opponent_score": int(match_row["opponent_score"]),
                }
            )
        output.append(entry)

    return {"battles": output}


def build_battle_matches_json(
    matches: list[dict],
    battles: list[dict],
    pokemon_by_id: dict[int, dict],
    players_by_id: dict[int, dict],
) -> dict[str, list[dict[str, Any]]]:
    active_matches = sorted(
        (m for m in matches if not is_battle_deleted(m)),
        key=lambda m: (m.get("match_date") or "", int(m["match_id"])),
        reverse=True,
    )
    match_map = {int(m["match_id"]): m for m in active_matches}

    game_rows = sorted(
        (
            b
            for b in battles
            if not is_battle_deleted(b)
            and b.get("match_id") is not None
            and int(b["match_id"]) in match_map
            and int(b["player1_pokemon_id"]) in pokemon_by_id
            and int(b["player2_pokemon_id"]) in pokemon_by_id
        ),
        key=lambda b: (int(b["match_id"]), int(b.get("game_number") or 0), int(b["id"])),
    )

    games_by_match: dict[int, list[dict[str, Any]]] = {}
    for row in game_rows:
        mid = int(row["match_id"])
        mrow = match_map[mid]
        p1_name = _resolve_player_name(row.get("player1_id"), players_by_id)
        p2_name = _resolve_player_name(
            row.get("player2_id"), players_by_id, fallback=mrow.get("opponent")
        )
        games_by_match.setdefault(mid, []).append(
            {
                "id": int(row["id"]),
                "battle_message_id": int(row["battle_message_id"]),
                "battle_number": int(row["battle_number"]),
                "game_number": int(row["game_number"]),
                "battle_type": "challenge",
                "match_id": mid,
                "season_id": int(mrow["season_id"]),
                "player1": _format_battle_side(
                    row.get("player1_id"),
                    p1_name,
                    int(row["player1_pokemon_id"]),
                    pokemon_by_id,
                    row["player1_result"],
                ),
                "player2": _format_battle_side(
                    row.get("player2_id"),
                    p2_name,
                    int(row["player2_pokemon_id"]),
                    pokemon_by_id,
                    row["player2_result"],
                ),
                "first_player": int(row["first_player"]) if row.get("first_player") is not None else None,
            }
        )

    output_matches: list[dict[str, Any]] = []
    for mrow in active_matches:
        mid = int(mrow["match_id"])
        games = games_by_match.get(mid, [])
        result, player_score, opponent_score = calculate_series_result(
            [g["player1"]["result"] for g in games]
        )
        pid = mrow.get("player_id")
        output_matches.append(
            {
                "match_id": mid,
                "match_type": mrow["match_type"],
                "tournament_name": mrow.get("tournament_name"),
                "opponent": mrow.get("opponent"),
                "match_date": mrow.get("match_date"),
                "match_result": result,
                "player_score": player_score,
                "opponent_score": opponent_score,
                "season_id": int(mrow["season_id"]),
                "player": {
                    "id": int(pid) if pid is not None else None,
                    "name": _resolve_player_name(pid, players_by_id),
                },
                "battle_message_id": int(mrow["battle_message_id"]),
                "games": games,
            }
        )

    # Include standalone battle_type='challenge' rows (match_id IS NULL), e.g. 2-game series
    standalone_rows = sorted(
        (
            b
            for b in battles
            if not is_battle_deleted(b)
            and b.get("match_id") is None
            and b.get("battle_type") == "challenge"
            and int(b["player1_pokemon_id"]) in pokemon_by_id
            and int(b["player2_pokemon_id"]) in pokemon_by_id
        ),
        key=lambda b: (int(b["battle_message_id"]), int(b["battle_number"]), int(b["id"])),
    )
    standalone_by_msg: dict[int, list[dict[str, Any]]] = {}
    for row in standalone_rows:
        standalone_by_msg.setdefault(int(row["battle_message_id"]), []).append(row)

    for msg_id, s_rows in standalone_by_msg.items():
        s_games: list[dict[str, Any]] = []
        for g_idx, row in enumerate(s_rows, start=1):
            p1_name = _resolve_player_name(row.get("player1_id"), players_by_id)
            p2_name = _resolve_player_name(row.get("player2_id"), players_by_id)
            p1_side = _format_battle_side(
                row.get("player1_id"), p1_name, int(row["player1_pokemon_id"]), pokemon_by_id, row["player1_result"]
            )
            p1_end = row.get("player1_end_pokemon_id")
            if p1_end is not None and int(p1_end) != int(row["player1_pokemon_id"]) and int(p1_end) in pokemon_by_id:
                p1_side["end_pokemon_id"] = int(p1_end)
                p1_side["end_pokemon"] = pokemon_by_id[int(p1_end)]["name"]
            p2_side = _format_battle_side(
                row.get("player2_id"), p2_name, int(row["player2_pokemon_id"]), pokemon_by_id, row["player2_result"]
            )
            p2_end = row.get("player2_end_pokemon_id")
            if p2_end is not None and int(p2_end) != int(row["player2_pokemon_id"]) and int(p2_end) in pokemon_by_id:
                p2_side["end_pokemon_id"] = int(p2_end)
                p2_side["end_pokemon"] = pokemon_by_id[int(p2_end)]["name"]
            s_games.append({
                "id": int(row["id"]),
                "battle_message_id": msg_id,
                "battle_number": int(row["battle_number"]),
                "game_number": g_idx,
                "battle_type": "challenge",
                "match_id": -msg_id,
                "season_id": int(row["season_id"]),
                "player1": p1_side,
                "player2": p2_side,
                "first_player": int(row["first_player"]) if row.get("first_player") is not None else None,
            })
        result, player_score, opponent_score = calculate_series_result(
            [g["player1"]["result"] for g in s_games]
        )
        first_row = s_rows[0]
        pid = first_row.get("player1_id")
        output_matches.append({
            "match_id": -msg_id,
            "match_type": "battle_challenge",
            "tournament_name": "バトルチャレンジ",
            "opponent": _resolve_player_name(first_row.get("player2_id"), players_by_id),
            "match_date": first_row.get("battle_date") or "",
            "match_result": result,
            "player_score": player_score,
            "opponent_score": opponent_score,
            "season_id": int(first_row["season_id"]),
            "player": {
                "id": int(pid) if pid is not None else None,
                "name": _resolve_player_name(pid, players_by_id),
            },
            "battle_message_id": msg_id,
            "games": s_games,
        })

    output_matches.sort(key=lambda m: (m.get("match_date") or "", int(m["battle_message_id"])), reverse=True)
    return {"matches": output_matches}


def build_battle_trend_json(
    battles: list[dict],
    allowed_pokemon_ids: set[int] | tuple[int, ...] | list[int],
    today: date | None = None,
) -> dict[str, list[dict[str, Any]]]:
    allowed = set(int(x) for x in allowed_pokemon_ids)
    ref_today = today or today_jst()
    start_date = ref_today - timedelta(days=13)
    start_iso, end_iso = start_date.isoformat(), ref_today.isoformat()

    counts: Counter[str] = Counter()
    for row in battles:
        if is_battle_deleted(row):
            continue
        if int(row["player1_pokemon_id"]) not in allowed or int(row["player2_pokemon_id"]) not in allowed:
            continue
        bdate = (row.get("battle_date") or "").strip()
        if bdate and start_iso <= bdate <= end_iso:
            counts[bdate] += 1

    days = [
        {
            "date": (d_iso := (start_date + timedelta(days=offset)).isoformat()),
            "battle_count": counts.get(d_iso, 0),
        }
        for offset in range(14)
    ]
    return {"days": days}


def build_players_json(players: list[dict]) -> dict[str, list[dict[str, Any]]]:
    sorted_players = sorted(players, key=lambda p: (_ascii_lower(p["name"]), int(p["id"])))
    return {"players": [{"id": int(p["id"]), "name": p["name"]} for p in sorted_players]}


def build_recent_feed(
    formatted_battles: list[dict[str, Any]],
    formatted_matches: list[dict[str, Any]],
    *,
    battle_filter: str = "all",
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Merge recent battles and BO3 matches in recent_battles.js order (G4)."""
    normal_entries = [
        {
            "kind": "normal",
            "sort_id": int(b["battle_message_id"]),
            "item_id": int(b["battle_number"]),
            "battle": b,
        }
        for b in formatted_battles
        if b.get("match_id") is None and b.get("battle_type") != "challenge"
    ]
    challenge_entries = [
        {
            "kind": "challenge",
            "sort_id": int(m["battle_message_id"]),
            "item_id": int(m["match_id"]),
            "match": m,
        }
        for m in formatted_matches
    ]
    if battle_filter == "normal":
        entries = normal_entries
    elif battle_filter == "challenge":
        entries = challenge_entries
    else:
        entries = [*normal_entries, *challenge_entries]

    entries.sort(key=lambda e: (e["sort_id"], e["item_id"]), reverse=True)
    return entries[:limit]
