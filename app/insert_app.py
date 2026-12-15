"""Local admin Flask app for registering and soft-deleting battle results (手順5).

Supports launching via:
  - ``python3 app/insert_app.py`` (from repository root)
  - ``cd app && python3 insert_app.py``
  - ``python3 -m app.insert_app``
"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
import uuid

from flask import Flask, abort, redirect, render_template, request, url_for

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.battle_matches import (  # noqa: E402
    is_battle_challenge_message,
    parse_tournament_games,
    tournament_name_from_message,
)
from app.battle_parser import parse_discord_message  # noqa: E402
from app.evolutions import (  # noqa: E402
    build_evolution_options_map,
    get_basic_pokemon_ids,
    resolve_start_and_end_pokemon,
    validate_battle_pokemon_pair,
)
from app.repository import (  # noqa: E402
    BattleRepository,
    ConflictError,
    DuplicateError,
    NotFoundError,
    get_repository,
)

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "app" / "templates"),
    static_folder=str(BASE_DIR / "docs" / "assets"),
    static_url_path="/static",
)

DB_PATH = BASE_DIR / "data" / "pokemon.db"
REPOSITORY: BattleRepository | None = None
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
EMOJI_ID_PATTERN = re.compile(r"<a?:[^:>]+:(\d+)>")


def get_repo() -> BattleRepository:
    if REPOSITORY is not None:
        return REPOSITORY
    return get_repository(db_path=DB_PATH)


def _load_emoji_id_maps() -> tuple[dict[int, str], dict[str, str]]:
    emoji_data = json.loads(
        (BASE_DIR / "docs" / "data" / "emoji.json").read_text(encoding="utf-8")
    )
    pokemon_emoji_ids = {
        item["id"]: EMOJI_ID_PATTERN.fullmatch(item["emoji"]).group(1)
        for item in emoji_data["pokemon"]
    }
    symbol_emoji_ids = {
        sym: EMOJI_ID_PATTERN.fullmatch(emoji_data["symbols"][sym]).group(1)
        for sym in ("first", "second", "win", "lose")
    }
    return pokemon_emoji_ids, symbol_emoji_ids


def _prepend_if_missing(selected: dict | None, items: list[dict]) -> list[dict]:
    if selected is not None and not any(m["id"] == selected["id"] for m in items):
        return [selected, *items]
    return items


def _parse_normal_battle_rows(form, all_pokemon_ids: set[int], evolutions: list[dict]) -> list[dict]:
    p1_pids = form.getlist("player1_pokemon_id")
    p2_pids = form.getlist("player2_pokemon_id")
    p1_end_pids = form.getlist("player1_end_pokemon_id")
    p2_end_pids = form.getlist("player2_end_pokemon_id")
    firsts = form.getlist("first_player")
    results = form.getlist("player1_result")
    btypes = form.getlist("battle_type")

    count = len(p1_pids)
    if (
        count == 0
        or count > 90
        or len(p2_pids) != count
        or len(firsts) != count
        or len(results) != count
        or len(btypes) != count
        or (p1_end_pids and len(p1_end_pids) != count)
        or (p2_end_pids and len(p2_end_pids) != count)
        or any(r not in ("win", "lose") for r in results)
        or any(f not in ("", "1", "2") for f in firsts)
        or any(bt not in ("normal", "challenge") for bt in btypes)
    ):
        abort(400)

    if not p1_end_pids:
        p1_end_pids = list(p1_pids)
    if not p2_end_pids:
        p2_end_pids = list(p2_pids)

    rows: list[dict] = []
    for p1_pid, p2_pid, p1_end, p2_end, fp, res, bt in zip(
        p1_pids, p2_pids, p1_end_pids, p2_end_pids, firsts, results, btypes
    ):
        try:
            p1_start_id, p1_end_id = validate_battle_pokemon_pair(
                int(p1_pid),
                int(p1_end) if p1_end else int(p1_pid),
                all_pokemon_ids,
                evolutions,
            )
            p2_start_id, p2_end_id = validate_battle_pokemon_pair(
                int(p2_pid),
                int(p2_end) if p2_end else int(p2_pid),
                all_pokemon_ids,
                evolutions,
            )
        except ValueError as err:
            abort(400, description=str(err))
        rows.append(
            {
                "player1_pokemon_id": p1_start_id,
                "player2_pokemon_id": p2_start_id,
                "player1_end_pokemon_id": p1_end_id,
                "player2_end_pokemon_id": p2_end_id,
                "first_player": int(fp) if fp else None,
                "player1_result": res,
                "battle_type": bt,
            }
        )
    return rows


def _parse_challenge_games_form(form, valid_pokemon_ids: set[int], evolutions: list[dict]) -> list[dict]:
    games: list[dict] = []
    encountered_empty = False
    for game_num in range(1, 4):
        p1 = form.get(f"player1_pokemon_id_{game_num}", "").strip()
        p2 = form.get(f"player2_pokemon_id_{game_num}", "").strip()
        p1_end_raw = form.get(f"player1_end_pokemon_id_{game_num}", "").strip()
        p2_end_raw = form.get(f"player2_end_pokemon_id_{game_num}", "").strip()
        res = form.get(f"player1_result_{game_num}", "").strip()
        fp = form.get(f"first_player_{game_num}", "").strip()
        values = (p1, p2, res)

        if not any(values):
            encountered_empty = True
            continue
        if encountered_empty or not all(values):
            abort(400, description="ゲームはGAME 1から順に、必要項目を入力してください。")
        if res not in ("win", "lose") or fp not in ("", "1", "2"):
            abort(400)
        try:
            p1_id, p2_id = int(p1), int(p2)
            p1_end_id = int(p1_end_raw) if p1_end_raw else p1_id
            p2_end_id = int(p2_end_raw) if p2_end_raw else p2_id
        except ValueError:
            abort(400)
        try:
            p1_id, p1_end_id = validate_battle_pokemon_pair(
                p1_id, p1_end_id, valid_pokemon_ids, evolutions
            )
            p2_id, p2_end_id = validate_battle_pokemon_pair(
                p2_id, p2_end_id, valid_pokemon_ids, evolutions
            )
        except ValueError as err:
            abort(400, description=str(err))
        games.append(
            {
                "player1_pokemon_id": p1_id,
                "player2_pokemon_id": p2_id,
                "player1_end_pokemon_id": p1_end_id,
                "player2_end_pokemon_id": p2_end_id,
                "player1_result": res,
                "first_player": int(fp) if fp else None,
            }
        )
    if not games:
        abort(400, description="少なくとも1ゲームを入力してください。")
    return games


@app.before_request
def verify_local_origin() -> None:
    if request.method != "POST":
        return
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).hostname not in ALLOWED_LOCAL_HOSTS:
        abort(403, description="許可されていない送信元（Origin）からのリクエストです。")


@app.context_processor
def inject_connection_info() -> dict:
    repo = get_repo()
    return {
        "repo_backend_name": repo.backend_name,
        "repo_backend_label": repo.backend_label,
        "repo_is_dynamodb": repo.backend_name == "dynamodb",
    }


@app.route("/message", methods=["GET", "POST"])
def message():
    repo = get_repo()
    seasons = repo.list_seasons()

    if request.method == "POST":
        discord_message_id = request.form.get("discord_message_id", "").strip()
        season_id = request.form.get("season_id", type=int)
        battle_date = request.form.get("battle_date", "").strip()
        raw_content = request.form.get("raw_content", "")

        if not discord_message_id or season_id is None:
            abort(400, description="必須項目を入力してください。")
        try:
            message_id = repo.create_message(
                discord_message_id=discord_message_id,
                season_id=season_id,
                battle_date=battle_date,
                raw_content=raw_content,
            )
        except DuplicateError as error:
            abort(409, description=str(error))
        except ValueError as error:
            abort(400, description=str(error))

        return redirect(url_for("battle", message_id=message_id))

    return render_template("message_form.html", seasons=seasons)


@app.route("/battle", methods=["GET", "POST"])
def battle():
    repo = get_repo()
    pokemon = repo.list_pokemon()
    evolutions = repo.list_evolutions()
    all_pokemon_ids = {int(p["id"]) for p in pokemon}
    basic_ids = get_basic_pokemon_ids(all_pokemon_ids, evolutions)
    basic_pokemon = [p for p in pokemon if int(p["id"]) in basic_ids]
    evolution_options = build_evolution_options_map(all_pokemon_ids, evolutions)
    pokemon_emoji_ids, battle_symbol_emoji_ids = _load_emoji_id_maps()
    players = repo.list_players(order="id")

    if request.method == "POST":
        if request.form.get("action") == "load_message":
            message_id = request.form.get("battle_message_id", type=int)
            if message_id is None or repo.get_message(message_id) is None:
                abort(400)
            return redirect(url_for("battle", message_id=message_id))

        battle_message_id = request.form.get("battle_message_id", type=int)
        if battle_message_id is None:
            abort(400)
        p1_raw = request.form.get("player1_id", "").strip()
        p2_raw = request.form.get("player2_id", "").strip()
        rows = _parse_normal_battle_rows(request.form, all_pokemon_ids, evolutions)

        try:
            created_ids = repo.create_battles(
                message_id=battle_message_id,
                player1_id=int(p1_raw) if p1_raw else None,
                player2_id=int(p2_raw) if p2_raw else None,
                rows=rows,
                request_id=request.form.get("request_id", "").strip() or None,
            )
        except (NotFoundError, ValueError) as error:
            abort(400, description=str(error))
        except ConflictError as error:
            abort(409, description=str(error))

        return redirect(url_for("index", registered=",".join(str(bid) for bid in created_ids)))

    selected_message_id = request.args.get("message_id", type=int)
    selected_message = repo.get_message(selected_message_id) if selected_message_id is not None else None
    messages = _prepend_if_missing(selected_message, repo.list_messages())

    initial_battles = []
    parsed_battle_count = 0
    if selected_message is not None:
        raw_content = selected_message["raw_content"] or ""
        parsed_battles = parse_discord_message(raw_content)
        parsed_battle_count = len(parsed_battles)
        first_line = next((line.strip() for line in raw_content.splitlines() if line.strip()), "")
        player_names = re.split(r"\s*(?:vs|ｖｓ)\s*", first_line, maxsplit=1, flags=re.IGNORECASE)
        players_by_name = {pl["name"].casefold(): pl["id"] for pl in players}
        p1_id = players_by_name.get(player_names[0].casefold()) if len(player_names) == 2 else None
        p2_id = players_by_name.get(player_names[1].casefold()) if len(player_names) == 2 else None
        section_headers = [
            (m.start(), "challenge" if re.search(r"バト(?:ル)?チャレ(?:ンジ)?", m.group(1)) else "normal")
            for m in re.finditer(
                r"(?im)^[ \t]*(?:【\s*)?(バト(?:ル)?チャレ(?:ンジ)?|通常対戦|交流会)(?:\s*】)?[ \t]*$",
                raw_content,
            )
        ]
        if section_headers:
            # Determine each battle's section by scanning line-by-line emoji positions
            from app.battle_parser import _extract_battle_entries
            entry_positions = [pos for _, pos in _extract_battle_entries(raw_content)]
        else:
            entry_positions = []

        initial_battles = []
        for idx, b in enumerate(parsed_battles):
            p1_start, p1_end = resolve_start_and_end_pokemon(b.get("player1_pokemon_id"), evolutions)
            p2_start, p2_end = resolve_start_and_end_pokemon(b.get("player2_pokemon_id"), evolutions)
            battle_type = b.get("battle_type", "normal")
            if section_headers and idx < len(entry_positions):
                pos = entry_positions[idx]
                active_type = None
                for h_pos, h_type in section_headers:
                    if h_pos <= pos:
                        active_type = h_type
                    else:
                        break
                if active_type is not None:
                    battle_type = active_type
            initial_battles.append({
                **b,
                "battle_type": battle_type,
                "player1_pokemon_id": p1_start,
                "player1_end_pokemon_id": p1_end,
                "player2_pokemon_id": p2_start,
                "player2_end_pokemon_id": p2_end,
                "player1_id": p1_id,
                "player2_id": p2_id,
            })

    if not initial_battles:
        initial_battles = [{
            "player1_pokemon_id": None,
            "player2_pokemon_id": None,
            "first_player": None,
            "player1_result": None,
            "battle_type": "normal",
            "player1_id": None,
            "player2_id": None,
        }]

    return render_template(
        "battle_form.html",
        pokemon=pokemon,
        basic_pokemon=basic_pokemon,
        evolution_options=evolution_options,
        pokemon_emoji_ids=pokemon_emoji_ids,
        battle_symbol_emoji_ids=battle_symbol_emoji_ids,
        messages=messages,
        players=players,
        selected_message_id=selected_message_id,
        initial_battles=initial_battles,
        parsed_battle_count=parsed_battle_count,
        selected_message=selected_message,
        request_id=str(uuid.uuid4()),
    )


@app.route("/battle-challenge", methods=["GET", "POST"])
def battle_challenge():
    repo = get_repo()
    seasons = repo.list_seasons()
    pokemon = repo.list_pokemon()
    evolutions = repo.list_evolutions()
    all_pokemon_ids = {int(p["id"]) for p in pokemon}
    basic_ids = get_basic_pokemon_ids(all_pokemon_ids, evolutions)
    basic_pokemon = [p for p in pokemon if int(p["id"]) in basic_ids]
    evolution_options = build_evolution_options_map(all_pokemon_ids, evolutions)
    players = repo.list_players(order="name")

    selected_message_id = request.values.get("message_id", type=int)
    selected_message = repo.get_message(selected_message_id) if selected_message_id is not None else None
    if selected_message is not None and not is_battle_challenge_message(selected_message.get("raw_content")):
        selected_message = None
    messages = _prepend_if_missing(selected_message, repo.list_messages(challenge_only=True))

    if request.method == "POST":
        if selected_message is None:
            abort(400)
        raw_content = selected_message["raw_content"] or ""
        if not is_battle_challenge_message(raw_content):
            abort(400, description="バトルチャレンジを示す語句がメッセージにありません。")
        if selected_message.get("match_id") is not None:
            abort(409, description="このメッセージの大会対戦は登録済みです。")

        season_id = request.form.get("season_id", type=int)
        match_date = request.form.get("match_date", "").strip()
        try:
            date.fromisoformat(match_date)
        except ValueError:
            abort(400, description="対戦日を入力してください。")
        if not any(s["id"] == season_id for s in seasons):
            abort(400, description="シーズンを選択してください。")

        player_id = request.form.get("player_id", type=int)
        if player_id is None or not any(pl["id"] == player_id for pl in players):
            abort(400, description="プレイヤー別の戦績に表示するため、投稿者を選択してください。")

        games = _parse_challenge_games_form(request.form, all_pokemon_ids, evolutions)
        try:
            match_id = repo.create_battle_match(
                battle_message_id=selected_message_id,
                season_id=season_id,
                tournament_name=request.form.get("tournament_name", "").strip() or None,
                opponent=request.form.get("opponent", "").strip() or None,
                match_date=match_date,
                player_id=player_id,
                games=games,
            )
        except (DuplicateError, ConflictError) as error:
            abort(409, description=str(error))
        except (NotFoundError, ValueError) as error:
            abort(400, description=str(error))
        except RuntimeError as error:
            abort(503, description=str(error))

        return redirect(url_for("battle_challenge", message_id=selected_message_id, registered=match_id))

    parsed_games = parse_tournament_games(selected_message["raw_content"] or "") if selected_message else []
    initial_games = []
    for g in parsed_games[:3]:
        p1_start, p1_end = resolve_start_and_end_pokemon(g.get("player1_pokemon_id"), evolutions)
        p2_start, p2_end = resolve_start_and_end_pokemon(g.get("player2_pokemon_id"), evolutions)
        initial_games.append({
            **g,
            "player1_pokemon_id": p1_start,
            "player1_end_pokemon_id": p1_end,
            "player2_pokemon_id": p2_start,
            "player2_end_pokemon_id": p2_end,
        })
    while len(initial_games) < 3:
        initial_games.append({
            "player1_pokemon_id": None,
            "player1_end_pokemon_id": None,
            "player2_pokemon_id": None,
            "player2_end_pokemon_id": None,
            "player1_result": None,
            "first_player": None,
        })

    existing_match = (
        {"match_id": selected_message["match_id"]}
        if selected_message is not None and selected_message.get("match_id") is not None
        else None
    )
    return render_template(
        "battle_challenge_form.html",
        messages=messages,
        seasons=seasons,
        pokemon=pokemon,
        basic_pokemon=basic_pokemon,
        evolution_options=evolution_options,
        players=players,
        selected_message=selected_message,
        selected_message_id=selected_message_id,
        initial_games=initial_games,
        initial_game_count=len(parsed_games),
        tournament_name=tournament_name_from_message(selected_message["raw_content"] if selected_message else ""),
        registered_match_id=request.args.get("registered", type=int),
        existing_match=existing_match,
    )


@app.route("/player", methods=["GET", "POST"])
def player():
    repo = get_repo()

    if request.method == "POST":
        action = request.form.get("action", "create_player")
        discord_user_id = request.form.get("discord_user_id", "").strip()
        try:
            if action == "link_discord":
                target_player_id = request.form.get("player_id", type=int)
                if target_player_id is None or not discord_user_id:
                    abort(400, description="対象プレイヤーとDiscord User IDを入力してください。")
                repo.link_discord_account(
                    player_id=target_player_id,
                    discord_user_id=discord_user_id,
                    label=request.form.get("label", "").strip() or None,
                )
            else:
                name = request.form.get("name", "").strip()
                if not discord_user_id or not name:
                    abort(400, description="Discord User IDと名前を入力してください。")
                repo.create_player(discord_user_id=discord_user_id, name=name)
        except DuplicateError as error:
            abort(409, description=str(error))
        except (NotFoundError, ValueError, NotImplementedError) as error:
            abort(400, description=str(error))
        return redirect(url_for("player"))

    return render_template("player_form.html", players=repo.list_players(order="id", include_accounts=True))


def _handle_delete_post(delete_fn, target_id: int):
    reason = request.form.get("reason", "").strip()
    if not reason:
        abort(400, description="削除理由を入力してください。")
    try:
        delete_fn(target_id, reason)
    except NotFoundError as error:
        abort(404, description=str(error))
    except ConflictError as error:
        abort(409, description=str(error))
    except ValueError as error:
        abort(400, description=str(error))
    return redirect(url_for("index"))


@app.route("/battle/<int:battle_id>/delete", methods=["GET", "POST"])
def delete_battle_route(battle_id: int):
    repo = get_repo()
    target = repo.get_battle(battle_id)
    if target is None:
        abort(404, description="指定された対戦が見つかりません。")
    if target.get("match_id") is not None:
        return redirect(url_for("delete_match_route", match_id=target["match_id"]))
    if request.method == "POST":
        return _handle_delete_post(repo.delete_battle, battle_id)
    return render_template("confirm_delete.html", kind="battle", target=target)


@app.route("/match/<int:match_id>/delete", methods=["GET", "POST"])
def delete_match_route(match_id: int):
    repo = get_repo()
    target = repo.get_match(match_id)
    if target is None:
        abort(404, description="指定された大会対戦が見つかりません。")
    if request.method == "POST":
        return _handle_delete_post(repo.delete_match, match_id)
    return render_template("confirm_delete.html", kind="match", target=target)


@app.route("/")
def index():
    repo = get_repo()
    registered_raw = request.args.get("registered", "")
    include_ids = [int(p) for p in registered_raw.split(",") if p.strip().isdigit()]
    return render_template(
        "insert_index.html",
        battles=repo.list_recent_battles(limit=50, include_ids=include_ids or None),
        latest_message=repo.get_latest_message(),
    )


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=os.environ.get("PLAKORO_DEBUG") == "1",
    )
