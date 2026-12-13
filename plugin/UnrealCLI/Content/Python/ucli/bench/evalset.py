"""The routing eval set: loading, validating and hashing.

One JSON object per line::

    {"id": "w2-014", "text": "make the damage sparks last longer", "slice": "single",
     "asset_reference": "described", "assets": ["NS_Damage"], "split": "test",
     "expected_route": "tools", "gold_any": ["<full tool name>", ...], "gold_all": [],
     "gold_fallback": [], "access": "write", "no_native_tool": false}

``gold_any`` lists tools that are each a correct FIRST call (any one is a hit).
``gold_all`` lists every distinct tool a multi-step request needs. ``gold_fallback`` lists
generic tools that would work less directly. Requests were written by people (or agents)
who never saw the tool catalog; labels were assigned afterward from the catalog.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


@dataclass
class EvalItem:
    id: str
    text: str
    slice: str = "single"
    split: str = "dev"
    writer: str = ""
    asset_reference: str = "none"
    assets: list[str] = field(default_factory=list)
    expected_route: str = "tools"
    gold_any: list[str] = field(default_factory=list)
    gold_all: list[str] = field(default_factory=list)
    gold_fallback: list[str] = field(default_factory=list)
    access: str = "none"
    no_native_tool: bool = False
    confidence: str = ""
    goal: str = ""
    note: str = ""
    exposed: bool = False  # a held-out item whose text was seen while tuning; reported separately

    @property
    def needs_tools(self) -> bool:
        """Scored for retrieval: a tool is expected and at least one specialized tool exists."""
        return self.expected_route in ("tools", "graph") and bool(self.gold_any)

    @property
    def multi_step(self) -> bool:
        return len(self.gold_all) >= 2

    @property
    def needed(self) -> list[str]:
        """The tools the task needs before it can be done: all of them if it is multi-step."""
        return list(self.gold_all) if self.multi_step else list(self.gold_any[:1])

    def satisfied_by(self, available: set[str], key: Callable[[str], str | None] = lambda name: name) -> bool:
        """Can the task go ahead with these tools, with no more discovery?

        A multi-step task needs every tool the labelers listed. A single-step task needs
        any one of the tools they accepted as a correct first call. ``key`` maps a tool
        name to the identity used in ``available`` (clones of one function share one).
        """
        if self.multi_step:
            return all(key(name) in available for name in self.gold_all)
        return any(key(name) in available for name in (self.gold_any or self.gold_fallback))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvalItem":
        known = {name for name in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{key: value for key, value in data.items() if key in known})


def load_items(path: str, split: str = "all") -> list[EvalItem]:
    items: list[EvalItem] = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            item = EvalItem.from_dict(json.loads(line))
            if split in ("all", item.split):
                items.append(item)
    return items


def file_hash(path: str) -> str:
    """Short content hash, recorded with every result so a table names the data it used.

    CRLF is read as LF before hashing, so a checkout that converted line endings (Git on
    Windows with ``core.autocrlf``) gives the same hash as the file in the repository. A
    file that already uses LF hashes exactly as it did before this rule existed.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


def provenance() -> dict[str, Any]:
    """What produced a result: the package version and digests of the vocabulary and code.

    A results file without this cannot be tied to the rules that made it, and the
    vocabulary is exactly the part that gets tuned. ``rules`` are the files that decide
    what a pack holds; ``measurement`` are the ones that build the graph and compute the
    numbers, so a result made before a fix to either can be told from one made after.
    """
    from .. import __version__
    from ..lexicon import _DEFAULT_PATH, Lexicon

    lexicon = Lexicon.load()
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def digests(names: tuple[str, ...]) -> dict[str, str]:
        return {name: file_hash(os.path.join(package, *name.split("/"))) for name in names}

    return {
        "ucli_version": __version__,
        "lexicon_version": lexicon.version,
        "lexicon_sha256_16": file_hash(_DEFAULT_PATH),
        "rules_sha256_16": digests(("decision.py", "router.py", "pack.py", "answers.py")),
        "measurement_sha256_16": digests(("bench/routing.py", "bench/costmodel.py", "bench/evalset.py", "graph/build.py", "graph/query.py", "hook.py", "cost.py")),
    }


def summarize(items: Iterable[EvalItem]) -> dict[str, Any]:
    items = list(items)
    slices: dict[str, int] = {}
    routes: dict[str, int] = {}
    for item in items:
        slices[item.slice] = slices.get(item.slice, 0) + 1
        routes[item.expected_route] = routes.get(item.expected_route, 0) + 1
    return {
        "items": len(items),
        "scored_for_retrieval": sum(1 for item in items if item.needs_tools),
        "exposed": sum(1 for item in items if item.exposed),
        "no_native_tool": sum(1 for item in items if item.no_native_tool),
        "slices": dict(sorted(slices.items())),
        "expected_routes": dict(sorted(routes.items())),
    }
