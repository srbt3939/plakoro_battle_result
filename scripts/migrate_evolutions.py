"""Idempotent SQLite migration to add evolution master & end-pokemon columns.

Steps:
1. Back up data/pokemon.db (unless --no-backup).
2. Create ``pokemon_evolutions`` table and seed canonical direct evolution edges.
3. Add ``player1_end_pokemon_id`` and ``player2_end_pokemon_id`` columns to ``battles``.
4. Backfill NULL end-pokemon IDs with start-pokemon IDs.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import sys

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.evolutions import DEFAULT_EVOLUTION_EDGES  # noqa: E402

DEFAULT_DB_PATH = BASE_DIR / "data" / "pokemon.db"


def migrate_evolutions(db_path: Path, *, backup: bool = True) -> dict[str, int]:
    if backup and db_path.exists():
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = db_path.with_name(f"{db_path.name}.backup-evolutions-{ts}")
        shutil.copy2(db_path, backup_path)
        print(f"Backup created: {backup_path}")

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")

        # 1. Create pokemon_evolutions table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pokemon_evolutions (
                from_pokemon_id INTEGER NOT NULL REFERENCES pokemon(id),
                to_pokemon_id INTEGER NOT NULL REFERENCES pokemon(id),
                PRIMARY KEY (from_pokemon_id, to_pokemon_id),
                CHECK (from_pokemon_id != to_pokemon_id)
            )
            """
        )

        existing_pokemon_ids = {
            row[0] for row in conn.execute("SELECT id FROM pokemon").fetchall()
        }
        inserted_edges = 0
        for src, dst in DEFAULT_EVOLUTION_EDGES:
            if src in existing_pokemon_ids and dst in existing_pokemon_ids:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO pokemon_evolutions (from_pokemon_id, to_pokemon_id)
                    VALUES (?, ?)
                    """,
                    (src, dst),
                )
                inserted_edges += cur.rowcount

        # 2. Add end-pokemon columns to battles
        battle_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(battles)").fetchall()
        }
        if "player1_end_pokemon_id" not in battle_cols:
            conn.execute(
                "ALTER TABLE battles ADD COLUMN player1_end_pokemon_id INTEGER REFERENCES pokemon(id)"
            )
        if "player2_end_pokemon_id" not in battle_cols:
            conn.execute(
                "ALTER TABLE battles ADD COLUMN player2_end_pokemon_id INTEGER REFERENCES pokemon(id)"
            )

        # 3. Backfill NULLs with start pokemon IDs
        p1_updated = conn.execute(
            """
            UPDATE battles
            SET player1_end_pokemon_id = player1_pokemon_id
            WHERE player1_end_pokemon_id IS NULL
            """
        ).rowcount
        p2_updated = conn.execute(
            """
            UPDATE battles
            SET player2_end_pokemon_id = player2_pokemon_id
            WHERE player2_end_pokemon_id IS NULL
            """
        ).rowcount

        conn.commit()

        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(f"Foreign key violations after migration: {fk_errors}")

        total_edges = conn.execute("SELECT COUNT(*) FROM pokemon_evolutions").fetchone()[0]
        null_remaining = conn.execute(
            """
            SELECT COUNT(*) FROM battles
            WHERE player1_end_pokemon_id IS NULL OR player2_end_pokemon_id IS NULL
            """
        ).fetchone()[0]

    return {
        "inserted_edges": inserted_edges,
        "total_edges": total_edges,
        "p1_backfilled": p1_updated,
        "p2_backfilled": p2_updated,
        "null_remaining": null_remaining,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate pokemon.db for evolution tracking.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--no-backup", action="store_true")
    args = parser.parse_args(argv)

    result = migrate_evolutions(args.db, backup=not args.no_backup)
    print(f"Migration completed: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
