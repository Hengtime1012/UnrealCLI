"""The Unreal vocabulary: domains, verbs and asset naming conventions.

The data lives in ``data/lexicon.json`` so it can be reviewed and extended without
touching code. This module loads it and answers the questions the decision engine and
the graph builder ask:

* which domains does this request mention? (phrase matching on stemmed words)
* which kind of action is it? (verb classes)
* what class of asset does ``MI_Rock`` look like? (prefix conventions)
* which domain does this toolset or class belong to?
* does the request describe a situation with a known first step? (operations: "the mesh
  I have open" needs the tool that says what is open, whatever the topic)
* which steps does a request of this shape need besides its specialized tool? (operations
  with conditions: a change to an actor needs the generic property tools, a change to an
  asset ends with saving it, a Blueprint edit ends with compiling it)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .text import singular, split_identifier, stem, words

_DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "lexicon.json")


def _steps(raw: Any) -> list[list[str]]:
    """An operation's tools as steps: a name is a step of its own, a list is alternatives."""
    steps: list[list[str]] = []
    for item in raw or []:
        if isinstance(item, str) and item:
            steps.append([item])
        elif isinstance(item, list):
            options = [str(name) for name in item if isinstance(name, str) and name]
            if options:
                steps.append(options)
    return steps


def phrase_key(phrase: str) -> tuple[str, ...]:
    """A phrase as a tuple of stemmed words: the form action words are matched in."""
    return tuple(stem(word) for word in words(phrase))


def noun_key(phrase: str) -> tuple[str, ...]:
    """A phrase with only plurals removed: the stricter form concept phrases are matched in."""
    return tuple(singular(word) for word in words(phrase))


PLACES = ("first", "last")
# The conditions an operation can put on a decision. Each names a list; the decision passes
# when what it holds for that key is among the listed values (for a set, when they share
# one). "names" holds "unknown" when the request uses a name the index does not know (not
# one it gives to something new), and "placeable" when such a name looks like the kind of
# asset the project's levels place actors from (an actor may be labeled so). "unled" is
# checked by the router after ranking: no specialized tool clearly leads.
CONDITION_KEYS = ("intent", "access", "verbs", "subjects", "not_subjects", "names", "unled")


@dataclass
class Operation:
    """A situation that calls for particular tools whatever the topic ("the mesh I have open").

    ``steps`` holds one entry per step: the tools that can take it, preferred first (the
    router offers the first one the catalog has). ``tools`` is every tool named, flat.
    ``place`` says where the step goes: ``first`` leads the pack, ``last`` follows the best
    match (the usual closing step of the task). ``when`` holds conditions on the decision
    (see ``CONDITION_KEYS``); with patterns too, both must match.
    """

    name: str
    why: str = ""
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    steps: list[list[str]] = field(default_factory=list)
    when: dict[str, Any] = field(default_factory=dict)
    place: str = "first"
    notes: dict[str, str] = field(default_factory=dict)  # a short hint per tool, in place of ``why``


@dataclass
class Domain:
    id: str
    label: str = ""
    terms: list[str] = field(default_factory=list)
    anchors: list[str] = field(default_factory=list)
    toolsets: list[str] = field(default_factory=list)
    classes: list[str] = field(default_factory=list)
    prefixes: list[str] = field(default_factory=list)
    strong: list[str] = field(default_factory=list)  # single words that are unmistakably Unreal
    weak: list[str] = field(default_factory=list)  # multi-word terms that are ordinary developer talk
    generic: bool = False  # a topic every codebase has (source control, code): never grounds a request alone


