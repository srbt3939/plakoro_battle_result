"""Canonical 13-table DynamoDB schema specification (手順3 §2・手順7 §7-2)."""

from __future__ import annotations

from typing import Any

EXPECTED_TABLES: dict[str, dict[str, Any]] = {
    "Players": {
        "pk": ("playerId", "N"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "DiscordAccounts": {
        "pk": ("discordUserId", "S"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "Pokemon": {
        "pk": ("pokemonId", "N"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "Seasons": {
        "pk": ("seasonId", "N"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "BattleMessages": {
        "pk": ("messageId", "N"),
        "sk": None,
        "gsis": {
            "season-index": {"pk": ("seasonId", "N"), "sk": ("messageId", "N")},
        },
        "ttl": None,
    },
    "DiscordMessages": {
        "pk": ("discordMessageId", "S"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "Battles": {
        "pk": ("battleId", "N"),
        "sk": None,
        "gsis": {
            "season-index": {"pk": ("seasonId", "N"), "sk": ("battleId", "N")},
        },
        "ttl": None,
    },
    "BattleMatches": {
        "pk": ("matchId", "N"),
        "sk": None,
        "gsis": {
            "season-index": {"pk": ("seasonId", "N"), "sk": ("matchId", "N")},
        },
        "ttl": None,
    },
    "Counters": {
        "pk": ("counterName", "S"),
        "sk": None,
        "gsis": {},
        "ttl": None,
    },
    "Sessions": {
        "pk": ("sessionId", "S"),
        "sk": None,
        "gsis": {},
        "ttl": "expiresAt",
    },
    "ResetRequests": {
        "pk": ("requestId", "N"),
        "sk": None,
        "gsis": {
            "status-index": {"pk": ("status", "S"), "sk": ("requestedAt", "S")},
            "player-index": {"pk": ("playerId", "N"), "sk": ("requestedAt", "S")},
        },
        "ttl": None,
    },
    "ResetHistory": {
        "pk": ("playerId", "N"),
        "sk": ("resetAt", "S"),
        "gsis": {},
        "ttl": None,
    },
    "BattleAuditLogs": {
        "pk": ("targetKey", "S"),
        "sk": ("loggedAt", "S"),
        "gsis": {},
        "ttl": None,
    },
}
