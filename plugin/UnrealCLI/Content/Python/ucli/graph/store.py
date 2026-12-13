"""The knowledge graph: typed nodes and edges in one SQLite file, plus a term index.

Why SQLite: it ships with every Python (including the one inside the Unreal editor), it
handles a project with hundreds of thousands of assets, traversals are recursive CTEs,
and a prompt hook can open the file and answer in a few milliseconds without loading
the whole graph into memory.

Node kinds
    ``toolset``, ``tool``, ``class`` (Unreal classes), ``type`` (structs and enums used
    by tools), ``domain`` (a concept such as "material" or "niagara"), ``asset``,
    ``skill``.

Edge kinds (``src -> dst``)
    ``has_tool``      toolset -> tool
    ``takes``         tool -> class | type   (an input parameter is a reference to it)
    ``returns``       tool -> class | type
    ``mentions``      tool -> tool           (its description names the other tool)
    ``in_domain``     toolset | class | skill -> domain
    ``is_a``          class -> class (superclass), asset -> class
    ``child_of``      asset -> class         (a Blueprint's parent class)
    ``depends_on``    asset -> asset

The ``terms`` table is an inverted index over tool, toolset, asset and skill text; it is
what BM25 ranking reads.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import urllib.parse
from dataclasses import dataclass
from typing import Any, Iterable, Iterator

from ..text import normalize_name

SCHEMA_VERSION = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS nodes(
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    norm TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    UNIQUE(kind, key)
);
CREATE INDEX IF NOT EXISTS nodes_norm ON nodes(kind, norm);
CREATE TABLE IF NOT EXISTS edges(
    src INTEGER NOT NULL,
    kind TEXT NOT NULL,
    dst INTEGER NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY(src, kind, dst)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS edges_in ON edges(dst, kind, src);
CREATE TABLE IF NOT EXISTS terms(
    scope TEXT NOT NULL,
    term TEXT NOT NULL,
    node INTEGER NOT NULL,
    tf REAL NOT NULL,
    PRIMARY KEY(scope, term, node)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS docs(
    node INTEGER NOT NULL,
    scope TEXT NOT NULL,
    length REAL NOT NULL,
    PRIMARY KEY(scope, node)
) WITHOUT ROWID;
"""

BM25_K1 = 1.2
BM25_B = 0.75


@dataclass
class Node:
    id: int
    kind: str
    key: str
    name: str
    data: dict[str, Any]

    def __hash__(self) -> int:
        return self.id


def readonly_uri(path: str) -> str:
    """A SQLite URI that opens an existing file read-only and never creates one.

    The path is percent-encoded. Pasted raw into a ``file:`` URI, a ``#`` or ``?`` in a
    folder name ends the path, so SQLite opens (and creates) a different file, and ``%xx``
    is decoded into another name.
    """
    absolute = os.path.abspath(path).replace(os.sep, "/")
    if not absolute.startswith("/"):
        absolute = "/" + absolute  # C:/Game -> /C:/Game: SQLite drops the slash before a drive letter
    return "file://" + urllib.parse.quote(absolute, safe="/:") + "?mode=ro"


