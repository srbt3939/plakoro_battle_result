"""AWS Lambda HTTP API v2 router for Online Plakoro (手順7 §3・§4・§5・§6)."""

from __future__ import annotations

from datetime import date
import json
import os
import re
from typing import Any, Callable

from ..aggregation import (
    build_battle_matches_json,
    build_battle_trend_json,
    build_battles_json,
    build_recent_feed,
    compute_battle_challenge_stats,
    compute_character_detail,
    compute_evolution_stats,
    compute_evolution_transitions,
    compute_matchups,
    compute_player_detail,
    compute_player_list,
    compute_pokemon_stats,
    compute_usage,
    filter_and_merge_cells,
    today_jst,
)
from ..aws_utils import allocate_counter, create_boto3_client, query_all, utc_now_iso
from ..dynamodb_serde import deserialize_item, serialize_item
from .auth import AuthService, DiscordHttpClient, parse_cookies
from .cache import SeasonDataCache, log_event
from .crypto import derive_aes256_key
from .errors import ApiError, error_response, json_response, redirect_response

_SSM_SECRETS_CACHE: dict[str, str] = {}
_DEFAULT_SEASON_CACHE = SeasonDataCache()

_CHAR_PATH_RE = re.compile(r"/api/characters/(\d+)")
_PLAYER_PATH_RE = re.compile(r"/api/players/(\d+)")
_SCOPE_SEASON_RE = re.compile(r"season_(\d+)")


def _load_ssm_secrets(ssm_client: Any, names: list[str]) -> dict[str, str]:
    missing = [n for n in names if n and n not in _SSM_SECRETS_CACHE]
    if missing:
        resp = ssm_client.get_parameters(Names=missing, WithDecryption=True)
        for p in resp.get("Parameters", []):
            _SSM_SECRETS_CACHE[p["Name"]] = p["Value"]
    return {n: _SSM_SECRETS_CACHE.get(n, "") for n in names if n}


