"""Evolution master data, graph traversal, and battle pokemon validation.

Implements the Plakoro evolution aggregation specification:
- Start pokemon must be a basic (たね) pokemon (not appearing as ``to_pokemon_id``).
- End pokemon must exist and be either the start pokemon itself or reachable
  from the start pokemon via one or more edges in ``pokemon_evolutions``.
"""

from __future__ import annotations

from collections import deque
from typing import Iterable


# Canonical direct evolution edges (from_pokemon_id, to_pokemon_id)
DEFAULT_EVOLUTION_EDGES: tuple[tuple[int, int], ...] = (
    (1, 24),   # フシギダネ -> フシギソウ
    (24, 25),  # フシギソウ -> フシギバナ
    (2, 26),   # ヒトカゲ -> リザード
    (26, 27),  # リザード -> リザードン
    (3, 28),   # ゼニガメ -> カメール
    (28, 29),  # カメール -> カメックス
)


class EvolutionValidationError(ValueError):
    """Raised when a start/end pokemon pair violates evolution rules."""


def normalize_edges(
    edges: Iterable[tuple[int, int] | dict[str, int]] | None,
) -> list[tuple[int, int]]:
    if edges is None:
        return list(DEFAULT_EVOLUTION_EDGES)
    result: list[tuple[int, int]] = []
    for edge in edges:
        if isinstance(edge, dict):
            result.append((int(edge["from_pokemon_id"]), int(edge["to_pokemon_id"])))
        else:
            result.append((int(edge[0]), int(edge[1])))
    return result


def build_evolution_graph(
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> dict[int, list[int]]:
    graph: dict[int, list[int]] = {}
    for src, dst in normalize_edges(edges):
        graph.setdefault(src, [])
        if dst not in graph[src]:
            graph[src].append(dst)
    return graph


def get_evolved_pokemon_ids(
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> set[int]:
    """Return pokemon IDs that appear as an evolution target (not basic/たね)."""
    return {dst for _, dst in normalize_edges(edges)}


def get_basic_pokemon_ids(
    all_pokemon_ids: Iterable[int],
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> set[int]:
    """Return pokemon IDs that are basic (たね) pokemon."""
    all_ids = {int(pid) for pid in all_pokemon_ids}
    return all_ids - get_evolved_pokemon_ids(edges)


def resolve_start_and_end_pokemon(
    pokemon_id: int | None,
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> tuple[int | None, int | None]:
    """Resolve a possibly evolved pokemon ID into (start_basic_id, end_id).

    If ``pokemon_id`` is an evolved form (e.g. リザードン=27), walks backward
    along ``to_pokemon_id -> from_pokemon_id`` to find its root basic pokemon
    (ヒトカゲ=2) and returns ``(2, 27)``. Basic pokemon return ``(id, id)``.
    """
    if pokemon_id is None:
        return None, None
    end_id = int(pokemon_id)
    parent_by_child: dict[int, int] = {}
    for src, dst in normalize_edges(edges):
        parent_by_child.setdefault(dst, src)

    cur = end_id
    visited: set[int] = {cur}
    while cur in parent_by_child:
        nxt = parent_by_child[cur]
        if nxt in visited:
            break
        visited.add(nxt)
        cur = nxt
    return cur, end_id


def get_reachable_end_pokemon_ids(
    start_pokemon_id: int,
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> list[int]:
    """Return ordered list of valid end pokemon IDs starting from ``start_pokemon_id``.

    Always begins with ``start_pokemon_id`` itself (no evolution), followed by
    all direct and multi-stage evolution targets in BFS order.
    """
    start_id = int(start_pokemon_id)
    graph = build_evolution_graph(edges)
    visited: list[int] = [start_id]
    seen: set[int] = {start_id}
    queue: deque[int] = deque([start_id])
    while queue:
        cur = queue.popleft()
        for nxt in graph.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                visited.append(nxt)
                queue.append(nxt)
    return visited


def build_evolution_options_map(
    all_pokemon_ids: Iterable[int],
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> dict[int, list[int]]:
    """Map each basic pokemon ID to its valid end pokemon IDs."""
    all_ids = {int(pid) for pid in all_pokemon_ids}
    edge_list = normalize_edges(edges)
    basic_ids = sorted(get_basic_pokemon_ids(all_ids, edge_list))
    return {
        pid: [eid for eid in get_reachable_end_pokemon_ids(pid, edge_list) if eid in all_ids]
        for pid in basic_ids
    }


def validate_battle_pokemon_pair(
    start_pokemon_id: int,
    end_pokemon_id: int | None,
    all_pokemon_ids: Iterable[int],
    edges: Iterable[tuple[int, int] | dict[str, int]] | None = None,
) -> tuple[int, int]:
    """Validate (start_pokemon_id, end_pokemon_id) per §4.3.

    Rules:
    1. Start pokemon must exist and be a basic (たね) pokemon.
    2. End pokemon ID must be provided (not None) and exist in pokemon master.
    3. End pokemon must equal start pokemon or be reachable along evolution edges.
    """
    all_ids = {int(pid) for pid in all_pokemon_ids}
    edge_list = normalize_edges(edges)
    start_id = int(start_pokemon_id)

    if start_id not in all_ids:
        raise EvolutionValidationError(f"開始時ポケモンID({start_id})が存在しません。")

    if start_id in get_evolved_pokemon_ids(edge_list):
        raise EvolutionValidationError(
            f"開始時ポケモンID({start_id})は進化ポケモンのため指定できません。たねポケモンを指定してください。"
        )

    if end_pokemon_id is None:
        raise EvolutionValidationError("終了時ポケモンIDは必須です。")

    end_id = int(end_pokemon_id)
    if end_id not in all_ids:
        raise EvolutionValidationError(f"終了時ポケモンID({end_id})が存在しません。")

    reachable = set(get_reachable_end_pokemon_ids(start_id, edge_list))
    if end_id not in reachable:
        raise EvolutionValidationError(
            f"終了時ポケモンID({end_id})は開始時ポケモンID({start_id})の進化経路上にありません。"
        )

    return start_id, end_id