class Graph:
    """A knowledge graph backed by SQLite. Use ``Graph()`` for an in-memory graph."""

    def __init__(self, path: str = ":memory:", readonly: bool = False) -> None:
        self.path = path
        if readonly and path != ":memory:":
            self.db = sqlite3.connect(readonly_uri(path), uri=True)
        else:
            self.db = sqlite3.connect(path)
            self.db.executescript(_SCHEMA)
            self.db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
        self.db.row_factory = sqlite3.Row
        self._scope_stats: dict[str, tuple[int, float]] = {}

    def close(self) -> None:
        try:
            self.db.commit()
        except sqlite3.Error:
            pass  # a read-only connection has nothing to commit
        self.db.close()

    def __enter__(self) -> "Graph":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def commit(self) -> None:
        self.db.commit()

    # -- meta --------------------------------------------------------------------------

    def set_meta(self, key: str, value: Any) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, json.dumps(value)))

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    # -- nodes -------------------------------------------------------------------------

    def add_node(self, kind: str, key: str, name: str = "", data: dict[str, Any] | None = None) -> int:
        """Insert or update a node and return its id."""
        name = name or key
        payload = json.dumps(data or {}, separators=(",", ":"), ensure_ascii=False)
        self.db.execute(
            "INSERT INTO nodes(kind, key, name, norm, data) VALUES(?, ?, ?, ?, ?) "
            "ON CONFLICT(kind, key) DO UPDATE SET name = excluded.name, norm = excluded.norm, data = excluded.data",
            (kind, key, name, normalize_name(name), payload),
        )
        row = self.db.execute("SELECT id FROM nodes WHERE kind = ? AND key = ?", (kind, key)).fetchone()
        return int(row["id"])

    def ensure_node(self, kind: str, key: str, name: str = "", data: dict[str, Any] | None = None) -> int:
        """Return the id of an existing node, creating it (without overwriting) if missing."""
        row = self.db.execute("SELECT id FROM nodes WHERE kind = ? AND key = ?", (kind, key)).fetchone()
        if row is not None:
            return int(row["id"])
        return self.add_node(kind, key, name, data)

    @staticmethod
    def _node(row: sqlite3.Row) -> Node:
        return Node(int(row["id"]), row["kind"], row["key"], row["name"], json.loads(row["data"] or "{}"))

    def node(self, kind: str, key: str) -> Node | None:
        row = self.db.execute("SELECT * FROM nodes WHERE kind = ? AND key = ?", (kind, key)).fetchone()
        return self._node(row) if row else None

    def node_by_id(self, node_id: int) -> Node | None:
        row = self.db.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return self._node(row) if row else None

    def nodes_by_ids(self, node_ids: Iterable[int]) -> dict[int, Node]:
        ids = list(dict.fromkeys(int(i) for i in node_ids))
        out: dict[int, Node] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(f"SELECT * FROM nodes WHERE id IN ({marks})", chunk):
                out[int(row["id"])] = self._node(row)
        return out

    def nodes(self, kind: str) -> Iterator[Node]:
        for row in self.db.execute("SELECT * FROM nodes WHERE kind = ? ORDER BY key", (kind,)):
            yield self._node(row)

    def find_by_name(self, kind: str, name: str) -> list[Node]:
        """Nodes of a kind whose name matches ignoring case and separators."""
        rows = self.db.execute("SELECT * FROM nodes WHERE kind = ? AND norm = ? ORDER BY key", (kind, normalize_name(name)))
        return [self._node(row) for row in rows]

    def count(self, kind: str) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM nodes WHERE kind = ?", (kind,)).fetchone()[0])

    # -- edges -------------------------------------------------------------------------

    def add_edge(self, src: int, kind: str, dst: int, weight: float = 1.0) -> None:
        """Insert an edge; when it exists the larger weight wins."""
        self.db.execute(
            "INSERT INTO edges(src, kind, dst, weight) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(src, kind, dst) DO UPDATE SET weight = MAX(weight, excluded.weight)",
            (src, kind, dst, float(weight)),
        )

    def out_edges(self, node_id: int, kinds: Iterable[str] | None = None) -> list[tuple[str, int, float]]:
        """``(edge kind, destination id, weight)`` for edges leaving a node."""
        return self._edges("src", "dst", node_id, kinds)

    def in_edges(self, node_id: int, kinds: Iterable[str] | None = None) -> list[tuple[str, int, float]]:
        """``(edge kind, source id, weight)`` for edges arriving at a node."""
        return self._edges("dst", "src", node_id, kinds)

    def _edges(self, here: str, there: str, node_id: int, kinds: Iterable[str] | None) -> list[tuple[str, int, float]]:
        sql = f"SELECT kind, {there} AS other, weight FROM edges WHERE {here} = ?"
        params: list[Any] = [node_id]
        if kinds is not None:
            kinds = list(kinds)
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            params.extend(kinds)
        return [(row["kind"], int(row["other"]), float(row["weight"])) for row in self.db.execute(sql, params)]

    def closure(
        self,
        start_ids: Iterable[int],
        kinds: Iterable[str],
        direction: str = "out",
        max_depth: int = 8,
    ) -> dict[int, int]:
        """Every node reachable from ``start_ids`` along the given edge kinds.

        Returns ``{node id: depth}`` with the start nodes at depth 0. ``direction`` is
        ``"out"`` (follow src -> dst) or ``"in"`` (follow dst -> src).
        """
        starts = list(dict.fromkeys(int(i) for i in start_ids))
        kinds = list(kinds)
        if not starts or not kinds:
            return {node_id: 0 for node_id in starts}
        here, there = ("src", "dst") if direction == "out" else ("dst", "src")
        start_marks = ",".join("?" * len(starts))
        kind_marks = ",".join("?" * len(kinds))
        sql = f"""
            WITH RECURSIVE reach(id, depth) AS (
                SELECT id, 0 FROM nodes WHERE id IN ({start_marks})
                UNION
                SELECT e.{there}, reach.depth + 1
                FROM edges e JOIN reach ON e.{here} = reach.id
                WHERE e.kind IN ({kind_marks}) AND reach.depth < ?
            )
            SELECT id, MIN(depth) AS depth FROM reach GROUP BY id
        """
        rows = self.db.execute(sql, [*starts, *kinds, max_depth])
        return {int(row["id"]): int(row["depth"]) for row in rows}

    # -- term index and BM25 -----------------------------------------------------------

    def index_terms(self, scope: str, node_id: int, weighted_terms: dict[str, float]) -> None:
        """Replace the indexed terms of one document (``weighted_terms`` maps term -> tf)."""
        # A document has terms only if it has a docs row, and that row is a key lookup. The
        # delete is not: the terms key starts with the term, so finding one document's rows
        # walks every row of the scope. Skipping it for new documents keeps a build linear.
        if self.db.execute("SELECT 1 FROM docs WHERE scope = ? AND node = ?", (scope, node_id)).fetchone() is not None:
            self.db.execute("DELETE FROM terms WHERE scope = ? AND node = ?", (scope, node_id))
        self.db.executemany(
            "INSERT INTO terms(scope, term, node, tf) VALUES(?, ?, ?, ?)",
            [(scope, term, node_id, float(tf)) for term, tf in weighted_terms.items() if tf > 0],
        )
        self.db.execute(
            "INSERT OR REPLACE INTO docs(node, scope, length) VALUES(?, ?, ?)",
            (node_id, scope, float(sum(weighted_terms.values()))),
        )
        self._scope_stats.pop(scope, None)

    def scope_stats(self, scope: str) -> tuple[int, float]:
        """``(document count, average document length)`` for a scope."""
        cached = self._scope_stats.get(scope)
        if cached is None:
            row = self.db.execute("SELECT COUNT(*) AS n, COALESCE(AVG(length), 0) AS avg FROM docs WHERE scope = ?", (scope,)).fetchone()
            cached = (int(row["n"]), float(row["avg"]))
            self._scope_stats[scope] = cached
        return cached

    def search(self, scope: str, query: dict[str, float] | Iterable[str], limit: int = 50) -> list[tuple[int, float]]:
        """BM25-rank the documents of a scope for weighted query terms.

        ``query`` maps term -> weight (or is a plain list of terms, each weight 1).
        Returns ``(node id, score)`` pairs, best first.
        """
        weights = dict(query) if isinstance(query, dict) else {term: 1.0 for term in query}
        weights = {term: weight for term, weight in weights.items() if weight > 0}
        if not weights:
            return []
        count, average = self.scope_stats(scope)
        if count == 0:
            return []
        marks = ",".join("?" * len(weights))
        postings: dict[str, list[tuple[int, float]]] = {}
        for row in self.db.execute(f"SELECT term, node, tf FROM terms WHERE scope = ? AND term IN ({marks})", [scope, *weights]):
            postings.setdefault(row["term"], []).append((int(row["node"]), float(row["tf"])))
        if not postings:
            return []
        lengths: dict[int, float] = {}
        needed = {node for entries in postings.values() for node, _ in entries}
        ids = list(needed)
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for row in self.db.execute(
                f"SELECT node, length FROM docs WHERE scope = ? AND node IN ({','.join('?' * len(chunk))})", [scope, *chunk]
            ):
                lengths[int(row["node"])] = float(row["length"])
        scores: dict[int, float] = {}
        for term, entries in postings.items():
            idf = math.log(1.0 + (count - len(entries) + 0.5) / (len(entries) + 0.5))
            weight = weights[term]
            for node, tf in entries:
                norm = BM25_K1 * (1.0 - BM25_B + BM25_B * lengths.get(node, average) / (average or 1.0))
                scores[node] = scores.get(node, 0.0) + weight * idf * tf * (BM25_K1 + 1.0) / (tf + norm)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        return ranked[:limit] if limit else ranked

    def document_frequency(self, scope: str, term: str) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM terms WHERE scope = ? AND term = ?", (scope, term)).fetchone()[0])

    # -- summary -----------------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        nodes = {row["kind"]: int(row["n"]) for row in self.db.execute("SELECT kind, COUNT(*) AS n FROM nodes GROUP BY kind")}
        edges = {row["kind"]: int(row["n"]) for row in self.db.execute("SELECT kind, COUNT(*) AS n FROM edges GROUP BY kind")}
        return {"nodes": nodes, "edges": edges, "schema_version": self.get_meta("schema_version")}

    def clear_kind(self, kind: str) -> None:
        """Remove every node of a kind with its edges and indexed terms."""
        ids = "SELECT id FROM nodes WHERE kind = ?"
        self.db.execute(f"DELETE FROM edges WHERE src IN ({ids}) OR dst IN ({ids})", (kind, kind))
        self.db.execute(f"DELETE FROM terms WHERE node IN ({ids})", (kind,))
        self.db.execute(f"DELETE FROM docs WHERE node IN ({ids})", (kind,))
        self.db.execute("DELETE FROM nodes WHERE kind = ?", (kind,))
        self._scope_stats.clear()
