import sqlite3
from datetime import datetime, timezone

if __package__:
    from .battle_parser import BATTLE_CHALLENGE_PATTERN, parse_discord_message
else:
    from battle_parser import BATTLE_CHALLENGE_PATTERN, parse_discord_message


def is_battle_challenge_message(content: str | None) -> bool:
    return bool(content and BATTLE_CHALLENGE_PATTERN.search(content))


def tournament_name_from_message(content: str | None) -> str:
    if not content:
        return ""
    for line in content.splitlines():
        stripped = line.strip()
        if BATTLE_CHALLENGE_PATTERN.search(stripped):
            return stripped
    return ""


def parse_tournament_games(content: str) -> list[dict]:
    if not is_battle_challenge_message(content):
        return []

    # If the message has a dedicated battle-challenge section header (e.g. "バトチャレ")
    # mixed with earlier casual games (e.g. "交流会"), prefer the games under the
    # battle-challenge header so BO3 prefill picks the right games.
    lines = content.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped and BATTLE_CHALLENGE_PATTERN.search(stripped) and "<:" not in stripped:
            section_text = "\n".join(lines[idx:])
            section_games = parse_discord_message(section_text)
            if section_games:
                return section_games
    return parse_discord_message(content)


def calculate_series_result(results: list[str]) -> tuple[str | None, int, int]:
    player_wins = results.count("win")
    opponent_wins = results.count("lose")
    if player_wins >= 2:
        return "win", player_wins, opponent_wins
    if opponent_wins >= 2:
        return "lose", player_wins, opponent_wins
    return None, player_wins, opponent_wins


def prepare_battle_match(games: list[dict]) -> dict:
    """Validate BO3 games and compute series result/scores without touching SQL."""
    if not 1 <= len(games) <= 3:
        raise ValueError("A Battle Challenge series must contain 1 to 3 games.")

    normalized_games: list[dict] = []
    for game in games:
        result = game.get("player1_result")
        if result not in ("win", "lose"):
            raise ValueError("Each game result must be 'win' or 'lose'.")
        first_player = game.get("first_player")
        if first_player == "":
            first_player = None
        if first_player is not None:
            first_player = int(first_player)
            if first_player not in (1, 2):
                raise ValueError("first_player must be 1, 2, or None.")
        p1_start = int(game["player1_pokemon_id"])
        p2_start = int(game["player2_pokemon_id"])
        p1_end_raw = game.get("player1_end_pokemon_id")
        p2_end_raw = game.get("player2_end_pokemon_id")
        p1_end = int(p1_end_raw) if p1_end_raw not in (None, "") else p1_start
        p2_end = int(p2_end_raw) if p2_end_raw not in (None, "") else p2_start
        normalized_games.append({
            "player1_pokemon_id": p1_start,
            "player2_pokemon_id": p2_start,
            "player1_end_pokemon_id": p1_end,
            "player2_end_pokemon_id": p2_end,
            "player1_result": result,
            "player2_result": {"win": "lose", "lose": "win"}[result],
            "first_player": first_player,
        })

    results = [game["player1_result"] for game in normalized_games]
    match_result, player_score, opponent_score = calculate_series_result(results)

    return {
        "match_result": match_result,
        "player_score": player_score,
        "opponent_score": opponent_score,
        "games": normalized_games,
    }


def save_battle_challenge_message(
    db_path: str,
    message_id: int | str,
    content: str,
    created_at: str | None = None,
) -> int | None:
    created_at = created_at or datetime.now(timezone.utc).isoformat()
    message_date = created_at[:10]
    with sqlite3.connect(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM battle_messages WHERE discord_message_id = ?",
            (str(message_id),),
        ).fetchone()
        if existing:
            return None
        cursor = conn.execute("""
            INSERT INTO battle_messages (
                discord_message_id, battle_date, raw_content, created_at
            )
            VALUES (?, ?, ?, ?)
        """, (str(message_id), message_date, content, created_at))
        return cursor.lastrowid


def create_battle_match(
    conn: sqlite3.Connection,
    *,
    battle_message_id: int,
    season_id: int,
    tournament_name: str | None,
    opponent: str | None,
    match_date: str,
    player_id: int | None,
    games: list[dict],
) -> int:
    prepared = prepare_battle_match(games)
    match_result = prepared["match_result"]
    player_score = prepared["player_score"]
    opponent_score = prepared["opponent_score"]
    normalized_games = prepared["games"]

    cursor = conn.execute("""
        INSERT INTO battle_matches (
            match_type, tournament_name, opponent, match_date, match_result,
            player_score, opponent_score, season_id, player_id,
            battle_message_id, created_at
        )
        VALUES ('battle_challenge', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        tournament_name or None,
        opponent or None,
        match_date,
        match_result,
        player_score,
        opponent_score,
        season_id,
        player_id,
        battle_message_id,
        datetime.now(timezone.utc).isoformat(),
    ))
    match_id = cursor.lastrowid

    next_battle_number = conn.execute("""
        SELECT COALESCE(MAX(battle_number), 0) + 1
        FROM battles
        WHERE battle_message_id = ?
    """, (battle_message_id,)).fetchone()[0]

    battle_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(battles)").fetchall()
    }
    has_end_cols = {
        "player1_end_pokemon_id",
        "player2_end_pokemon_id",
    }.issubset(battle_cols)

    for game_number, game in enumerate(normalized_games, start=1):
        if has_end_cols:
            conn.execute("""
                INSERT INTO battles (
                    battle_message_id, battle_number, player1_id, player2_id,
                    player1_pokemon_id, player2_pokemon_id,
                    player1_end_pokemon_id, player2_end_pokemon_id,
                    first_player, player1_result, player2_result,
                    battle_type, match_id, game_number
                )
                VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, 'challenge', ?, ?)
            """, (
                battle_message_id,
                next_battle_number + game_number - 1,
                player_id,
                game["player1_pokemon_id"],
                game["player2_pokemon_id"],
                game["player1_end_pokemon_id"],
                game["player2_end_pokemon_id"],
                game["first_player"],
                game["player1_result"],
                game["player2_result"],
                match_id,
                game_number,
            ))
        else:
            conn.execute("""
                INSERT INTO battles (
                    battle_message_id, battle_number, player1_id, player2_id,
                    player1_pokemon_id, player2_pokemon_id, first_player,
                    player1_result, player2_result, battle_type, match_id, game_number
                )
                VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, 'challenge', ?, ?)
            """, (
                battle_message_id,
                next_battle_number + game_number - 1,
                player_id,
                game["player1_pokemon_id"],
                game["player2_pokemon_id"],
                game["first_player"],
                game["player1_result"],
                game["player2_result"],
                match_id,
                game_number,
            ))

    return match_id
