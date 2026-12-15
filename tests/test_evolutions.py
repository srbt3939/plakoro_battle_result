"""Tests for evolution master, validation, migration, aggregation, and admin forms."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import insert_app
from app.aggregation import compute_evolution_stats, compute_evolution_transitions
from app.evolutions import (
    DEFAULT_EVOLUTION_EDGES,
    EvolutionValidationError,
    build_evolution_options_map,
    get_basic_pokemon_ids,
    get_reachable_end_pokemon_ids,
    validate_battle_pokemon_pair,
)
from scripts import output_result
from scripts.migrate_evolutions import migrate_evolutions


def _create_sample_db(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE seasons (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT,
                description TEXT
            );
            CREATE TABLE pokemon (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                emoji_id TEXT UNIQUE,
                type1 TEXT,
                type2 TEXT,
                weaknesses TEXT
            );
            CREATE TABLE players (
                id INTEGER PRIMARY KEY,
                discord_user_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT
            );
            CREATE TABLE battle_messages (
                id INTEGER PRIMARY KEY,
                discord_message_id TEXT NOT NULL UNIQUE,
                battle_date TEXT,
                raw_content TEXT,
                created_at TEXT NOT NULL,
                season_id INTEGER
            );
            CREATE TABLE battle_matches (
                match_id INTEGER PRIMARY KEY,
                match_type TEXT NOT NULL DEFAULT 'battle_challenge',
                tournament_name TEXT,
                opponent TEXT,
                match_date TEXT NOT NULL,
                match_result TEXT,
                player_score INTEGER NOT NULL DEFAULT 0,
                opponent_score INTEGER NOT NULL DEFAULT 0,
                season_id INTEGER NOT NULL,
                player_id INTEGER,
                battle_message_id INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE battles (
                id INTEGER PRIMARY KEY,
                battle_message_id INTEGER,
                battle_number INTEGER NOT NULL,
                player1_id INTEGER,
                player2_id INTEGER,
                player1_pokemon_id INTEGER NOT NULL,
                player2_pokemon_id INTEGER NOT NULL,
                first_player INTEGER,
                player1_result TEXT NOT NULL,
                player2_result TEXT NOT NULL,
                battle_type TEXT NOT NULL DEFAULT 'normal',
                match_id INTEGER,
                game_number INTEGER
            );
            """
        )
        conn.execute(
            "INSERT INTO seasons (id, name, start_date) VALUES (4, 'season4', '2026-12-05')"
        )
        conn.executemany(
            "INSERT INTO pokemon (id, name, type1, weaknesses) VALUES (?, ?, ?, ?)",
            [
                (1, "フシギダネ", "くさ", '["ほのお"]'),
                (2, "ヒトカゲ", "ほのお", '["みず"]'),
                (3, "ゼニガメ", "みず", '["かみなり"]'),
                (4, "ピカチュウ", "かみなり", '["とう"]'),
                (24, "フシギソウ", "くさ", '["ほのお"]'),
                (25, "フシギバナ", "くさ", '["ほのお"]'),
                (26, "リザード", "ほのお", '["みず"]'),
                (27, "リザードン", "ほのお", '["みず"]'),
                (28, "カメール", "みず", '["かみなり"]'),
                (29, "カメックス", "みず", '["かみなり"]'),
            ],
        )
        conn.executemany(
            "INSERT INTO players (id, discord_user_id, name, created_at) VALUES (?, ?, ?, ?)",
            [
                (1, "u1", "Alice", "2026-12-05T00:00:00"),
                (2, "u2", "Bob", "2026-12-05T00:00:00"),
            ],
        )
        conn.execute(
            "INSERT INTO battle_messages (id, discord_message_id, battle_date, raw_content, created_at, season_id) VALUES (1, 'm1', '2026-12-05', 'test', '2026-12-05T00:00:00', 4)"
        )
        # Existing battle prior to evolution migration
        conn.execute(
            """
            INSERT INTO battles (
                id, battle_message_id, battle_number, player1_id, player2_id,
                player1_pokemon_id, player2_pokemon_id, first_player,
                player1_result, player2_result, battle_type
            ) VALUES (1, 1, 1, 1, 2, 2, 3, 1, 'win', 'lose', 'normal')
            """
        )
        conn.commit()