class PlakoroApiApp:
    """Testable HTTP API router wrapping DynamoDB, Auth, and SeasonDataCache."""

    def __init__(
        self,
        *,
        dynamodb_client: Any,
        table_prefix: str,
        auth_service: AuthService,
        allowed_origin: str,
        season_cache: SeasonDataCache | None = None,
        today_fn: Callable[[], date] = today_jst,
        exclude_mirror: bool = False,
    ):
        self.dynamodb = dynamodb_client
        self.prefix = table_prefix
        self.auth = auth_service
        self.allowed_origin = allowed_origin.rstrip("/")
        self.cache = season_cache or SeasonDataCache()
        self._today_fn = today_fn
        self.exclude_mirror = exclude_mirror

    def _verify_csrf_origin(
        self,
        headers: dict[str, str],
        *,
        require_json_content_type: bool = True,
    ) -> None:
        origin = (headers.get("origin") or "").rstrip("/")
        if not origin or (self.allowed_origin and origin != self.allowed_origin):
            log_event("access_denied", reason="origin_mismatch")
            raise ApiError(403, "FORBIDDEN", "不正な送信元からのリクエストです。")
        if require_json_content_type:
            ctype = (headers.get("content-type") or "").lower()
            if not ctype.startswith("application/json"):
                raise ApiError(403, "FORBIDDEN", "Content-Type は application/json を指定してください。")

    @staticmethod
    def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
        try:
            payload = json.loads(event.get("body") or "{}")
        except json.JSONDecodeError as exc:
            raise ApiError(400, "BAD_REQUEST", "JSON形式が不正です。") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "BAD_REQUEST", "JSONオブジェクトを指定してください。")
        return payload

    @staticmethod
    def _parse_battle_type(query: dict[str, str]) -> str:
        btype = (query.get("type") or "all").strip()
        if btype not in ("all", "normal", "challenge"):
            raise ApiError(400, "BAD_REQUEST", "type には all / normal / challenge を指定してください。")
        return btype

    def _parse_scope(self, scope_raw: str | None, seasons_list: list[dict[str, Any]]) -> str | int:
        valid_ids = {int(s["id"]) for s in seasons_list}
        if not scope_raw:
            return max(valid_ids) if valid_ids else "all"
        s = scope_raw.strip()
        if s == "all":
            return "all"
        match = _SCOPE_SEASON_RE.fullmatch(s)
        if match and int(match.group(1)) in valid_ids:
            return int(match.group(1))
        if s.isdigit() and int(s) in valid_ids:
            return int(s)
        raise ApiError(400, "BAD_REQUEST", "指定されたシーズン（scope）が不正です。")

    def _load_scope_bundle(
        self,
        scope: str | int,
        mv: int,
        pokemon_by_id: dict[int, dict[str, Any]],
        players_by_id: dict[int, dict[str, Any]],
        seasons_list: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if scope == "all":
            snapshots = []
            any_stale = False
            union_allowed: set[int] = set()
            battles: list[dict] = []
            matches: list[dict] = []
            for s in seasons_list:
                snap, stale = self.cache.get_season_snapshot(
                    self.dynamodb, self.prefix, int(s["id"]), mv
                )
                snapshots.append(snap)
                any_stale = any_stale or stale
                union_allowed.update(snap.allowed_pokemon_ids)
                battles.extend(snap.battles)
                matches.extend(snap.matches)
            cells = filter_and_merge_cells([sn.cells for sn in snapshots], union_allowed)
            allowed = union_allowed
        else:
            snap, any_stale = self.cache.get_season_snapshot(
                self.dynamodb, self.prefix, int(scope), mv
            )
            allowed = set(snap.allowed_pokemon_ids)
            cells = filter_and_merge_cells([snap.cells], allowed)
            battles, matches = snap.battles, snap.matches

        matches_by_id = {int(m["match_id"]): m for m in matches}
        formatted_battles = build_battles_json(
            battles, matches_by_id, pokemon_by_id, players_by_id, allowed
        )["battles"]
        return {
            "cells": cells,
            "battles": battles,
            "matches": matches,
            "allowed": allowed,
            "formatted_battles": formatted_battles,
            "extra_headers": {"X-Data-Stale": "1"} if any_stale else None,
        }

    def _get_player_direct(self, player_id: int) -> dict[str, Any]:
        resp = self.dynamodb.get_item(
            TableName=f"{self.prefix}Players",
            Key={"playerId": {"N": str(int(player_id))}},
            ConsistentRead=True,
        )
        item = deserialize_item(resp.get("Item"))
        if item is None:
            raise ApiError(404, "NOT_FOUND", "指定されたプレイヤーが見つかりません。")
        return {
            "id": int(item["playerId"]),
            "name": item["name"],
            "is_public": bool(item.get("isPublic", True)),
            "reset_at": item.get("resetAt"),
            "reset_after_battle_id": item.get("resetAfterBattleId"),
        }

    def _get_pending_reset_request(self, player_id: int) -> dict[str, Any] | None:
        items, _ = query_all(
            self.dynamodb,
            f"{self.prefix}ResetRequests",
            index_name="player-index",
            key_condition="playerId = :pid",
            attr_values={":pid": {"N": str(int(player_id))}},
            scan_index_forward=False,
        )
        for parsed in items:
            if parsed.get("status") == "pending":
                return {
                    "requestId": int(parsed["requestId"]),
                    "status": parsed["status"],
                    "requestedAt": parsed.get("requestedAt"),
                }
        return None

    # ---- Endpoint handlers ----

    def _handle_me(self, viewer_player_id: int, request_id: str) -> dict[str, Any]:
        _, _, _, seasons_list = self.cache.get_masters(self.dynamodb, self.prefix)
        me = self._get_player_direct(viewer_player_id)
        return json_response(
            200,
            {
                "player": {
                    "id": me["id"],
                    "name": me["name"],
                    "isPublic": me["is_public"],
                    "resetAt": me["reset_at"],
                    "resetAfterBattleId": me["reset_after_battle_id"],
                },
                "pendingResetRequest": self._get_pending_reset_request(viewer_player_id),
                "seasons": seasons_list,
            },
            request_id=request_id,
        )

    def _handle_update_privacy(
        self,
        viewer_player_id: int,
        headers: dict[str, str],
        event: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        self._verify_csrf_origin(headers, require_json_content_type=True)
        payload = self._parse_json_body(event)
        if not isinstance(payload.get("isPublic"), bool):
            raise ApiError(400, "BAD_REQUEST", "isPublic には真偽値（true / false）を指定してください。")
        new_val = bool(payload["isPublic"])
        self.dynamodb.update_item(
            TableName=f"{self.prefix}Players",
            Key={"playerId": {"N": str(viewer_player_id)}},
            UpdateExpression="SET isPublic = :pub",
            ConditionExpression="attribute_exists(playerId)",
            ExpressionAttributeValues={":pub": {"BOOL": new_val}},
        )
        return json_response(200, {"id": viewer_player_id, "isPublic": new_val}, request_id=request_id)

    def _handle_create_reset_request(
        self,
        viewer_player_id: int,
        headers: dict[str, str],
        event: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        self._verify_csrf_origin(headers, require_json_content_type=True)
        payload = self._parse_json_body(event)
        reason = str(payload.get("reason") or "").strip()[:200]
        if self._get_pending_reset_request(viewer_player_id) is not None:
            raise ApiError(409, "CONFLICT", "承認待ちのリセット申請がすでに存在します。")

        req_id = allocate_counter(self.dynamodb, f"{self.prefix}Counters", "resetRequestId", 1)[0]
        now_iso = utc_now_iso()
        self.dynamodb.put_item(
            TableName=f"{self.prefix}ResetRequests",
            Item=serialize_item(
                {
                    "requestId": req_id,
                    "playerId": viewer_player_id,
                    "status": "pending",
                    "requestedAt": now_iso,
                    "reason": reason or None,
                }
            ),
            ConditionExpression="attribute_not_exists(requestId)",
        )
        log_event("reset_requested", playerId=viewer_player_id, requestId=req_id)
        return json_response(
            201,
            {"requestId": req_id, "status": "pending", "requestedAt": now_iso},
            request_id=request_id,
        )

    def _handle_overview(self, query: dict[str, str], masters: tuple, request_id: str) -> dict[str, Any]:
        mv, pokemon_by_id, players_by_id, seasons_list = masters
        scope = self._parse_scope(query.get("scope"), seasons_list)
        bundle = self._load_scope_bundle(scope, mv, pokemon_by_id, players_by_id, seasons_list)
        formatted_battles = bundle["formatted_battles"]
        recent_3 = sorted(formatted_battles, key=lambda b: int(b["id"]))[-3:]
        return json_response(
            200,
            {
                "total_battles": len(formatted_battles),
                "recent_battles": recent_3,
                "battle_trend": build_battle_trend_json(
                    bundle["battles"], bundle["allowed"], today=self._today_fn()
                ),
                "usage": compute_usage(bundle["cells"], pokemon_by_id, bundle["allowed"]),
                "pokemon_stats": compute_pokemon_stats(
                    bundle["cells"],
                    pokemon_by_id,
                    bundle["allowed"],
                    exclude_mirror=self.exclude_mirror,
                    include_mirror_field=True,
                ),
                "matchups": compute_matchups(
                    bundle["battles"],
                    pokemon_by_id,
                    bundle["allowed"],
                    exclude_mirror=self.exclude_mirror,
                ),
                "evolution_stats": compute_evolution_stats(
                    bundle["battles"],
                    pokemon_by_id,
                    bundle["allowed"],
                ),
                "evolution_transitions": compute_evolution_transitions(
                    bundle["battles"],
                    pokemon_by_id,
                    bundle["allowed"],
                ),
            },
            request_id=request_id,
            extra_headers=bundle["extra_headers"],
        )

    def _handle_recent_battles(self, query: dict[str, str], masters: tuple, request_id: str) -> dict[str, Any]:
        mv, pokemon_by_id, players_by_id, seasons_list = masters
        bfilter = self._parse_battle_type(query)
        try:
            limit = min(50, max(1, int(query.get("limit") or 30)))
        except ValueError as exc:
            raise ApiError(400, "BAD_REQUEST", "limit が不正です。") from exc

        bundle = self._load_scope_bundle("all", mv, pokemon_by_id, players_by_id, seasons_list)
        formatted_matches = build_battle_matches_json(
            bundle["matches"], bundle["battles"], pokemon_by_id, players_by_id
        )["matches"]
        return json_response(
            200,
            {
                "items": build_recent_feed(
                    bundle["formatted_battles"],
                    formatted_matches,
                    battle_filter=bfilter,
                    limit=limit,
                ),
                "battle_challenge_stats": compute_battle_challenge_stats(
                    bundle["cells"], formatted_matches, pokemon_by_id, bundle["allowed"]
                ),
            },
            request_id=request_id,
            extra_headers=bundle["extra_headers"],
        )

    def _handle_character_detail(
        self, cid: int, query: dict[str, str], masters: tuple, request_id: str
    ) -> dict[str, Any]:
        mv, pokemon_by_id, players_by_id, seasons_list = masters
        if cid not in pokemon_by_id:
            raise ApiError(404, "NOT_FOUND", "指定されたキャラクターが見つかりません。")
        scope = self._parse_scope(query.get("scope"), seasons_list)
        bundle = self._load_scope_bundle(scope, mv, pokemon_by_id, players_by_id, seasons_list)
        usage_pokemon = compute_usage(bundle["cells"], pokemon_by_id, bundle["allowed"])["pokemon"]
        matchups = compute_matchups(
            bundle["battles"],
            pokemon_by_id,
            bundle["allowed"],
            exclude_mirror=self.exclude_mirror,
        )["matchups"]
        detail = compute_character_detail(
            pokemon_by_id[cid],
            bundle["formatted_battles"],
            matchups,
            usage_pokemon,
            players_by_id,
        )
        evo_transitions = compute_evolution_transitions(
            bundle["battles"], pokemon_by_id, bundle["allowed"]
        )["transitions"]
        evo_stats = compute_evolution_stats(
            bundle["battles"], pokemon_by_id, bundle["allowed"]
        )["pokemon"]
        detail["evolution_transition"] = next(
            (t for t in evo_transitions if t["start_pokemon_id"] == cid), None
        )
        detail["evolution_stat"] = next(
            (s for s in evo_stats if s["pokemon_id"] == cid), None
        )
        return json_response(200, detail, request_id=request_id, extra_headers=bundle["extra_headers"])

    def _handle_players(self, query: dict[str, str], masters: tuple, request_id: str) -> dict[str, Any]:
        mv, pokemon_by_id, players_by_id, seasons_list = masters
        scope = self._parse_scope(query.get("scope"), seasons_list)
        bundle = self._load_scope_bundle(scope, mv, pokemon_by_id, players_by_id, seasons_list)
        plist = compute_player_list(list(players_by_id.values()), bundle["formatted_battles"])
        return json_response(200, plist, request_id=request_id, extra_headers=bundle["extra_headers"])

    def _handle_player_detail(
        self,
        target_pid: int,
        viewer_player_id: int,
        query: dict[str, str],
        masters: tuple,
        request_id: str,
    ) -> dict[str, Any]:
        mv, pokemon_by_id, players_by_id, seasons_list = masters
        target_player = self._get_player_direct(target_pid)
        if not target_player["is_public"] and viewer_player_id != target_pid:
            log_event(
                "access_denied",
                reason="PLAYER_PRIVATE",
                viewerPlayerId=viewer_player_id,
                targetPlayerId=target_pid,
            )
            raise ApiError(403, "PLAYER_PRIVATE", "このプレイヤーの戦績は非公開です。")

        btype = self._parse_battle_type(query)
        scope = self._parse_scope(query.get("scope"), seasons_list)
        bundle = self._load_scope_bundle(scope, mv, pokemon_by_id, players_by_id, seasons_list)
        detail = compute_player_detail(
            target_player,
            bundle["formatted_battles"],
            battle_type=btype,
            reset_after_battle_id=target_player["reset_after_battle_id"],
        )
        return json_response(200, detail, request_id=request_id, extra_headers=bundle["extra_headers"])

    # ---- Entrypoint ----

    def handle(self, event: dict[str, Any], context: Any = None) -> dict[str, Any]:
        req_ctx = event.get("requestContext") or {}
        request_id = (
            req_ctx.get("requestId")
            or getattr(context, "aws_request_id", None)
            or "local-req"
        )
        method = ((req_ctx.get("http") or {}).get("method") or event.get("httpMethod") or "GET").upper()
        raw_path = event.get("rawPath") or event.get("path") or "/"
        query = event.get("queryStringParameters") or {}
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items() if isinstance(v, str)}
        cookies = parse_cookies(event)

        try:
            # 1. Public OAuth endpoints
            if method == "GET" and raw_path == "/api/auth/login":
                auth_url, set_cookies = self.auth.start_login(query.get("returnTo"))
                return redirect_response(auth_url, request_id=request_id, cookies=set_cookies)

            if method == "GET" and raw_path == "/api/auth/callback":
                try:
                    return_to, set_cookies = self.auth.handle_callback(
                        code=query.get("code"),
                        state=query.get("state"),
                        cookies=cookies,
                    )
                    return redirect_response(return_to, request_id=request_id, cookies=set_cookies)
                except ApiError as err:
                    if err.code == "NOT_A_MEMBER":
                        return redirect_response("/index.html?auth_error=not_a_member", request_id=request_id)
                    raise

            if method == "POST" and raw_path == "/api/auth/logout":
                self._verify_csrf_origin(headers, require_json_content_type=False)
                return json_response(
                    200,
                    {"ok": True},
                    request_id=request_id,
                    cookies=self.auth.logout(cookies),
                )

            # 2. Authenticated member endpoints
            session = self.auth.require_member_session(cookies)
            viewer_player_id = int(session["playerId"])

            if method == "GET" and raw_path == "/api/me":
                return self._handle_me(viewer_player_id, request_id)
            if method == "PATCH" and raw_path == "/api/me/privacy":
                return self._handle_update_privacy(viewer_player_id, headers, event, request_id)
            if method == "POST" and raw_path == "/api/me/reset-requests":
                return self._handle_create_reset_request(viewer_player_id, headers, event, request_id)

            # 3. Read / Aggregation endpoints
            masters = self.cache.get_masters(self.dynamodb, self.prefix)
            if method == "GET" and raw_path == "/api/overview":
                return self._handle_overview(query, masters, request_id)
            if method == "GET" and raw_path == "/api/recent-battles":
                return self._handle_recent_battles(query, masters, request_id)
            if method == "GET" and raw_path == "/api/players":
                return self._handle_players(query, masters, request_id)

            char_match = _CHAR_PATH_RE.fullmatch(raw_path)
            if method == "GET" and char_match:
                return self._handle_character_detail(int(char_match.group(1)), query, masters, request_id)

            player_match = _PLAYER_PATH_RE.fullmatch(raw_path)
            if method == "GET" and player_match:
                return self._handle_player_detail(
                    int(player_match.group(1)), viewer_player_id, query, masters, request_id
                )

            raise ApiError(404, "NOT_FOUND", "指定されたAPIエンドポイントが存在しません。")

        except ApiError as err:
            return error_response(err, request_id=request_id)
        except Exception as exc:
            log_event("unhandled_error", requestId=request_id, errorType=exc.__class__.__name__)
            return error_response(
                ApiError(500, "INTERNAL_ERROR", "サーバー内部エラーが発生しました。"),
                request_id=request_id,
            )


_APP_INSTANCE: PlakoroApiApp | None = None


def _build_default_app() -> PlakoroApiApp:
    region = os.environ.get("AWS_REGION", "ap-northeast-1")
    dynamodb = create_boto3_client("dynamodb", region_name=region, profile_name="")
    ssm = create_boto3_client("ssm", region_name=region, profile_name="")

    secret_param = os.environ["SSM_DISCORD_CLIENT_SECRET"]
    enc_key_param = os.environ["SSM_SESSION_ENC_KEY"]
    secrets_map = _load_ssm_secrets(ssm, [secret_param, enc_key_param])

    allowed_origin = os.environ["ALLOWED_ORIGIN"].rstrip("/")
    client_id = os.environ["DISCORD_CLIENT_ID"]
    guild_id = os.environ["DISCORD_GUILD_ID"]
    prefix = os.environ.get("PLAKORO_DYNAMODB_TABLE_PREFIX", "plakoro_prod_")

    auth = AuthService(
        dynamodb_client=dynamodb,
        table_prefix=prefix,
        discord_client=DiscordHttpClient(
            client_id=client_id,
            client_secret=secrets_map[secret_param],
        ),
        client_id=client_id,
        guild_id=guild_id,
        redirect_uri=f"{allowed_origin}/api/auth/callback",
        token_enc_key=derive_aes256_key(secrets_map[enc_key_param]),
    )
    return PlakoroApiApp(
        dynamodb_client=dynamodb,
        table_prefix=prefix,
        auth_service=auth,
        allowed_origin=allowed_origin,
        season_cache=_DEFAULT_SEASON_CACHE,
        exclude_mirror=os.environ.get("PLAKORO_EXCLUDE_MIRROR") == "1",
    )


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global _APP_INSTANCE
    if _APP_INSTANCE is None:
        _APP_INSTANCE = _build_default_app()
    return _APP_INSTANCE.handle(event, context)