class Lexicon:
    def __init__(self, data: dict[str, Any]) -> None:
        self.version = data.get("version", 0)
        self.domains: dict[str, Domain] = {}
        for domain_id, raw in (data.get("domains") or {}).items():
            self.domains[domain_id] = Domain(
                id=domain_id,
                label=raw.get("label", domain_id),
                terms=list(raw.get("terms") or []),
                anchors=list(raw.get("anchors") or []),
                toolsets=list(raw.get("toolsets") or []),
                classes=list(raw.get("classes") or []),
                prefixes=list(raw.get("prefixes") or []),
                strong=list(raw.get("strong") or []),
                weak=list(raw.get("weak") or []),
                generic=bool(raw.get("generic")),
            )
        self.verbs: dict[str, list[str]] = {key: list(value) for key, value in (data.get("verbs") or {}).items()}
        self.tool_verbs: dict[str, str] = {}
        for verb_class, names in (data.get("tool_verbs") or {}).items():
            for name in names:
                self.tool_verbs.setdefault(name, verb_class)
        self.asset_prefixes: dict[str, str] = dict(data.get("asset_prefixes") or {})
        self.fallback_tools: list[str] = list(data.get("fallback_tools") or [])
        generic = data.get("generic_tools") or {}
        self.generic_tools: dict[str, list[str]] = {key: list(generic.get(key) or []) for key in ("write", "read")}
        # ((stemmed words of the noun phrase), class), longest phrase first
        self.asset_nouns: list[tuple[tuple[str, ...], str]] = sorted(
            ((phrase_key(noun), str(class_name)) for noun, class_name in (data.get("asset_nouns") or {}).items() if noun != "about"),
            key=lambda item: -len(item[0]),
        )
        self.operations: dict[str, Operation] = {}
        for name, raw in (data.get("operations") or {}).items():
            if not isinstance(raw, dict):
                continue  # the "about" note
            patterns = []
            for pattern in raw.get("patterns") or []:
                try:
                    patterns.append(re.compile(pattern))
                except re.error:
                    continue  # a bad pattern in a hand-edited file must not break routing
            steps = _steps(raw.get("tools"))
            flat = list(dict.fromkeys(tool for step in steps for tool in step))
            when = {key: value for key, value in (raw.get("when") or {}).items() if key in CONDITION_KEYS} if isinstance(raw.get("when"), dict) else {}
            place = str(raw.get("place") or "first")
            notes = {str(key): str(value) for key, value in (raw.get("notes") or {}).items()} if isinstance(raw.get("notes"), dict) else {}
            self.operations[name] = Operation(name, str(raw.get("why") or ""), patterns, flat, steps, when, place if place in PLACES else "first", notes)
        # Words that may stand for the last part of a class name: "sphere collision" for
        # SphereComponent, the way the editor names shape components in its menus.
        self.class_name_words: dict[str, list[str]] = {
            str(part).lower(): [str(word).lower() for word in values]
            for part, values in (data.get("class_name_words") or {}).items()
            if part != "about" and isinstance(values, list)
        }
        # Tool name verbs for one particular kind of change: such a tool fits a request
        # only when the request names that change (or a synonym of it).
        self.specific_tool_verbs: frozenset[str] = frozenset(stem(str(word).lower()) for word in data.get("specific_tool_verbs") or [])
        # The tool that runs a script able to call other tools: several steps in one call.
        self.chain_tool: str = str(data.get("chain_tool") or "")
        # stemmed word -> stemmed words that tool descriptions tend to use for the same idea
        self.synonyms: dict[str, list[str]] = {
            stem(key): [stem(word) for value in values for word in words(value)]
            for key, values in (data.get("synonyms") or {}).items()
        }

        # phrase -> [(domain id, phrase length)], keyed by the phrase's first stemmed word
        self._domain_phrases: dict[str, list[tuple[tuple[str, ...], str]]] = {}
        for domain in self.domains.values():
            for term in domain.terms:
                key = noun_key(term)
                if key:
                    self._domain_phrases.setdefault(key[0], []).append((key, domain.id))
        # The subset of domain phrases that tie a request to the Unreal editor: multi-word
        # terms and the listed single words, minus those marked as ordinary developer talk.
        # A lexicon that marks nothing (an older or a test file) treats every term as strong.
        marked = any(domain.strong or domain.weak or domain.generic for domain in self.domains.values())
        self._strong_phrases: dict[str, list[tuple[tuple[str, ...], str]]] = {}
        for domain in self.domains.values():
            if domain.generic:
                continue
            weak = {noun_key(term) for term in domain.weak}
            strong = {noun_key(term) for term in domain.strong}
            for term in domain.terms:
                key = noun_key(term)
                if key and key not in weak and (not marked or len(key) >= 2 or key in strong):
                    self._strong_phrases.setdefault(key[0], []).append((key, domain.id))
        self._verb_phrases: dict[str, list[tuple[tuple[str, ...], str]]] = {}
        for verb_class, phrases in self.verbs.items():
            for phrase in phrases:
                key = phrase_key(phrase)
                if key:
                    self._verb_phrases.setdefault(key[0], []).append((key, verb_class))
        self._class_domains: dict[str, list[str]] = {}
        for domain in self.domains.values():
            for class_name in domain.classes:
                self._class_domains.setdefault(class_name.lower(), []).append(domain.id)
        # Longest prefix first so "SKM_" wins over "SK_" and "BPI_" over "BP_".
        self._prefixes = sorted(self.asset_prefixes.items(), key=lambda item: -len(item[0]))

    @classmethod
    def load(cls, path: str | None = None) -> "Lexicon":
        with open(path or _DEFAULT_PATH, encoding="utf-8") as handle:
            return cls(json.load(handle))

    @classmethod
    def empty(cls) -> "Lexicon":
        """A lexicon that knows nothing; used to measure what the vocabulary contributes."""
        return cls({})

    # -- request side ------------------------------------------------------------------

    @staticmethod
    def _match(tokens: list[str], table: dict[str, list[tuple[tuple[str, ...], str]]]) -> dict[str, float]:
        """Score labels by the phrases found, longest phrase first.

        A word already covered by a longer phrase of another label does not count again:
        in "behavior tree", "tree" must not also vote for terrain.
        """
        found: list[tuple[int, int, str, tuple[str, ...]]] = []  # (length, start, label, key)
        for index, first in enumerate(tokens):
            for key, label in table.get(first, ()):
                if tuple(tokens[index:index + len(key)]) == key:
                    found.append((len(key), index, label, key))
        found.sort(key=lambda item: (-item[0], item[1]))
        scores: dict[str, float] = {}
        claimed: dict[int, tuple[str, int]] = {}  # word position -> (label, phrase length) that covers it
        counted: set[tuple[tuple[str, ...], str]] = set()
        for length, start, label, key in found:
            span = range(start, start + length)
            if any(position in claimed and claimed[position][1] > length for position in span):
                continue
            for position in span:
                claimed.setdefault(position, (label, length))
            if (key, label) in counted:
                continue
            counted.add((key, label))
            scores[label] = scores.get(label, 0.0) + length ** 1.5
        return scores

    def match_domains(self, request_words: list[str]) -> dict[str, float]:
        """``{domain id: score}`` for domain phrases found in the request."""
        return self._match([singular(word) for word in request_words], self._domain_phrases)

    def strong_domains(self, request_words: list[str]) -> set[str]:
        """Domains named by a word or phrase that is unmistakably about the Unreal editor."""
        return set(self._match([singular(word) for word in request_words], self._strong_phrases))

    def asset_prefix(self, asset_name: str) -> str:
        """The naming prefix an asset name starts with (``MI_`` for ``MI_Rock``), or ""."""
        for prefix, _class_name in self._prefixes:
            if asset_name.startswith(prefix) and len(asset_name) > len(prefix):
                return prefix
        return ""

    def match_verbs(self, request_words: list[str]) -> dict[str, float]:
        """``{verb class: score}`` for action words found in the request."""
        return self._match([stem(word) for word in request_words], self._verb_phrases)

    def match_operations(self, text: str) -> list[str]:
        """Names of the operations whose patterns occur in ``text`` (lowercase, single spaces)."""
        return [name for name, operation in self.operations.items() if any(pattern.search(text) for pattern in operation.patterns)]

    @staticmethod
    def conditions_hold(when: dict[str, Any], facts: dict[str, Any]) -> bool:
        """Whether a decision's ``facts`` meet an operation's conditions.

        ``facts`` maps a condition key to a value (``intent``, ``access``) or a set (``verbs``,
        ``subjects``). A listed condition holds when the value is among the listed ones, or the
        set shares one with them; ``not_subjects`` holds when the subjects share none.
        """
        for key, wanted in when.items():
            if key == "unled":
                continue  # the router's to check, once the tools are ranked
            allowed = {str(item) for item in wanted} if isinstance(wanted, list) else {str(wanted)}
            if key == "not_subjects":
                if allowed & set(facts.get("subjects") or ()):
                    return False
                continue
            value = facts.get(key)
            present = set(value) if isinstance(value, (set, frozenset, list, tuple)) else {str(value or "")}
            if not allowed & present:
                return False
        return True

    def class_word_options(self, part: str) -> list[str]:
        """The words a class name's last part may be written as ("component": "collision", ...)."""
        return self.class_name_words.get(part, [part])

    def asset_kind_spans(self, request_words: list[str]) -> list[tuple[int, str]]:
        """``[(word position, class)]`` for asset kinds named in a request, in order.

        Longest phrase first, and a word belongs to one phrase only: "material instance"
        does not also count as "material".
        """
        stems = [stem(word) for word in request_words]
        taken: set[int] = set()
        found: list[tuple[int, str]] = []
        for key, class_name in self.asset_nouns:
            for index in range(len(stems) - len(key) + 1):
                span = range(index, index + len(key))
                if tuple(stems[index:index + len(key)]) == key and not taken.intersection(span):
                    taken.update(span)
                    found.append((index, class_name))
        return sorted(found)

    def asset_kinds(self, request_words: list[str]) -> list[str]:
        """Asset classes named by kind in a request ("how many level sequences" -> LevelSequence)."""
        ordered: list[str] = []
        for _index, class_name in self.asset_kind_spans(request_words):
            if class_name not in ordered:
                ordered.append(class_name)
        return ordered

    def prefix_class(self, asset_name: str) -> str | None:
        """The asset class a name's prefix conventionally implies (``MI_Rock`` -> MaterialInstanceConstant)."""
        for prefix, class_name in self._prefixes:
            if asset_name.startswith(prefix) and len(asset_name) > len(prefix):
                return class_name
        return None

    # -- catalog side ------------------------------------------------------------------

    def tool_verb_class(self, short_name: str) -> str | None:
        """The verb class of a tool, from the first word of its name (``SetParent`` -> modify)."""
        parts = split_identifier(short_name)
        return self.tool_verbs.get(parts[0]) if parts else None

    def domains_for_toolset(self, toolset_name: str) -> list[str]:
        lowered = toolset_name.lower()
        return [domain.id for domain in self.domains.values() if any(pattern.lower() in lowered for pattern in domain.toolsets)]

    def domains_for_class(self, class_name: str) -> list[str]:
        return list(self._class_domains.get(class_name.lower(), ()))

    def anchor_terms(self, domain_id: str) -> list[str]:
        domain = self.domains.get(domain_id)
        return [stem(word) for anchor in (domain.anchors if domain else []) for word in words(anchor)]