class EvolutionSpecTests(unittest.TestCase):
    def test_evolution_graph_and_validation_rules(self):
        all_ids = {1, 2, 3, 4, 24, 25, 26, 27, 28, 29}
        basic_ids = get_basic_pokemon_ids(all_ids, DEFAULT_EVOLUTION_EDGES)
        self.assertEqual(basic_ids, {1, 2, 3, 4})

        # Multi-stage path: ヒトカゲ(2) -> リザード(26) -> リザードン(27)
        self.assertEqual(get_reachable_end_pokemon_ids(2, DEFAULT_EVOLUTION_EDGES), [2, 26, 27])
        self.assertEqual(get_reachable_end_pokemon_ids(4, DEFAULT_EVOLUTION_EDGES), [4])

        # Valid: no evolution, 1-stage, 2-stage
        self.assertEqual(validate_battle_pokemon_pair(2, 2, all_ids, DEFAULT_EVOLUTION_EDGES), (2, 2))
        self.assertEqual(validate_battle_pokemon_pair(2, 26, all_ids, DEFAULT_EVOLUTION_EDGES), (2, 26))
        self.assertEqual(validate_battle_pokemon_pair(2, 27, all_ids, DEFAULT_EVOLUTION_EDGES), (2, 27))

        # Invalid: evolved pokemon as start
        with self.assertRaises(EvolutionValidationError):
            validate_battle_pokemon_pair(27, 27, all_ids, DEFAULT_EVOLUTION_EDGES)

        # Invalid: end pokemon is None
        with self.assertRaises(EvolutionValidationError):
            validate_battle_pokemon_pair(2, None, all_ids, DEFAULT_EVOLUTION_EDGES)

        # Invalid: end pokemon not on evolution path (ヒトカゲ -> カメックス)
        with self.assertRaises(EvolutionValidationError):
            validate_battle_pokemon_pair(2, 29, all_ids, DEFAULT_EVOLUTION_EDGES)

        opts = build_evolution_options_map(all_ids, DEFAULT_EVOLUTION_EDGES)
        self.assertEqual(opts[2], [2, 26, 27])
        self.assertEqual(opts[4], [4])

    def test_migration_backfill_and_admin_registration(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "pokemon.db"
            _create_sample_db(db_path)

            report = migrate_evolutions(db_path, backup=False)
            self.assertEqual(report["total_edges"], 6)
            self.assertEqual(report["p1_backfilled"], 1)
            self.assertEqual(report["p2_backfilled"], 1)
            self.assertEqual(report["null_remaining"], 0)

            # Register evolved battle via insert_app
            with patch.object(insert_app, "DB_PATH", db_path), patch.object(insert_app, "REPOSITORY", None):
                client = insert_app.app.test_client()
                ok_resp = client.post(
                    "/battle",
                    data={
                        "battle_message_id": "1",
                        "player1_id": "1",
                        "player2_id": "2",
                        "player1_pokemon_id": ["2"],
                        "player1_end_pokemon_id": ["27"],
                        "player2_pokemon_id": ["3"],
                        "player2_end_pokemon_id": ["28"],
                        "player1_result": ["win"],
                        "first_player": ["1"],
                        "battle_type": ["normal"],
                    },
                )
                self.assertEqual(ok_resp.status_code, 302)

                # Invalid: start with evolved pokemon (リザードン=27) -> 400
                bad_start = client.post(
                    "/battle",
                    data={
                        "battle_message_id": "1",
                        "player1_pokemon_id": ["27"],
                        "player1_end_pokemon_id": ["27"],
                        "player2_pokemon_id": ["3"],
                        "player2_end_pokemon_id": ["3"],
                        "player1_result": ["win"],
                        "first_player": ["1"],
                        "battle_type": ["normal"],
                    },
                )
                self.assertEqual(bad_start.status_code, 400)

                # Invalid: end pokemon not reachable (ヒトカゲ=2 -> フシギバナ=25) -> 400
                bad_end = client.post(
                    "/battle",
                    data={
                        "battle_message_id": "1",
                        "player1_pokemon_id": ["2"],
                        "player1_end_pokemon_id": ["25"],
                        "player2_pokemon_id": ["3"],
                        "player2_end_pokemon_id": ["3"],
                        "player1_result": ["win"],
                        "first_player": ["1"],
                        "battle_type": ["normal"],
                    },
                )
                self.assertEqual(bad_end.status_code, 400)

            # Verify output_result.py and app.aggregation parity
            out_dir = Path(tmpdir) / "out"
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                with patch.object(output_result, "OUTPUT_DIR", out_dir), \
                     patch.object(output_result, "ACTIVE_SEASON_ID", 4), \
                     patch.object(output_result, "ACTIVE_POKEMON_IDS", (1, 2, 3, 4, 24, 25, 26, 27, 28, 29)), \
                     patch.object(output_result, "ACTIVE_POKEMON_PLACEHOLDERS", ", ".join("?" for _ in range(10))):
                    output_result.export_evolution_stats(conn)
                    output_result.export_evolution_transitions(conn)

                exported_stats = json.loads((out_dir / "evolution_stats.json").read_text(encoding="utf-8"))
                exported_trans = json.loads((out_dir / "evolution_transitions.json").read_text(encoding="utf-8"))

                battles_rows = [dict(r) for r in conn.execute("SELECT * FROM battles").fetchall()]
                pokemon_by_id = {
                    r["id"]: dict(r)
                    for r in conn.execute("SELECT * FROM pokemon").fetchall()
                }
                allowed = {1, 2, 3, 4, 24, 25, 26, 27, 28, 29}

                agg_stats = compute_evolution_stats(battles_rows, pokemon_by_id, allowed)
                agg_trans = compute_evolution_transitions(battles_rows, pokemon_by_id, allowed)

            self.assertEqual(exported_stats, agg_stats)
            self.assertEqual(exported_trans, agg_trans)
            # 2 battles -> 4 player-sides total: ヒトカゲ(win), ゼニガメ(lose), リザードン(win), カメール(lose)
            self.assertEqual(agg_stats["total_battles"], 4)
            by_pid = {p["pokemon_id"]: p for p in agg_stats["pokemon"]}
            self.assertEqual(by_pid[27]["wins"], 1)
            self.assertEqual(by_pid[27]["win_rate"], 100.0)
            self.assertEqual(by_pid[27]["usage_rate"], 25.0)
            self.assertEqual(by_pid[28]["losses"], 1)
            self.assertEqual(by_pid[28]["win_rate"], 0.0)

            trans_by_start = {t["start_pokemon_id"]: t for t in agg_trans["transitions"]}
            self.assertEqual(trans_by_start[2]["total_battles"], 2)
            end_rates = {f["end_pokemon_id"]: f["rate"] for f in trans_by_start[2]["end_forms"]}
            self.assertEqual(end_rates, {2: 50.0, 27: 50.0})

    def test_mixed_casual_and_challenge_message_with_evolved_emojis(self):
        from app.battle_matches import parse_tournament_games
        from app.evolutions import resolve_start_and_end_pokemon

        msg = (
            "交流会\n"
            "<:01moji_31:1555182348209754244> <:33EMOZI:1577632284993921135> <:03maruVS:1555182421840891967> <:22bosukodora:1566689319681400942>\n"
            "<:02emoji_30:1555182396113031228> <:33EMOZI:1577632284993921135> <:04batsuVS:1555182440593621082> <:10emoji_34:1555181827658874890>\n"
            "<:01moji_31:1555182348209754244> <:33EMOZI:1577632284993921135> <:03maruVS:1555182421840891967> <:36EMOZI:1577632637114130533>\n"
            "バトチャレ\n"
            "<:01moji_31:1555182348209754244>  <:30EMOZI:1577631926829973584> <:04batsuVS:1555182440593621082> <:13emoji_33:1555182011461927043>\n"
            "<:02emoji_30:1555182396113031228> <:30EMOZI:1577631926829973584> <:04batsuVS:1555182440593621082> <:20rekkuuza:1566689094556328016>\n"
            "3戦目　不戦勝\n"
        )
        # Tournament extraction picks only the 2 games under バトチャレ
        t_games = parse_tournament_games(msg)
        self.assertEqual(len(t_games), 2)
        self.assertEqual([g["player1_pokemon_id"] for g in t_games], [25, 25])

        # Evolved pokemon IDs resolve to (basic_start, evolved_end)
        self.assertEqual(resolve_start_and_end_pokemon(27, DEFAULT_EVOLUTION_EDGES), (2, 27))
        self.assertEqual(resolve_start_and_end_pokemon(29, DEFAULT_EVOLUTION_EDGES), (3, 29))
        self.assertEqual(resolve_start_and_end_pokemon(25, DEFAULT_EVOLUTION_EDGES), (1, 25))
        self.assertEqual(resolve_start_and_end_pokemon(18, DEFAULT_EVOLUTION_EDGES), (18, 18))

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "pokemon.db"
            _create_sample_db(db_path)
            with sqlite3.connect(db_path) as conn:
                conn.executemany(
                    "INSERT INTO pokemon (id, name, type1, weaknesses) VALUES (?, ?, ?, ?)",
                    [
                        (6, "ミュウ", "ちょう", '["あく"]'),
                        (12, "ファイヤー", "ほのお", '["みず"]'),
                        (16, "レックウザ", "ドラゴン", '["ドラゴン"]'),
                        (18, "ボスゴドラ", "はがね", '["とう"]'),
                    ],
                )
                conn.execute(
                    "INSERT INTO battle_messages (id, discord_message_id, battle_date, raw_content, created_at, season_id) VALUES (2, 'm2', '2026-12-14', ?, '2026-12-14T00:00:00', 4)",
                    (msg,),
                )
                conn.commit()
            migrate_evolutions(db_path, backup=False)

            with patch.object(insert_app, "DB_PATH", db_path), patch.object(insert_app, "REPOSITORY", None):
                client = insert_app.app.test_client()
                # /battle-challenge prefills 2 games (フシギダネ->フシギバナ) and accepts POST
                ch_get = client.get("/battle-challenge?message_id=2")
                self.assertEqual(ch_get.status_code, 200)
                ch_html = ch_get.get_data(as_text=True)
                self.assertIn('data-initial-end="25"', ch_html)

                ch_post = client.post(
                    "/battle-challenge",
                    data={
                        "message_id": "2",
                        "tournament_name": "バトチャレ",
                        "match_date": "2026-12-14",
                        "season_id": "4",
                        "player_id": "1",
                        "player1_pokemon_id_1": "1",
                        "player1_end_pokemon_id_1": "25",
                        "player2_pokemon_id_1": "12",
                        "player2_end_pokemon_id_1": "12",
                        "player1_result_1": "lose",
                        "first_player_1": "1",
                        "player1_pokemon_id_2": "1",
                        "player1_end_pokemon_id_2": "25",
                        "player2_pokemon_id_2": "16",
                        "player2_end_pokemon_id_2": "16",
                        "player1_result_2": "lose",
                        "first_player_2": "2",
                    },
                )
                self.assertEqual(ch_post.status_code, 302)

                # /message with バトチャレ redirects to unified /battle form
                msg_post = client.post(
                    "/message",
                    data={
                        "discord_message_id": "m3",
                        "season_id": "4",
                        "battle_date": "2026-12-14",
                        "raw_content": msg,
                    },
                )
                self.assertEqual(msg_post.status_code, 302)
                self.assertIn("/battle?message_id=", msg_post.headers["Location"])

                # /battle prefills start=ヒトカゲ(2), end=リザードン(27) & start=ゼニガメ(3), end=カメックス(29)
                # and sets 交流会=normal (3 games) / バトチャレ=challenge (2 games)
                bt_get = client.get("/battle?message_id=2")
                self.assertEqual(bt_get.status_code, 200)
                bt_html = bt_get.get_data(as_text=True)
                self.assertIn('data-initial-end="27"', bt_html)
                self.assertIn('data-initial-end="29"', bt_html)
                self.assertIn('data-preview-slot="player1_pokemon_id"', bt_html)
                self.assertIn('data-emoji-id="1577632284993921135"', bt_html)
                self.assertEqual(bt_html.count('<option value="normal" selected>通常対戦</option>'), 4)  # 3 games + template
                self.assertEqual(bt_html.count('<option value="challenge" selected>バトルチャレンジ</option>'), 2)

    def test_aws_lambda_api_evolution_and_two_game_challenge(self):
        from app.dynamodb_serde import serialize_item
        from app.lambda_api.auth import AuthService, SESSION_COOKIE_NAME
        from app.lambda_api.crypto import derive_aes256_key
        from app.lambda_api.handler import PlakoroApiApp
        from app.repository.dynamodb_repo import DynamoDBBattleRepository
        from scripts.check_integrity import check_dynamodb_integrity
        from tests.fake_dynamodb import InMemoryDynamoDBClient

        prefix = "plakoro_test_"
        fake = InMemoryDynamoDBClient(prefix)
        for tbl, item in [
            ("Counters", {"counterName": "masterVersion", "value": 1}),
            ("Counters", {"counterName": "playerId", "value": 2}),
            ("Counters", {"counterName": "messageId", "value": 1}),
            ("Counters", {"counterName": "battleId", "value": 0}),
            ("Counters", {"counterName": "matchId", "value": 0}),
            ("Counters", {"counterName": "resetRequestId", "value": 0}),
            ("Pokemon", {"pokemonId": 1, "name": "フシギダネ", "type1": "くさ", "weaknesses": ["ほのお"]}),
            ("Pokemon", {"pokemonId": 2, "name": "ヒトカゲ", "type1": "ほのお", "weaknesses": ["みず"]}),
            ("Pokemon", {"pokemonId": 3, "name": "ゼニガメ", "type1": "みず", "weaknesses": ["かみなり"]}),
            ("Pokemon", {"pokemonId": 24, "name": "フシギソウ", "type1": "くさ", "weaknesses": ["ほのお"]}),
            ("Pokemon", {"pokemonId": 25, "name": "フシギバナ", "type1": "くさ", "weaknesses": ["ほのお"]}),
            ("Pokemon", {"pokemonId": 26, "name": "リザード", "type1": "ほのお", "weaknesses": ["みず"]}),
            ("Pokemon", {"pokemonId": 27, "name": "リザードン", "type1": "ほのお", "weaknesses": ["みず"]}),
            ("Pokemon", {"pokemonId": 28, "name": "カメール", "type1": "みず", "weaknesses": ["かみなり"]}),
            ("Pokemon", {"pokemonId": 29, "name": "カメックス", "type1": "みず", "weaknesses": ["かみなり"]}),
            ("Seasons", {"seasonId": 4, "name": "season4", "startDate": "2026-12-05", "allowedPokemonIds": [1, 2, 3, 24, 25, 26, 27, 28, 29], "dataVersion": 1, "battleCount": 0, "matchCount": 0}),
            ("Players", {"playerId": 1, "name": "Alice", "discordUserId": "u1", "isPublic": True}),
            ("Players", {"playerId": 2, "name": "Bob", "discordUserId": "u2", "isPublic": True}),
            ("DiscordAccounts", {"discordUserId": "u1", "playerId": 1}),
            ("DiscordAccounts", {"discordUserId": "u2", "playerId": 2}),
            ("BattleMessages", {"messageId": 1, "discordMessageId": "dm-1", "seasonId": 4, "battleDate": "2026-12-14", "rawContent": "バトチャレ", "createdAt": "2026-12-14T00:00:00Z", "lastBattleNumber": 0}),
            ("DiscordMessages", {"discordMessageId": "dm-1", "messageId": 1}),
        ]:
            fake.put_item(TableName=f"{prefix}{tbl}", Item=serialize_item(item))

        repo = DynamoDBBattleRepository(table_prefix=prefix, dynamodb_client=fake)
        # Register a 2-game battle challenge with evolved pokemon via unified create_battles
        repo.create_battles(
            message_id=1,
            player1_id=1,
            player2_id=2,
            rows=[
                {"player1_pokemon_id": 2, "player1_end_pokemon_id": 27, "player2_pokemon_id": 1, "player2_end_pokemon_id": 25, "player1_result": "win", "first_player": 1, "battle_type": "challenge"},
                {"player1_pokemon_id": 2, "player1_end_pokemon_id": 27, "player2_pokemon_id": 3, "player2_end_pokemon_id": 29, "player1_result": "win", "first_player": 2, "battle_type": "challenge"},
            ],
        )

        # Invalid evolution pair is rejected by DynamoDB repository too
        with self.assertRaises(EvolutionValidationError):
            repo.create_battles(
                message_id=1,
                player1_id=1,
                player2_id=2,
                rows=[
                    {"player1_pokemon_id": 27, "player1_end_pokemon_id": 27, "player2_pokemon_id": 1, "player2_end_pokemon_id": 1, "player1_result": "win", "first_player": 1, "battle_type": "normal"},
                ],
            )

        integrity = check_dynamodb_integrity(fake, prefix)
        self.assertTrue(integrity["ok"], integrity["errors"])

        # Seed a valid member session and call Lambda API endpoints
        class _DummyDiscord:
            def check_guild_membership(self, token, guild_id):
                return "member"

        now_ts = 1_797_000_000.0
        auth = AuthService(
            dynamodb_client=fake,
            table_prefix=prefix,
            discord_client=_DummyDiscord(),
            client_id="cid",
            guild_id="gid",
            redirect_uri="https://example.test/api/auth/callback",
            token_enc_key=derive_aes256_key("test-secret-key"),
            now_fn=lambda: now_ts,
        )
        from app.lambda_api.auth import hash_token
        raw_sess = "test-session-token"
        fake.put_item(
            TableName=f"{prefix}Sessions",
            Item=serialize_item({
                "sessionId": hash_token("sess", raw_sess),
                "kind": "session",
                "playerId": 1,
                "discordUserId": "u1",
                "isMember": True,
                "lastMembershipCheckAt": auth._now_iso(),
                "expiresAt": int(now_ts) + 3600,
            }),
        )
        api = PlakoroApiApp(
            dynamodb_client=fake,
            table_prefix=prefix,
            auth_service=auth,
            allowed_origin="https://example.test",
        )
        cookie = f"{SESSION_COOKIE_NAME}={raw_sess}"

        def _get(path, query=None):
            resp = api.handle({
                "requestContext": {"requestId": "r1", "http": {"method": "GET"}},
                "rawPath": path,
                "queryStringParameters": query or {},
                "headers": {},
                "cookies": [cookie],
            })
            self.assertEqual(resp["statusCode"], 200, resp)
            return json.loads(resp["body"])

        overview = _get("/api/overview", {"scope": "season_4"})
        evo_by_id = {p["pokemon_id"]: p for p in overview["evolution_stats"]["pokemon"]}
        self.assertEqual(evo_by_id[27]["total_battles"], 2)
        self.assertEqual(evo_by_id[27]["win_rate"], 100.0)

        char27 = _get("/api/characters/27", {"scope": "season_4"})
        self.assertEqual(char27["summary"]["battles"], 2)
        self.assertEqual(char27["summary"]["wins"], 2)
        self.assertEqual(len(char27["matchups"]), 2)

        recent_ch = _get("/api/recent-battles", {"type": "challenge"})
        self.assertEqual(len(recent_ch["items"]), 1)
        self.assertEqual(recent_ch["items"][0]["kind"], "challenge")
        self.assertEqual(recent_ch["battle_challenge_stats"]["series"]["series_count"], 1)
        self.assertEqual(recent_ch["battle_challenge_stats"]["games"]["games"], 2)


if __name__ == "__main__":
    unittest.main()
