"""The router: decision -> knowledge graph retrieval -> context pack.

Ranking combines evidence a flat text search cannot see:

``text``
    BM25 over tool documents (names split on case, descriptions, parameter names).
``toolset prior``
    BM25 over whole toolsets, so a tool inherits the vocabulary of its neighbors.
``domain``
    The lexicon maps request words to a domain ("HUD" -> ui) and the graph maps the
    domain to toolsets. This is how words that appear in no tool description still route.
``entity grounding``
    A named asset is resolved in the graph, its class and superclasses are walked, and
    the toolsets whose tools take one of those classes are preferred. "Tint MI_Rock"
    finds the material-instance tools although the request shares no word with them.
``verb and access``
    A request to change something prefers tools that change things.
``companions``
    If a chosen tool needs a handle (a node reference, a pin id) that only another tool
    returns, the producer is added. A tool named in a chosen tool's description is too.
    Before a change, the toolset's overview reader is added: read, then write.
``operations``
    Some situations have a known first step whatever the topic: "the mesh I have open"
    needs the tool that says what is open, "every static mesh in the project" needs the
    asset search. Some task shapes have known further steps: a change to an actor needs the
    generic property tools when no specialized tool covers it, a new or changed asset is
    saved, a Blueprint edit is compiled. The lexicon lists these, with the conditions under
    which they apply, and the tools they call for; they are kept ahead of weak text matches.
``where the words match``
    A word a tool's text only shows as an example value ("e.g. "Lighting"") is weak
    evidence: it counts for a fraction of a word in the tool's name or description.
``clauses`` (off by default)
    A request that asks for several things can be split, each part ranked on its own and
    the lists interleaved, so one long clause cannot crowd out the others. On the dev
    split this did not put more of the needed tools into packs, so it ships switched off
    and the benchmark reports it as a variant.

Every signal can be switched off in ``RouterConfig``; the benchmark uses that to measure
what each one contributes.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .decision import ROUTE_DIRECT, ROUTE_DISCOVER, ROUTE_GRAPH, ROUTE_PACK, Decision, DecisionEngine
from .graph import query
from .graph.build import SCOPE_SKILL, SCOPE_TOOL, SCOPE_TOOLSET
from .graph.store import Graph, Node
from .lexicon import Lexicon
from .text import split_identifier, stem, strip_negated, terms, words
from .tokens import EstimatingCounter, TokenCounter

# A resolver for names the index does not know: the names as written in, a description of
# each one it knows out (see ``Router.route``).
Resolver = Callable[[list[str]], Mapping[str, Mapping[str, Any]]]

ALWAYS_ADDRESSABLE = frozenset({"Object", "Actor", "World", "Class", "ActorComponent", "SceneComponent", "Level", "Blueprint"})
OPPOSITE_VERBS = {"create": "delete", "delete": "create", "connect": "disconnect", "disconnect": "connect"}
CHANGE_VERBS = frozenset({"create", "delete", "modify", "connect", "disconnect"})
# Retrieval confidence under which the pack is widened and the generic fallbacks are added.
# Set on the dev split for the scale of _retrieval_confidence: below it, misses are far more
# common than above it, while few packs that already hold the right tool grow.
UNSURE_BELOW = 0.5
MAX_QUERY_TERMS = 96
# A word said twice may matter more; said two hundred times (a pasted repeat), it does not
# matter a hundred times more and must not drown the rest of the request.
MAX_TERM_WEIGHT = 2.0
_CAMEL_NAME_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+(?![A-Za-z0-9_])")
# Name parts that mark a tool as the overview of an asset ("GetSystemSummary", "GetGraphStructure").
INSPECTOR_WORDS = frozenset({"summary", "structure", "overview", "topology", "hierarchy", "describe", "outline"})
# The grounding reasons rank() writes: "takes MaterialInstanceConstant", "toolset works on Object".
_CLASS_REASON_RE = re.compile(r"^(?:takes|toolset works on) (\S+)$")
# What part of a tool's text counts as an example rather than as what the tool does: quoted
# values, "(e.g. ...)" lists and "for example ..." clauses. A word that only appears there is
# weak evidence ("Lighting" in a folder tool's example path). "such as gloss" in "a finish
# value such as gloss" says what the tool works on, and is not one.
_EXAMPLE_RE = re.compile(
    r'"[^"\n]{0,160}"'
    r"|(?<![A-Za-z0-9])'[^'\n]{1,80}'(?![A-Za-z0-9])"
    r"|`[^`\n]{0,160}`"
    r"|\((?:e\.g\.|eg\.|e\.g,|i\.e\.|for example|for instance)[^)]{0,300}\)"
    r"|\b(?:for example|for instance|e\.g\.)[^.;\n]{0,300}",
    re.IGNORECASE,
)
EXAMPLE_WEIGHT = 0.15  # what a word found only in a tool's examples counts for, against one in its name or text
EXAMPLE_CANDIDATES = 80  # how many of the best text matches are checked for words that only match examples
# A specialized tool for the change "leads" when it takes a class this specific: one most
# tools do not take (Actor and Object are taken by hundreds).
SPECIALIZED_CLASS = 0.4
PLACE_FIRST, PLACE_LAST = "first", "last"
MAX_CLOSING_TOOLS = 6
# A confident ranking keeps the tools that score at least this share of the best one.
CONFIDENT_AT = 0.75
CONFIDENT_SHARE = 0.55
MIN_PRIMARIES = 2


def _is_evidence(reason: str) -> bool:
    """A ranking reason that says something about the request: not a class every object has."""
    found = _CLASS_REASON_RE.match(reason)
    return not (found and found.group(1) in query.GENERIC_CLASSES)



@dataclass
class RouterConfig:
    """Weights of the ranking formula.

    ``score = (floor + text) * (1 + context) * verb_factor`` where ``text`` is the
    normalized BM25 score of the tool and ``context`` says how well the tool's toolset
    fits the request: ``w_toolset_prior * prior + w_domain * domain + w_entity * entity
    + w_direct * direct``. Context multiplies text instead of adding to it, so a tool
    still has to match what was asked; being in the right toolset is not enough.
    """

    text_floor: float = 0.12  # lets a tool with no text match appear on context alone
    w_toolset_prior: float = 0.6
    w_domain: float = 0.8
    w_entity: float = 0.9  # the toolset has tools that take the named asset's class
    w_direct: float = 0.35  # this tool itself takes that class
    w_verb: float = 0.25
    w_specific: float = 0.3  # a tool named for one kind of change ("Rename...") that the request does not ask for
    w_access: float = 0.2
    w_expand: float = 0.5  # weight of lexicon anchor terms added to the query
    w_synonym: float = 0.45  # weight of lexicon synonyms added to the query
    w_head: float = 0.5  # extra weight on the first words of a request: the verb and its object
    head_terms: int = 3
    candidates: int = 200
    max_companions: int = 3
    companion_sources: int = 3
    max_operation_tools: int = 3
    max_clauses: int = 5
    use_lexicon: bool = True
    use_toolset_prior: bool = True
    use_entities: bool = True
    use_verbs: bool = True
    use_companions: bool = True
    use_operations: bool = True
    use_generic_tools: bool = True  # the catch-all property tools ride along at the end of a pack
    use_clauses: bool = False  # ranked per clause and interleaved; did not help on the dev split, so off by default
    use_inspector: bool = True
    use_fields: bool = True  # a word a tool only shows as an example counts for less than one in its name or text

    @classmethod
    def lexical_only(cls) -> "RouterConfig":
        """Plain BM25 over tool documents: the baseline every other signal must beat."""
        return cls(
            w_head=0.0,
            use_fields=False,
            use_lexicon=False,
            use_toolset_prior=False,
            use_entities=False,
            use_verbs=False,
            use_companions=False,
            use_operations=False,
            use_generic_tools=False,
            use_clauses=False,
            use_inspector=False,
        )


@dataclass
class RankedTool:
    node: Node
    score: float
    role: str = "primary"  # primary | context | companion | fallback
    why: list[str] = field(default_factory=list)
    essential: bool = False  # a step the task needs: the token budget sheds its detail but never drops it

    @property
    def name(self) -> str:
        return self.node.key


@dataclass
class RouteResult:
    decision: Decision
    tools: list[RankedTool] = field(default_factory=list)
    ranking: list[RankedTool] = field(default_factory=list)  # the full ranked list, before the cut
    skills: list[Node] = field(default_factory=list)
    answer: Any = None  # ucli.answers.GraphAnswer when the graph answered the question
    pack: str = ""
    pack_tokens: int = 0
    retrieval_confidence: float = 0.0
    abstain: bool = False  # nothing reliable to offer: callers should inject nothing
    elapsed_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.as_dict(),
            "abstain": self.abstain,
            "tools": [{"name": tool.name, "score": round(tool.score, 3), "role": tool.role, "why": tool.why} for tool in self.tools],
            "skills": [skill.key for skill in self.skills],
            "answer": self.answer.as_dict() if self.answer is not None else None,
            "pack_tokens": self.pack_tokens,
            "retrieval_confidence": round(self.retrieval_confidence, 2),
            "elapsed_ms": round(self.elapsed_ms, 2),
        }


class Router:
    def __init__(
        self,
        graph: Graph,
        lexicon: Lexicon | None = None,
        config: RouterConfig | None = None,
        counter: TokenCounter | None = None,
    ) -> None:
        self.graph = graph
        self.config = config or RouterConfig()
        self.lexicon = lexicon if lexicon is not None else Lexicon.load()
        self.counter = counter or EstimatingCounter()
        # The decision engine always sees the full lexicon; switching the lexicon off in
        # the config only removes it from retrieval, so ablations compare like with like.
        self.engine = DecisionEngine(self.lexicon, graph)
        self._domain_toolsets: dict[str, set[str]] | None = None
        self._addressable: set[str] | None = None
        self._specificity: dict[str, float] = {}
        self._inspectors: dict[str, list[Any]] = {}
        self._content: dict[int, frozenset[str]] = {}  # per tool: the terms of its text outside examples
        self._toolset_content: dict[str, frozenset[str]] = {}
        self.schema_mode = "signature"  # or "json": exact input schemas instead of compact signatures
        self.max_pack_chars = 0  # hard character cap on a pack (0 = token budget only)

    # -- helpers -----------------------------------------------------------------------

    def _toolsets_of_domain(self, domain_id: str) -> set[str]:
        # Read from the lexicon, not from the index: editing the vocabulary takes effect
        # on the next request, with no re-index.
        if self._domain_toolsets is None:
            table: dict[str, set[str]] = {}
            for node in self.graph.nodes("toolset"):
                for name in self.lexicon.domains_for_toolset(node.key):
                    table.setdefault(name, set()).add(node.key)
            self._domain_toolsets = table
        return self._domain_toolsets.get(domain_id, set())

    def _addressable_classes(self) -> set[str]:
        """Classes a caller can name by path: asset classes, plus a few engine basics."""
        if self._addressable is None:
            names = set(ALWAYS_ADDRESSABLE)
            for domain in self.lexicon.domains.values():
                names.update(domain.classes)
            names.update(self.lexicon.asset_prefixes.values())
            rows = self.graph.db.execute(
                "SELECT DISTINCT c.key FROM edges e JOIN nodes a ON a.id = e.src JOIN nodes c ON c.id = e.dst "
                "WHERE e.kind = 'is_a' AND a.kind = 'asset' AND c.kind = 'class'"
            )
            for row in rows:
                for name, _depth in query.class_ancestors(self.graph, row[0]):
                    names.add(name)
            self._addressable = names
        return self._addressable

    def _class_specificity(self, class_name: str) -> float:
        """1.0 for a class few tools take, falling toward 0.25 for hub classes."""
        cached = self._specificity.get(class_name)
        if cached is None:
            node = self.graph.node("class", class_name)
            degree = len(self.graph.in_edges(node.id, ["takes", "takes_class"])) if node else 0
            cached = 1.0 / (1.0 + math.log(1.0 + degree / 12.0))
            self._specificity[class_name] = cached
        return cached

    def _content_terms(self, node: Node) -> frozenset[str]:
        """The terms of a tool's own text with its examples left out.

        Its name, its toolset's name and description, its description, its parameter names
        and descriptions and the classes it takes, all without quoted values, "e.g." lists and
        enumeration values. A word of the tool's indexed document that is not here appears
        only in an example.
        """
        cached = self._content.get(node.id)
        if cached is not None:
            return cached
        data = node.data
        found: set[str] = set()

        def identifier(text: str) -> None:
            found.update(stem(part) for part in split_identifier(text))

        identifier(str(data.get("short") or node.name))
        toolset_name = str(data.get("toolset") or "")
        if toolset_name not in self._toolset_content:
            toolset = self.graph.node("toolset", toolset_name)
            text = str(toolset.data.get("description") or "") if toolset else ""
            own = set(terms(_EXAMPLE_RE.sub(" ", text)))
            own.update(stem(part) for part in split_identifier(toolset_name))
            self._toolset_content[toolset_name] = frozenset(own)
        found |= self._toolset_content[toolset_name]
        found.update(terms(_EXAMPLE_RE.sub(" ", str(data.get("description") or ""))))
        schema_in = data.get("input")
        properties = schema_in.get("properties") if isinstance(schema_in, dict) else None
        for name, schema in properties.items() if isinstance(properties, dict) else ():
            identifier(str(name))
            if not isinstance(schema, dict):
                continue
            text = _EXAMPLE_RE.sub(" ", str(schema.get("description") or ""))
            enum = schema.get("enum")
            values = [str(value) for value in enum if isinstance(value, str)] if isinstance(enum, list) else []
            if values:
                text = re.sub(r"\b(?:" + "|".join(re.escape(value) for value in sorted(values, key=len, reverse=True)) + r")\b", " ", text)
            found.update(terms(text))
        for _kind, target, _weight in self.graph.out_edges(node.id, ["takes", "takes_class"]):
            other = self.graph.node_by_id(target)
            if other is not None:
                identifier(other.key)
        cached = frozenset(found)
        self._content[node.id] = cached
        return cached

    def _text_scores(self, weights: dict[str, float]) -> dict[int, float]:
        """BM25 over tool documents, normalized to the best tool.

        A word a tool only shows as an example or as one of a parameter's allowed values
        counts at ``EXAMPLE_WEIGHT``, unless the request also names what the tool is about (a
        word of its name besides the leading verb): "switch the viewport to the Nanite
        overdraw view" asks for a value of the view-mode tool, "add a point light" does not.
        """
        cfg = self.config
        hits = query.bm25_contributions(self.graph, SCOPE_TOOL, weights, limit=cfg.candidates)
        if not hits:
            return {}
        if cfg.use_fields:
            checked = self.graph.nodes_by_ids(node_id for node_id, _score, _parts in hits[:EXAMPLE_CANDIDATES])
            own_words = {term for term, weight in weights.items() if weight >= 1.0}
            adjusted: dict[int, float] = {}
            for node_id, score, parts in hits:
                node = checked.get(node_id)
                if node is None:
                    adjusted[node_id] = score
                    continue
                named = [stem(part) for part in split_identifier(str(node.data.get("short") or node.name))]
                if named and named[0] not in self.lexicon.specific_tool_verbs:
                    named = named[1:]  # "Set", "Get", "Add": every tool of a kind says so
                if own_words & set(named):
                    adjusted[node_id] = score
                    continue
                own = self._content_terms(node)
                adjusted[node_id] = sum(share * (1.0 if term in own else EXAMPLE_WEIGHT) for term, share in parts.items())
        else:
            adjusted = {node_id: score for node_id, score, _parts in hits}  # plain BM25, as the baseline is defined
        top = max(adjusted.values())
        return {node_id: score / top for node_id, score in adjusted.items()} if top > 0 else {}

    def _asked_words(self, decision: Decision) -> set[str]:
        """The request's own terms with their synonyms, names left out: what a tool name must
        share with the request to count as asked for (not the topic's anchor words)."""
        text = decision.request
        for entity in sorted(decision.entities, key=lambda item: -len(item.text)):
            if entity.exact:
                text = text.replace(entity.text, " ")
        found = set(terms(strip_negated(text)))
        for term in list(found):
            found.update(self.lexicon.synonyms.get(term, ()))
        return found

    def _coverage(self, weights: dict[str, float]) -> float:
        """Share of the request's own terms (weight 1 or more) that any tool document contains."""
        own = [term for term, weight in weights.items() if weight >= 1.0]
        if not own:
            return 0.0
        return sum(1 for term in own if self.graph.document_frequency(SCOPE_TOOL, term) > 0) / len(own)

    def _query_terms(self, decision: Decision) -> dict[str, float]:
        text = decision.request
        if self.config.use_entities:
            # An asset's own name says little about which tool to use; the graph supplies
            # its class instead (see _entity_classes). So does a class named in words: "point
            # light" is the class PointLight, not two words to search tool text for.
            for entity in sorted(decision.entities, key=lambda item: -len(item.text)):
                if entity.exact:
                    text = text.replace(entity.text, " ")
                elif entity.kind == "class":
                    spelled = r"[\s\-_]+".join(re.escape(word) + r"(?:e?s)?" for word in entity.text.split())
                    text = re.sub(rf"(?i)(?<![A-Za-z0-9]){spelled}(?![A-Za-z0-9])", " ", text)
        weights: dict[str, float] = {}
        # What the user said not to do must not pull in the tools that do it. If nothing
        # else is left there is nothing to search for (the entity's class may still be).
        # Numbers and single letters ("X 0, Y 0, Z 500", "R 1, G 0.35") are values to pass,
        # not words to search tool text for.
        own = [term for term in terms(strip_negated(text)) if len(term) > 1 and not term.isdigit()] if self.config.use_fields else terms(strip_negated(text))
        for term in own:
            weights[term] = min(MAX_TERM_WEIGHT, weights.get(term, 0.0) + 1.0)
        # "MoveSpeed", "HitLocation": names the user gave to things, not descriptions of what
        # to do. Their parts count half, or "MoveSpeed" finds every tool that moves something.
        for name in _CAMEL_NAME_RE.findall(text):
            for term in terms(name):
                if term in weights:
                    weights[term] = max(0.5, weights[term] - 0.5)
        # An English request leads with its verb and object ("make a struct ..."); what
        # follows is detail. Weight the opening words a little more.
        for term in list(dict.fromkeys(own))[: self.config.head_terms] if self.config.w_head else ():
            weights[term] += self.config.w_head
        if not weights and self.config.use_entities:
            # Nothing but an asset name was given: fall back to its class as the query.
            for entity in decision.entities:
                for part in split_identifier(entity.class_hint):
                    weights.setdefault(stem(part), 1.0)
        if self.config.use_lexicon:
            for term in list(weights):
                for synonym in self.lexicon.synonyms.get(term, ()):
                    weights.setdefault(synonym, self.config.w_synonym)
            if decision.domains:
                top = max(decision.domains.values())
                for domain_id, score in sorted(decision.domains.items(), key=lambda item: -item[1])[:2]:
                    for anchor in self.lexicon.anchor_terms(domain_id):
                        weights.setdefault(anchor, self.config.w_expand * score / top)
        if len(weights) > MAX_QUERY_TERMS:
            # A pasted wall of text: keep the heaviest terms. (SQLite also limits how many
            # values one query can bind.)
            weights = dict(sorted(weights.items(), key=lambda item: (-item[1], item[0]))[:MAX_QUERY_TERMS])
        return weights

    def _entity_classes(self, decision: Decision) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
        """``(instance classes, generated classes)`` with weights, from the request's entities."""
        instance: dict[str, float] = {}
        generated: dict[str, float] = {}

        def put(table: dict[str, float], name: str, weight: float) -> None:
            if name in query.GENERIC_CLASSES:
                weight *= 0.15
            # A class half the catalog accepts (Actor, Object) narrows nothing: weight a
            # class by how few tools take it, the way IDF weights a rare word.
            weight *= self._class_specificity(name)
            table[name] = max(table.get(name, 0.0), weight)

        for entity in decision.entities:
            if entity.target:
                continue  # a name being given to something new: nothing to ground
            if entity.kind == "class" and not entity.exact and decision.verb == "create":
                continue  # "add a sphere collision component": the thing to make (see rank), not one to work on
            scale = 1.0 if entity.exact else 0.7
            if entity.resolved:
                for package in entity.resolved[:2]:
                    node = self.graph.node("asset", package)
                    if node is None:
                        continue
                    for name, depth, how in query.asset_class_chain(self.graph, node):
                        weight = scale / (1.0 + 0.6 * depth)
                        put(instance if how == "is" else generated, name, weight)
            elif entity.class_hint:
                for name, depth in query.class_ancestors(self.graph, entity.class_hint):
                    put(instance, name, scale / (1.0 + 0.6 * depth))
        return list(instance.items()), list(generated.items())

    # -- ranking -----------------------------------------------------------------------

    def rank(self, decision: Decision, limit: int = 50) -> list[RankedTool]:
        cfg = self.config
        weights = self._query_terms(decision)
        text_score = self._text_scores(weights)
        candidates: set[int] = set(text_score)
        asked = self._asked_words(decision) if cfg.use_verbs else set()

        domain_weights: dict[str, float] = {}
        if cfg.use_lexicon and decision.domains:
            top = max(decision.domains.values())
            domain_weights = {name: score / top for name, score in decision.domains.items() if score / top >= 0.34}

        # Entity grounding: asset -> class -> superclasses -> tools that take them.
        direct: dict[int, tuple[float, str]] = {}
        if cfg.use_entities and decision.entities:
            instance, generated = self._entity_classes(decision)
            direct = query.tools_for_classes(self.graph, instance, ("takes",))
            for tool_id, (weight, name) in query.tools_for_classes(self.graph, generated, ("takes_class",)).items():
                if weight * 0.8 > direct.get(tool_id, (0.0, ""))[0]:
                    direct[tool_id] = (weight * 0.8, name)
            candidates.update(direct)
        if cfg.use_entities and decision.verb == "create":
            # Making a new X: what matters is the tool that returns an X (or takes X as a
            # class to instantiate), not the tools that work on an existing one.
            wanted_kinds: dict[str, float] = {}
            for class_name in decision.kinds:
                for name, depth in query.class_ancestors(self.graph, class_name):
                    if name not in query.GENERIC_CLASSES:
                        wanted_kinds[name] = max(wanted_kinds.get(name, 0.0), 1.0 / (1.0 + 0.6 * depth))
            for entity in decision.entities:
                # A thing that does not exist yet, or a class named to make one of ("add a
                # point light"); not an actor already placed.
                if not entity.resolved and entity.class_hint and not entity.target and entity.kind != "actor":
                    for name, depth in query.class_ancestors(self.graph, entity.class_hint):
                        if name not in query.GENERIC_CLASSES:
                            wanted_kinds[name] = max(wanted_kinds.get(name, 0.0), 1.0 / (1.0 + 0.6 * depth))
            if wanted_kinds:
                unresolved_hints = {entity.class_hint for entity in decision.entities if not entity.resolved and not entity.target and entity.kind != "actor"}
                for tool_id, (weight, name) in list(direct.items()):
                    if name in unresolved_hints:
                        direct[tool_id] = (weight * 0.4, name)  # it works on an X that does not exist yet
                for class_name, weight in wanted_kinds.items():
                    node = self.graph.node("class", class_name)
                    if node is None:
                        continue
                    for _kind, tool_id, _edge in self.graph.in_edges(node.id, ["returns", "takes_class"]):
                        if weight > direct.get(tool_id, (0.0, ""))[0]:
                            direct[tool_id] = (weight, class_name)
                candidates.update(direct)

        nodes = self.graph.nodes_by_ids(candidates)

        # ... and from those tools to their toolsets: siblings of a tool that takes the
        # asset are relevant too (ConnectPins takes pin ids, not the Blueprint itself).
        entity_toolsets: dict[str, tuple[float, str]] = {}
        for tool_id, (weight, class_name) in direct.items():
            node = nodes.get(tool_id)
            if node is None:
                continue
            toolset_name = str(node.data.get("toolset") or "")
            if weight > entity_toolsets.get(toolset_name, (0.0, ""))[0]:
                entity_toolsets[toolset_name] = (weight, class_name)

        # A clearly indicated context brings a toolset's tools in even with no text match.
        pull: set[str] = set()
        for domain_id, weight in domain_weights.items():
            if weight >= 0.99:
                pull.update(self._toolsets_of_domain(domain_id))
        pull.update(name for name, (weight, _class) in entity_toolsets.items() if weight >= 0.6)
        for toolset_name in sorted(pull):
            toolset_node = self.graph.node("toolset", toolset_name)
            if toolset_node is not None and int(toolset_node.data.get("tools") or 0) <= 80:
                candidates.update(tool_id for _kind, tool_id, _w in self.graph.out_edges(toolset_node.id, ["has_tool"]))
        nodes = self.graph.nodes_by_ids(candidates)

        toolset_prior: dict[str, float] = {}
        if cfg.use_toolset_prior:
            hits = self.graph.search(SCOPE_TOOLSET, weights, limit=25)
            if hits:
                top = hits[0][1]
                names = self.graph.nodes_by_ids(node_id for node_id, _ in hits)
                toolset_prior = {names[node_id].key: score / top for node_id, score in hits}

        ranked: list[RankedTool] = []
        for node_id in candidates:
            node = nodes.get(node_id)
            if node is None or node.kind != "tool":
                continue
            why: list[str] = []
            text = text_score.get(node_id, 0.0)
            if text >= 0.4:
                why.append(f"text {text:.2f}")
            toolset_name = str(node.data.get("toolset") or "")
            context = cfg.w_toolset_prior * toolset_prior.get(toolset_name, 0.0)
            for domain_id, weight in domain_weights.items():
                if toolset_name in self._toolsets_of_domain(domain_id):
                    context += cfg.w_domain * weight
                    why.append(f"domain {domain_id}")
                    break
            if toolset_name in entity_toolsets:
                weight, class_name = entity_toolsets[toolset_name]
                context += cfg.w_entity * min(1.0, weight)
                if node_id in direct:
                    context += cfg.w_direct * min(1.0, direct[node_id][0])
                    why.append(f"takes {direct[node_id][1]}")
                else:
                    why.append(f"toolset works on {class_name}")
            factor = 1.0
            if cfg.use_verbs:
                short = str(node.data.get("short") or node.name)
                tool_verb = self.lexicon.tool_verb_class(short) or ""
                if decision.verb and tool_verb:
                    if tool_verb == decision.verb:
                        factor += cfg.w_verb
                        why.append(f"verb {tool_verb}")
                    elif OPPOSITE_VERBS.get(decision.verb) == tool_verb:
                        factor -= cfg.w_verb
                    elif decision.verb == "read" and tool_verb in CHANGE_VERBS:
                        factor -= cfg.w_verb
                # A tool named for one particular change (RenameFolder, RemoveLods) fits a
                # request that asks for that change; adding a light is no reason to rename.
                parts = split_identifier(short)
                lead = stem(parts[0]) if parts else ""
                if lead in self.lexicon.specific_tool_verbs and lead not in asked and not (tool_verb in ("delete", "disconnect") and tool_verb in decision.verbs):
                    factor -= cfg.w_specific
                if decision.access == "read" and node.data.get("access") == "write":
                    factor -= cfg.w_access  # not applied when access is "any" ("show the navmesh")
            score = (cfg.text_floor + text) * (1.0 + context) * max(0.2, factor)
            ranked.append(RankedTool(node, score, "primary", why))
        ranked.sort(key=lambda item: (-item.score, item.node.key))
        # The same function exposed by two toolsets takes one slot, not two.
        unique: list[RankedTool] = []
        seen_clones: set[str] = set()
        for tool in ranked:
            clone = str(tool.node.data.get("clone_of") or tool.node.key)
            if clone in seen_clones:
                continue
            seen_clones.add(clone)
            unique.append(tool)
        return unique[:limit] if limit else unique

    def rank_request(self, decision: Decision, limit: int = 60) -> list[RankedTool]:
        """Rank for the whole request, interleaving per-clause rankings when it asks for several things."""
        base = self.rank(decision, limit=limit)
        if not self.config.use_clauses or decision.intent in ("lookup", "conceptual"):
            return base
        clauses = self.engine.split_clauses(decision.request)
        if len(clauses) < 2:
            return base
        lists: list[list[RankedTool]] = []
        for clause in clauses[: self.config.max_clauses]:
            sub = self.engine.decide(clause)
            if not sub.domains and not sub.entities and decision.domains:
                # "connect it and compile": the clause leans on the topic of the whole request.
                sub.domains = {name: 0.5 * score for name, score in decision.domains.items()}
            ranked = self.rank(sub, limit=8)
            if ranked:
                lists.append(ranked)
        if len(lists) < 2:
            return base
        merged: list[RankedTool] = []
        seen: set[str] = set()

        def push(tool: RankedTool, note: str) -> None:
            clone = str(tool.node.data.get("clone_of") or tool.node.key)
            if clone not in seen:
                seen.add(clone)
                merged.append(RankedTool(tool.node, tool.score, "primary", tool.why + ([note] if note else [])))

        for depth in range(8):
            if depth < len(base):
                push(base[depth], "")
            for index, ranked in enumerate(lists):
                if depth < len(ranked):
                    push(ranked[depth], f"part {index + 1} of the request")
        for tool in base:
            push(tool, "")
        return merged[:limit] if limit else merged

    def _operation_tools(self, decision: Decision, have: set[int], place: str = PLACE_FIRST, unled: bool = True) -> list[RankedTool]:
        """Tools the request's situation or shape calls for whatever its topic (lexicon operations).

        ``place`` picks the first steps or the closing ones. Each step offers the first of its
        tools the catalog has. An operation that applies only when no specialized tool leads
        is skipped when one does (``unled`` False).
        """
        if not (self.config.use_operations and self.config.use_lexicon):
            return []
        limit = self.config.max_operation_tools if place == PLACE_FIRST else MAX_CLOSING_TOOLS
        out: list[RankedTool] = []
        for name in decision.operations:
            operation = self.lexicon.operations.get(name)
            if operation is None or operation.place != place or (operation.when.get("unled") and not unled):
                continue
            first = True
            for step in operation.steps:
                node = next((found for found in (self.graph.node("tool", tool_name) for tool_name in step) if found is not None), None)
                if node is None or node.id in have or len(out) >= limit:
                    continue
                have.add(node.id)
                # The operation's reason is said once, with its first tool; a tool's own note
                # is said with that tool.
                note = operation.notes.get(node.key) or (operation.why if first else "")
                first = False
                out.append(RankedTool(node, 0.0, "context", [note] if note else [], essential=True))
        return out

    def _specialized_leader(self, decision: Decision, primaries: list[RankedTool]) -> bool:
        """Whether a specialized tool for the change leads the ranking.

        One of the first three tools changes something with a modify verb and shares a word
        with the request in its name besides the verb; when the request names a thing, the
        tool must also take that thing's class (a specific one, not a class nearly every tool
        takes). Then the generic property tools are not needed: "set Collision Complexity on
        SM_Ramp" and "enable the Smart Objects plugin" have their own tools.
        """
        asked = self._asked_words(decision)
        named = any(entity.class_hint and not entity.target for entity in decision.entities)
        for tool in primaries[:3]:
            data = tool.node.data
            short = str(data.get("short") or tool.node.name)
            if data.get("access") != "write" or self.lexicon.tool_verb_class(short) != "modify":
                continue
            parts = [stem(part) for part in split_identifier(short)]
            if not set(parts[1:]) & asked:
                continue
            if not named:
                return True
            grounds = [_CLASS_REASON_RE.match(reason) for reason in tool.why if reason.startswith("takes ")]
            classes = [found.group(1) for found in grounds if found]
            if any(name not in query.GENERIC_CLASSES and self._class_specificity(name) >= SPECIALIZED_CLASS for name in classes):
                return True
        return False

    def _confident_cut(self, primaries: list[RankedTool], confidence: float, unsure: bool, decision: Decision | None = None) -> list[RankedTool]:
        """Fewer tools when the ranking is sure: those within reach of the best one.

        Not for a request of several steps: each step's tool scores below the first step's.
        """
        several = decision is not None and (decision.intent in ("build", "debug") or decision.complexity > 1)
        if unsure or several or confidence < CONFIDENT_AT or len(primaries) <= MIN_PRIMARIES:
            return primaries
        floor = CONFIDENT_SHARE * primaries[0].score
        kept = [tool for tool in primaries if tool.score >= floor]
        return primaries[: max(MIN_PRIMARIES, len(kept))]

    def _inspector(self, tool: RankedTool, have: set[int], addressed: bool = False) -> RankedTool | None:
        """The read tool of the same toolset that shows what a change is about to touch.

        Many edits need a name or an index first (a body, an emitter, a parameter). The
        overview reader is recognized by shape, not by a list: it reads, it needs at most
        the asset itself, and its name says summary, structure, list or a plural. When the
        request names what it changes with an address the pack prints (``addressed``), a
        search for it is no reading of its state, and is not offered.
        """
        toolset_name = str(tool.node.data.get("toolset") or "")
        cached = self._inspectors.get(toolset_name)
        if cached is None:
            cached = []
            toolset = self.graph.node("toolset", toolset_name)
            members = [target for _kind, target, _w in self.graph.out_edges(toolset.id, ["has_tool"])] if toolset else []
            for node in self.graph.nodes_by_ids(members).values():
                if node.kind != "tool" or node.data.get("access") != "read":
                    continue
                schema = node.data.get("input") or {}
                if not isinstance(schema, dict):
                    continue  # a schema that cannot be read says nothing about what the tool needs
                required = [name for name in schema.get("required") or [] if isinstance(name, str)]
                properties = schema.get("properties") or {}
                if not isinstance(properties, dict) or len(required) > 1 or any("refPath" not in (((properties.get(name) or {}).get("properties") or {}) if isinstance(properties.get(name), dict) else {}) for name in required):
                    continue  # needs more than the asset itself
                parts = split_identifier(str(node.data.get("short") or node.name))
                if not parts:
                    continue
                if set(parts) & INSPECTOR_WORDS:
                    score = 5.0
                elif parts[0] in ("list", "find", "search") or (parts[0] == "get" and parts[-1].endswith("s") and not parts[-1].endswith(("ss", "us", "is"))):
                    score = 4.0
                else:
                    continue
                classes = {str(self.graph.node_by_id(target).key) for _kind, target, _w in self.graph.out_edges(node.id, ["takes"]) if self.graph.node_by_id(target) is not None}
                cached.append((score, len(parts), node.key, node, classes))
            cached.sort(key=lambda item: (-item[0], item[1], item[2]))
            self._inspectors[toolset_name] = cached
        if not cached:
            return None
        wanted = {str(self.graph.node_by_id(target).key) for _kind, target, _w in self.graph.out_edges(tool.node.id, ["takes"]) if self.graph.node_by_id(target) is not None}
        for prefer_same_class in (True, False):
            for _score, _length, _key, node, classes in cached:
                if node.id in have or (prefer_same_class and not (classes & wanted)):
                    continue
                if addressed and split_identifier(str(node.data.get("short") or node.name))[:1] in (["find"], ["search"]):
                    continue
                return RankedTool(node, tool.score * 0.6, "companion", [f"read the current state before {tool.node.name}"])
        return None

    def _companions(self, chosen: list[RankedTool], ranking: list[RankedTool]) -> list[RankedTool]:
        """Producers of handles the chosen tools need, and tools their descriptions name."""
        if not self.config.use_companions:
            return []
        have = {tool.node.id for tool in chosen}
        by_id = {tool.node.id: tool for tool in ranking}
        addressable = self._addressable_classes()
        out: list[RankedTool] = []

        def add(node: Node, reason: str, score: float) -> bool:
            if node.id in have or len(out) >= self.config.max_companions:
                return False
            have.add(node.id)
            out.append(RankedTool(node, score, "companion", [reason]))
            return True

        for tool in chosen[: self.config.companion_sources]:
            toolset_name = str(tool.node.data.get("toolset") or "")
            for _kind, target_id, weight in self.graph.out_edges(tool.node.id, ["takes"]):
                if weight < 0.7:
                    continue
                target = self.graph.node_by_id(target_id)
                if target is None or (target.kind == "class" and target.key in addressable):
                    continue
                producers = [node for node in query.producers_for(self.graph, target_id, toolset_name) if node.data.get("toolset") == toolset_name]
                if not producers or any(producer.id in have for producer in producers):
                    continue
                best = max(producers, key=lambda node: (by_id[node.id].score if node.id in by_id else -1.0, node.data.get("access") == "read"))
                add(best, f"returns the {target.key} that {tool.node.name} needs", tool.score * 0.5)
        # One "see also" per tool, and only from the two best tools: descriptions that list
        # many related tools would otherwise fill the pack.
        for tool in chosen[:2]:
            toolset_name = str(tool.node.data.get("toolset") or "")
            for _kind, target_id, _weight in self.graph.out_edges(tool.node.id, ["mentions"]):
                target = self.graph.node_by_id(target_id)
                if target is not None and target.kind == "tool" and target.data.get("toolset") == toolset_name:
                    if add(target, f"named by {tool.node.name}", tool.score * 0.4):
                        break
        return out

    def _generic_tools(self, decision: Decision, chosen: list[RankedTool]) -> list[RankedTool]:
        """The catch-all property tools, for the step no specialized tool covers."""
        if not (self.config.use_generic_tools and self.config.use_lexicon):
            return []
        names = self.lexicon.generic_tools.get("write" if decision.access == "write" else "read", [])
        have = {tool.name for tool in chosen}
        out = []
        for name in names:
            node = self.graph.node("tool", name)
            if node is not None and name not in have:
                out.append(RankedTool(node, 0.0, "fallback", ["generic: reads or sets properties on any object"]))
        return out

    def _fallbacks(self, chosen: list[RankedTool]) -> list[RankedTool]:
        have = {tool.name for tool in chosen}
        out = []
        for name in self.lexicon.fallback_tools:
            node = self.graph.node("tool", name)
            if node is not None and name not in have:
                out.append(RankedTool(node, 0.0, "fallback", ["generic fallback"]))
        return out[:3]

    def _score_ceiling(self) -> float:
        """The most the ranking formula can give a tool with the signals switched on."""
        cfg = self.config
        context = (cfg.w_toolset_prior if cfg.use_toolset_prior else 0.0) + (cfg.w_domain if cfg.use_lexicon else 0.0)
        context += (cfg.w_entity + cfg.w_direct) if cfg.use_entities else 0.0
        return (cfg.text_floor + 1.0) * (1.0 + context) * (1.0 + (cfg.w_verb if cfg.use_verbs else 0.0))

    def _retrieval_confidence(self, ranking: list[RankedTool]) -> float:
        """How far the top of the ranking can be trusted, from 0 to 1.

        * strength: the first tool's raw score as a share of the most the formula can give.
          Scaled to the best candidate instead, the first tool would always score 1.
        * margin: how far the first tool is ahead of the best tool of another toolset.
        * agreement: the share of the top five from one toolset, by its full name (twenty
          toolsets share the "EditorToolset" prefix).
        * evidence: the share of the top five with two reasons or more. A class every
          object has ("toolset works on Object") is no reason: any request could give it.
        """
        if not ranking:
            return 0.0
        first = ranking[0]
        own = str(first.node.data.get("toolset") or "")
        rival = next((tool.score for tool in ranking[1:] if str(tool.node.data.get("toolset") or "") != own), 0.0)
        strength = min(1.0, first.score / self._score_ceiling())
        margin = max(0.0, first.score - rival) / first.score if first.score > 0 else 0.0
        top = ranking[:5]
        toolsets = [str(tool.node.data.get("toolset") or "") for tool in top]
        agreement = max(toolsets.count(name) for name in set(toolsets)) / len(top)
        evidence = sum(1 for tool in top if sum(1 for reason in tool.why if _is_evidence(reason)) >= 2) / len(top)
        return round(0.15 + 0.25 * strength + 0.2 * margin + 0.2 * agreement + 0.2 * evidence, 2)

    # -- the whole pipeline --------------------------------------------------------------

    def _resolve_names(self, request: str, decision: Decision, resolver: Resolver | None) -> Decision:
        """The decision again, with what ``resolver`` knows about names the index does not.

        The resolver is asked once, with every such name; an error or an answer of the wrong
        shape counts as knowing nothing. Only placed actors are taken, each with an object path.
        """
        if resolver is None:
            return decision
        names = self.engine.resolver_names(request, decision)
        if not names:
            return decision
        try:
            answers = resolver(list(names))
        except Exception:  # noqa: BLE001 - a resolver that fails must not cost the request its pack
            return decision
        actors: dict[str, dict[str, Any]] = {}
        for name, described in (answers.items() if isinstance(answers, Mapping) else ()):
            if name not in names or not isinstance(described, Mapping) or str(described.get("kind") or "actor") != "actor":
                continue
            path = described.get("path")
            if not isinstance(path, str) or not path:
                continue
            components = [
                {"name": str(item.get("name") or ""), "class": str(item.get("class") or ""), "path": str(item.get("path") or "")}
                for item in (described.get("components") or [])[: query.MAX_ACTOR_COMPONENTS]
                if isinstance(item, Mapping)
            ]
            uses = [str(item) for item in (described.get("uses") or [])[: query.MAX_ACTOR_USES] if isinstance(item, str)]
            actors[name] = {"kind": "actor", "label": str(described.get("label") or name), "class": str(described.get("class") or ""), "path": path, "components": components, "uses": uses}
        return self.engine.decide(request, actors=actors) if actors else decision

    def route(
        self,
        request: str,
        k: int | None = None,
        token_budget: int | None = None,
        build_pack: bool = True,
        assume_unreal: bool = False,
        resolver: Resolver | None = None,
    ) -> RouteResult:
        """Decide, retrieve and build the pack for one request.

        ``assume_unreal`` is for callers that already know the request is about the editor
        (the in-editor tool, the command line). Without it, a request that nothing ties to
        Unreal gets no pack: a prompt hook sees every prompt, and most are not about Unreal.

        ``resolver`` (inside the editor) is asked about the names in the request that the
        index could not resolve: it takes the names as written and returns, for each one it
        knows, ``{"kind": "actor", "label", "class", "path", "components": [{"name",
        "class", "path"}, ...], "uses": [asset object path, ...]}``. Such a name becomes a
        placed actor the pack prints with its object path. It is called at most once.
        """
        started = time.perf_counter()
        decision = self._resolve_names(request, self.engine.decide(request), resolver)
        result = RouteResult(decision=decision)
        if decision.negated or not (decision.grounded or assume_unreal):
            result.abstain = True
            result.elapsed_ms = (time.perf_counter() - started) * 1000.0
            return result

        if decision.route == ROUTE_GRAPH:
            from .answers import answer_lookup

            result.answer = answer_lookup(self.graph, self.lexicon, decision)
            if result.answer is None:
                decision.route = ROUTE_PACK
                decision.reasons.append("no graph query matched the question: falling back to tools")

        if result.answer is not None:
            # The answer is a snapshot: offer the live tools that answer the same question.
            result.tools = self._operation_tools(decision, set())
        elif decision.route != ROUTE_DIRECT and decision.k > 0:
            ranking = self.rank_request(decision, limit=60)
            result.ranking = ranking
            coverage = self._coverage(self._query_terms(decision))
            result.retrieval_confidence = round(self._retrieval_confidence(ranking) * (0.4 + 0.6 * coverage), 2)
            unsure = result.retrieval_confidence < UNSURE_BELOW
            # A recognized topic that no engine toolset covers (landscape sculpting, say).
            uncovered = bool(decision.domains) and not self._toolsets_of_domain(decision.top_domains[0])
            # Nothing to go on: say nothing rather than hand the model a confident guess.
            # A request with no recognized topic and no named asset is matched on stray words
            # alone ("make it red"): unless that match is strong, it is noise.
            no_signal = not decision.entities and not decision.domains and not decision.operations
            weak = False
            guess = False
            if ranking:
                asked = self._query_terms(decision)
                own = {term for term, weight in asked.items() if weight >= 1.0}
                top_text = set(terms(f"{ranking[0].node.name} {ranking[0].node.data.get('description') or ''}"))
                weak = no_signal and len(own & top_text) < 2  # the best tool shares at most one word with the request
                # Grounding can agree with itself and still miss the point: "paint SM_Door
                # blue" finds mesh tools that share no word with the request. That is a guess.
                said = set(asked)
                if own and not any(said & set(terms(f"{tool.node.name} {tool.node.data.get('description') or ''}")) for tool in ranking[:3]):
                    result.retrieval_confidence = min(result.retrieval_confidence, 0.3)
                    unsure = guess = True
                    decision.reasons.append("the best tools share no word with the request: treated as a guess")
            result.abstain = (not ranking and not uncovered) or (no_signal and (decision.unsure or unsure or weak))
            if decision.non_english:
                result.abstain = True  # the vocabulary and rules are English: say nothing rather than guess
            if guess and not assume_unreal:
                # Nobody asked the router: a prompt hook does not volunteer a guess. A caller
                # that did ask gets the pack, with the fallback tools added below.
                result.abstain = True
            wanted, budget = decision.k, decision.token_budget
            if unsure and (decision.unsure or decision.route == ROUTE_DISCOVER):
                # Neither the intent rules nor retrieval are sure: widen rather than guess.
                wanted, budget = int(wanted * 1.5) + 1, int(budget * 1.5)
                decision.route = ROUTE_DISCOVER
                decision.reasons.append("retrieval is unsure too: wider pack, discovery tools kept in play")
            wanted = wanted if k is None else k
            budget = budget if token_budget is None else token_budget
            decision.k, decision.token_budget = wanted, budget

            # First steps the situation calls for, then the best matches (with what to read
            # before changing the first), then the steps a task of this shape closes with,
            # then weaker matches: this order is also what survives a tight budget, and the
            # first steps, the best match and the closing steps are never dropped by it. A
            # tool that is both a step and a text match is shown once, as the step.
            lead = self._operation_tools(decision, set())
            lead_ids = {tool.node.id for tool in lead}
            # A first step that is also one of the best matches takes that match's place.
            taken = sum(1 for tool in ranking[:wanted] if tool.node.id in lead_ids)
            primaries = [tool for tool in ranking if tool.node.id not in lead_ids][: max(MIN_PRIMARIES, wanted - taken)]
            primaries = self._confident_cut(primaries, result.retrieval_confidence, unsure, decision)
            unled = not self._specialized_leader(decision, primaries)
            closing = self._operation_tools(decision, lead_ids | {tool.node.id for tool in primaries[:1]}, PLACE_LAST, unled)
            closing_ids = {tool.node.id for tool in closing}
            primaries = [tool for tool in primaries if tool.node.id not in closing_ids]
            if primaries:
                primaries[0].essential = True
            if self.config.use_inspector and primaries and decision.access == "write" and primaries[0].node.data.get("access") in ("write", "execute"):
                addressed = any((entity.resolved or entity.kind == "actor") and not entity.target for entity in decision.entities)
                inspector = self._inspector(primaries[0], lead_ids | closing_ids | {primaries[0].node.id}, addressed)
                if inspector is not None:
                    primaries = [primaries[0], inspector] + [tool for tool in primaries[1:] if tool.node.id != inspector.node.id]
            chosen = lead + primaries[:3] + closing + primaries[3:]
            chosen += self._companions(chosen, ranking)
            chosen += self._generic_tools(decision, chosen)
            if unsure or uncovered:
                chosen += self._fallbacks(chosen)
                if uncovered:
                    decision.reasons.append("no engine toolset covers the top domain: generic property and Python tools added")
            result.tools = chosen
            if decision.intent in ("build", "debug") or unsure:
                hits = self.graph.search(SCOPE_SKILL, self._query_terms(decision), limit=2)
                skills = self.graph.nodes_by_ids(node_id for node_id, score in hits if score >= 6.0)
                result.skills = [skills[node_id] for node_id, _score in hits if node_id in skills]

        if build_pack:
            from .pack import build_pack as render_pack

            result.pack, result.tools = render_pack(
                self.graph, result, decision.token_budget, self.counter, schema_mode=self.schema_mode, max_chars=self.max_pack_chars, lexicon=self.lexicon
            )
            result.pack_tokens = self.counter.count(result.pack)
        result.elapsed_ms = (time.perf_counter() - started) * 1000.0
        return result
