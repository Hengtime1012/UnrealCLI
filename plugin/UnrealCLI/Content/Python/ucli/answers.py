"""Answers computed from the knowledge graph, with no model call.

Questions about where things are and how they connect ("what uses T_Rock_D?", "how many
material instances are there?", "what would break if I delete BP_Door?") are graph
traversals. Asking a model to answer them means paying for it to call a tool per hop and
read every result back. Here the traversal runs locally and the model, if one is involved
at all, receives the finished answer.

Four rules keep an answer from doing harm:

* It says it comes from an index and when the index was built: it is a snapshot, and the
  editor is the authority. The pack that carries it also names the live tool that
  answers the same question.
* It declines when it cannot be right. An index built without asset dependencies cannot
  say what references what, and a question with qualifiers the rules do not understand
  ("how many State Tree task Blueprints") is not answered with a count of something else.
  An answer keeps to the kind of asset and the folder the question names: "which
  materials does X use" lists X's materials and says by class what else X uses. The kinds
  of asset are the vocabulary's ("asset_nouns" in data/lexicon.json).
* A name several assets share is not answered for one of them. Two or three are each
  answered; more are listed by path, so the question can be asked again about one.
* Asset names are project data, not text to trust. Only names that look like identifiers
  are printed; the rest are counted.

A question the decision engine read as a relationship (``Decision.lookup``) is answered
about the thing being used, never about the level it is asked about: "how many actors in L
use X" counts the actors placed in L that use X, and says how many more are elsewhere.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from .decision import AS_PARENT_PHRASE_RE, Decision, Entity
from .graph import query
from .graph.build import SCOPE_ASSET, is_level_actor_package
from .graph.store import Graph, Node
from .lexicon import Lexicon
from .text import SAFE_NAME, SAFE_PATH, STOP_WORDS, stem, words

MAX_LISTED = 12
MAX_ANSWERED = 3  # assets sharing one name that are each answered; more are only listed
DEEP_HOPS = 4  # how far "what would break" and "indirectly" questions follow references
HIDDEN = "(name not shown)"

_DEPENDS = re.compile(r"\bdoes\b.*\b(?:use|reference|depend on|need|require|rely on)\b|\bdependenc(?:y|ies) (?:of|for)\b|\bwhat (?:is|are) .* (?:made of|built from)\b")
_REFERENCED = re.compile(
    r"\b(?:used|referenced|in use)\b|\b(?:uses?|using|references?|referencing|depends? on|relies on|points? to)\b|"
    r"\breferencers?\b|\bdependents?\b|\bwhat would break\b|\bsafe to delete\b|\bcan i delete\b"
)
_BREAKS = re.compile(r"\bwhat(?:'s| is| will| would| might)? (?:going to |gonna )?break|\bwhat breaks\b|\b(?:will|would|could) (?:anything|something) break\b|\bsafe to (?:delete|remove)\b|\bcan i (?:safely )?(?:delete|remove)\b")
_DEEP = re.compile(r"\btransitive(?:ly)?\b|\bindirect(?:ly)?\b|\brecursive(?:ly)?\b|\beverything\b|\bdownstream\b|\bupstream\b")
_COUNT = re.compile(r"\bhow many\b|\bcount\b|\bnumber of\b")
_UNUSED = re.compile(r"\bunused\b|\borphan(?:ed)?\b|\bnot (?:used|referenced)\b|\bunreferenced\b")
_EXISTS = re.compile(r"\bexists?\b|\bis there\b|\bare there\b|\bdo (?:we|i) have\b")
_LEVEL = re.compile(r"\bin (?:the |my |this )?(?:level|map)\b|\bactors?\b|\bplaced\b")
_WHERE = re.compile(r"\bwhere(?:'s| is| are)\b|\blocat\w+\b|\bfind\b|\bpath (?:of|to|for)\b|\bwhich folder\b")

# Words for how two classes are related. The same words read both ways, so which side of
# them the asset stands on decides the answer: "X derives from" asks for X's parents,
# "what derives from X" for its children.
_DERIVE_VERB = re.compile(r"\b(?:deriv(?:e|es|ed|ing)|inherit(?:s|ed|ing)?|extend(?:s|ed|ing)?)\b(?! (?:class(?:es)?|blueprints?|types?)\b)")
_CHILD_NOUN = re.compile(r"\b(?:child(?:ren)?|subclass(?:es)?|descendants?|derived (?:class(?:es)?|blueprints?|types?))\b")
_PARENT_NOUN = re.compile(r"\b(?:parents?|base (?:class(?:es)?|blueprints?)|super ?class(?:es)?|ancestors?|inheritance|class hierarchy)\b")
_AS_PARENT = re.compile(r"\bas (?:a |an |the |its |their )?(?:parent|base class)\b")
_WHAT_CLASS = re.compile(r"\bwhat (?:class|type|kind)\b")
_OF_AFTER = re.compile(r"(?: (?:class|classes|blueprint|blueprints))? of\b")
_FILLER_AFTER = frozenset({"from", "what", "which", "anything", "something"})

# Words that may stand right before the kind of asset in a question without narrowing it
# ("how many of our material instances", "list all unused textures", "does X reference any
# textures"). Another word there is a qualifier the rules do not understand ("the red
# materials"), and the question is then not answered with a list of something else.
_PLAIN_LEADS = STOP_WORDS | {
    "how", "many", "all", "every", "each", "list", "show", "count", "number", "find", "give", "existing", "total", "different",
    "unused", "orphan", "orphaned", "unreferenced",
    "reference", "references", "referenced", "referencing", "depend", "depends", "require", "requires", "rely", "relies",
}


@dataclass
class GraphAnswer:
    kind: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "text": self.text, "data": self.data}


@dataclass
class _Named:
    """An entity the request names, where it names it, and every asset it stands for."""

    entity: Entity
    at: int
    assets: list[Node]


def _name(text: Any) -> str:
    """A name from the project, printed only if it looks like an identifier."""
    text = str(text or "")
    return text if SAFE_NAME.match(text) else HIDDEN


def _path(text: Any) -> str:
    text = str(text or "")
    return text if SAFE_PATH.match(text) else HIDDEN


def _listed(safe: list[str], total: int, limit: int, unsafe: str) -> str:
    """``a, b, +3 more``, with what must not be printed counted at the end."""
    shown = ", ".join(safe[:limit])
    if len(safe) > limit:
        shown += f", +{len(safe) - limit} more"
    hidden = total - len(safe)
    if hidden:
        # "more" only when something was listed before it.
        shown += f"; {hidden} more whose {unsafe} (not shown)" if shown else f"{hidden} whose {unsafe} (not shown)"
    return shown


def _names(nodes: list[Node], limit: int = MAX_LISTED) -> str:
    return _listed([node.name for node in nodes if SAFE_NAME.match(node.name)], len(nodes), limit, "names are not plain identifiers")


def _paths(nodes: list[Node], limit: int = MAX_LISTED) -> str:
    return _listed([node.key for node in nodes if SAFE_PATH.match(node.key)], len(nodes), limit, "paths are not plain content paths")


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _label(node: Node) -> str:
    return f"{_name(node.name)} ({_name(node.data.get('class') or node.kind)}) at {_path(node.key)}"


def _placed(graph: Graph, actors: list[Node]) -> str:
    """Placed actors as counts per level ("20 placed actors in Lvl_Arena"), never as labels."""
    levels = query.actor_levels(graph, actors)
    homes = {level.id: level for level in levels.values()}
    per_level = Counter(levels[actor.id].id for actor in actors if actor.id in levels)

    def spot(level: Node) -> str:
        # Two assets can have one name, whether or not both are in this answer: then only
        # the path says which level is meant.
        return f"in {_name(level.name)}" if len(graph.find_by_name("asset", level.name)) == 1 else f"in {_path(level.key)}"

    counts = sorted(((spot(homes[level_id]), count) for level_id, count in per_level.items()), key=lambda item: (-item[1], item[0]))
    elsewhere = len(actors) - sum(per_level.values())
    if elsewhere:
        counts.append(("in a level the index does not hold", elsewhere))
    if len(counts) == 1:
        return f"{_count(len(actors), 'placed actor')} {counts[0][0]}"
    listed = ", ".join(f"{count} {where}" for where, count in counts[:MAX_LISTED])
    return f"{_count(len(actors), 'placed actor')}: {listed}" + (", ..." if len(counts) > MAX_LISTED else "")


def _split(nodes: list[Node]) -> tuple[list[Node], list[Node], list[Node]]:
    """``(assets, placed actors, stale)``.

    Actors are reported per level, not by name. The target of a stale reference is not an
    asset at all: nothing is saved there any more (see ``query.is_stale``).
    """
    stale = [node for node in nodes if query.is_stale(node)]
    chosen = {node.id for node in stale}
    actors = [node for node in nodes if node.kind == "actor" and node.id not in chosen]
    chosen.update(node.id for node in actors)
    return [node for node in nodes if node.id not in chosen], actors, stale


def _stale_text(stale: list[Node], along_the_way: bool = False) -> str:
    """Stale references as a sentence of their own: targets where nothing is saved any more.

    ``along_the_way`` is for an answer that covers indirect dependencies: there the
    references may be held by something the asset depends on, not by the asset itself.
    """
    if not stale:
        return ""
    actors = [node for node in stale if is_level_actor_package(node.key)]
    packages = [node for node in stale if not is_level_actor_package(node.key)]
    parts = []
    if packages:
        parts.append(f"{_count(len(packages), 'package')} where nothing is saved (deleted or moved): {_paths(packages)}")
    if actors:
        parts.append(f"{_count(len(actors), 'placed actor')} no longer saved")
    lead = "Along the way there are stale references to" if along_the_way else "It still references"
    return f" {lead} " + "; and ".join(parts) + "."


def _users_text(graph: Graph, asset: Node, found: list[tuple[Node, int]], deep: bool) -> str:
    name = _name(asset.name)
    assets, actors, _stale = _split([node for node, hops in found if hops == 1])
    if assets:
        line = f"{name} is referenced by {_count(len(assets), 'asset')} directly: {_names(assets)}"
        line += f"; and by {_placed(graph, actors)}." if actors else "."
    elif actors:
        line = f"{name} is referenced directly by {_placed(graph, actors)}."
    else:
        line = f"Nothing in the index references {name} ({_path(asset.key)})."
    more_assets, more_actors, _stale = _split([node for node, hops in found if hops > 1])
    if deep and (more_assets or more_actors):
        parts = []
        if more_assets:
            parts.append(f"{_count(len(more_assets), 'more asset')}: {_names(more_assets, 8)}")
        if more_actors:
            parts.append(_placed(graph, more_actors))
        line += f" Indirectly (up to {DEEP_HOPS} hops) by " + "; and by ".join(parts) + "."
    return line


def _users_count(graph: Graph, asset: Node) -> str:
    assets, actors, _stale = _split([node for node, _hops in query.referencers(graph, asset, 1)])
    return _count(len(assets), "asset") + (f" and {_count(len(actors), 'placed actor')}" if actors else "")


def _mention_at(text: str, entity: Entity) -> int:
    """Where the (lowercased) request names an entity, or -1 when it is not named word for word."""
    spelled = " ".join(entity.text.lower().split())
    found = re.search(rf"(?<![a-z0-9_]){re.escape(spelled)}(?![a-z0-9_])", text) if spelled else None
    if found:
        return found.start()
    # Matched from descriptive words ("the tall lamp" for BP_TallLamp): where those words are.
    spots = [match.start() for word in words(entity.text) if len(word) > 2 for match in [re.search(rf"\b{re.escape(word)}\b", text)] if match]
    return min(spots) if spots else -1


def _assets_named(graph: Graph, entity: Entity) -> list[Node]:
    """Every indexed asset an entity stands for, not only the few the decision kept."""
    keys = entity.resolved[:1] if entity.kind == "path" or not entity.exact else []
    nodes = [graph.node("asset", key) for key in keys] if keys else query.assets_named(graph, entity.text)
    if not nodes:
        nodes = [graph.node("asset", key) for key in entity.resolved]
    return [node for node in nodes if node is not None]


def _named(graph: Graph, decision: Decision, text: str) -> list[_Named]:
    """Entities that name indexed assets, in the order the request names them."""
    found = []
    for order, entity in enumerate(decision.entities):
        if not entity.resolved:
            continue
        assets = _assets_named(graph, entity)
        if assets:
            at = _mention_at(text, entity)
            found.append((at if at >= 0 else len(text) + order, _Named(entity, at, assets)))
    return [item for _position, item in sorted(found, key=lambda pair: pair[0])]


def _for_each(named: _Named, answer_one: Callable[[Node], GraphAnswer | None]) -> GraphAnswer | None:
    """The answer for every asset a name stands for: each of up to three, else the list."""
    first = answer_one(named.assets[0])
    if first is None or len(named.assets) == 1:
        return first
    name = _name(named.entity.text)
    if len(named.assets) > MAX_ANSWERED:
        return GraphAnswer(
            "ambiguous",
            f"{name} is ambiguous: {len(named.assets)} indexed assets have that name: {_paths(named.assets)}. "
            "Ask which one is meant, or name it by its path.",
            {"name": named.entity.text, "assets": [node.key for node in named.assets]},
        )
    answers = [(named.assets[0], first)] + [(node, answer) for node in named.assets[1:] for answer in [answer_one(node)] if answer is not None]
    lines = [f"{name} names {len(named.assets)} indexed assets; each is answered on its own:"]
    lines.extend(f"- {_path(node.key)}: {answer.text}" for node, answer in answers)
    return GraphAnswer(first.kind, "\n".join(lines), {"name": named.entity.text, "answers": [{"asset": node.key, **answer.as_dict()} for node, answer in answers]})


def _folder(decision: Decision) -> str:
    """The folder a question names: a content path that is no asset and no stale reference."""
    for entity in decision.entities:
        if entity.kind == "path" and not entity.resolved and not entity.stale and not entity.target and SAFE_PATH.match(entity.text):
            return entity.text.rstrip("/") + "/"
    return ""


# -- the scope an answer keeps to ------------------------------------------------------


def _words_without_names(text: str, entities: list[Entity]) -> tuple[list[str], dict[int, Entity]]:
    """The words of a lowercased request, with each name in it replaced by one empty word.

    Split into words, "M_Material_Rock" or "/Game/Materials" would read as a kind of asset.
    The second value maps the position of each empty word to the entity it stands for.
    """
    spans = []
    for entity in entities:
        spelled = " ".join(entity.text.lower().split())
        if entity.exact and spelled:
            spans += [(found.start(), found.end(), entity) for found in re.finditer(rf"(?<![a-z0-9_]){re.escape(spelled)}(?![a-z0-9_])", text)]
    tokens: list[str] = []
    owners: dict[int, Entity] = {}
    position = 0
    for start, end, entity in sorted(spans, key=lambda item: (item[0], -item[1])):
        if start < position:
            continue  # inside a longer name already taken out
        tokens += words(text[position:start])
        owners[len(tokens)] = entity
        tokens.append("")
        position = end
    return tokens + words(text[position:]), owners


def _entity_classes(graph: Graph, entity: Entity) -> set[str]:
    """Classes of the assets an entity stands for, or the class its name suggests."""
    nodes = [graph.node("asset", key) for key in entity.resolved]
    return {str(node.data.get("class") or "") for node in nodes if node is not None} or {entity.class_hint}


def _asked_kind(graph: Graph, lexicon: Lexicon, text: str, decision: Decision) -> str | None:
    """The one kind of asset an answer must keep to.

    The class the request names ("which materials does X use": Material), "" when it names
    none, and None when the rules cannot tell: several kinds, or a qualifier they do not
    understand ("the red materials", "State Tree task Blueprints"). A kind that describes a
    name in the request narrows nothing: one written next to a name of that kind ("the
    level Main", "the T_Rock texture"), one of the words a name was matched from ("the
    combat enemy's State Tree"), or one that says what the parent is ("as their base
    material").
    """
    text = AS_PARENT_PHRASE_RE.sub(" ", text)
    tokens, owners = _words_without_names(text, decision.entities)
    stems = [stem(token) for token in tokens]
    loose = [entity for entity in decision.entities if not entity.exact]
    asked: set[str] = set()
    for start, class_name in lexicon.asset_kind_spans(tokens):
        end = start + next((len(key) for key, name in lexicon.asset_nouns if name == class_name and tuple(stems[start:start + len(key)]) == key), 1)
        kinds = set(query.class_descendants(graph, class_name))
        described = [owners[index] for index in (start - 1, end) if index in owners] + loose
        if any(_entity_classes(graph, entity) & kinds for entity in described):
            continue
        if any(index not in owners and tokens[index] not in _PLAIN_LEADS for index in range(max(0, start - 2), start)):
            return None
        asked.add(class_name)
    return None if len(asked) > 1 else next(iter(asked), "")


def _in_scope(graph: Graph, nodes: list[Node], kind: str, folder: str) -> tuple[list[Node], list[Node]]:
    """``(the nodes of the kind and under the folder asked about, the rest)``."""
    kinds = set(query.class_descendants(graph, kind)) if kind else None
    keep: list[Node] = []
    rest: list[Node] = []
    for node in nodes:
        fits = (kinds is None or str(node.data.get("class") or "") in kinds) and (not folder or node.key.startswith(folder))
        (keep if fits else rest).append(node)
    return keep, rest


def _scope_words(kind: str, folder: str) -> tuple[str, str]:
    """``("Material asset", " under /Game/Props/")``: how an answer names its scope."""
    return (f"{_name(kind)} asset" if kind else "asset"), (f" under {_path(folder)}" if folder else "")


def _rest_text(graph: Graph, assets: list[Node], actors: list[Node]) -> str:
    """What a scoped answer leaves out, by class: "2 Material assets, 1 Skeleton asset"."""
    counts = sorted(Counter(str(node.data.get("class") or "") for node in assets).items(), key=lambda item: (-item[1], item[0]))
    parts = [_count(count, f"{_name(name)} asset") if name else f"{_count(count, 'asset')} of unknown class" for name, count in counts[:MAX_LISTED]]
    if len(counts) > MAX_LISTED:
        parts.append(_count(len(counts) - MAX_LISTED, "more kind"))
    text = ", ".join(parts)
    if actors:
        text += ("; and " if text else "") + _placed(graph, actors)
    return text


# -- class relations -------------------------------------------------------------------


def _relation(text: str, at: int, patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> str:
    """``"parents"`` or ``"children"`` when the text asks how classes relate, else ``""``.

    ``at`` is where the asset in question is named (-1: not word for word).
    """
    if _AS_PARENT.search(text):
        return "children"  # "blueprints that use X as their parent"
    found = [(match.start(), match.end(), kind) for kind, pattern in patterns for match in [pattern.search(text)] if match]
    if not found:
        return ""
    start, end, kind = min(found)
    if kind == "class":
        return "parents"  # "what class is X"
    before = 0 <= at < start
    if kind == "verb":
        if at < 0:
            # Not named word for word: "what is the tall lamp derived from?" ends on the
            # relation, "what derives from the tall lamp" names it after.
            rest = [word for word in words(text[end:]) if word not in _FILLER_AFTER]
            return "children" if rest else "parents"
        return "parents" if before else "children"
    of_after = bool(_OF_AFTER.match(text, end))
    if kind == "child":
        # "children of X", "X's children": X's children. "Is X a child of Y": X's parents.
        return "parents" if of_after and before else "children"
    # "parent of X", "X's parent class": X's parents. "Is X the parent of Y": X's children.
    return "children" if of_after and before else "parents"


_FAMILY_WORDS = (("verb", _DERIVE_VERB), ("child", _CHILD_NOUN))
_LINEAGE_WORDS = (("parent", _PARENT_NOUN), ("class", _WHAT_CLASS))


def _among(other: _Named | Entity | None, found: list[Node]) -> str:
    """Whether the second thing the question names is in the list just given."""
    if other is None:
        return ""
    if isinstance(other, _Named):
        label, wanted = other.entity.text, {("asset", node.key) for node in other.assets}
    else:
        label, wanted = other.class_hint or other.text, {("class", other.class_hint)}
    if not SAFE_NAME.match(label):
        return ""
    present = {(node.kind, node.key) for node in found}
    return f" {label} is among them." if wanted & present else f" {label} is not among them in the index."


def _parents(graph: Graph, asset: Node, other: _Named | Entity | None) -> GraphAnswer:
    lineage = query.blueprint_parents(graph, asset)
    own = [name for name, _depth, how in query.asset_class_chain(graph, asset) if how == "is"]
    own_class = own[0] if own else str(asset.data.get("class") or "asset")
    line = f"{_name(asset.name)} is a {_name(own_class)} at {_path(asset.key)}."
    if lineage:
        line += f" Its Blueprint class derives from {' -> '.join(_name(node.name) for node in lineage[:8])}."
        line += _among(other, lineage)
        parents = [node.name for node in lineage]
    else:
        # Not a Blueprint: what it derives from is its class and that class's parents.
        classes = [node for node in (graph.node("class", name) for name in own) if node is not None]
        if len(own) > 1:
            line += f" {_name(own_class)} derives from {' -> '.join(_name(name) for name in own[1:8])}."
        line += _among(other, classes)
        parents = own[1:]
    return GraphAnswer("class", line, {"asset": asset.key, "class": asset.data.get("class"), "parents": parents})


def _children(graph: Graph, node: Node, other: _Named | Entity | None) -> GraphAnswer:
    children = query.blueprint_children(graph, node)
    name = _name(node.name)
    if children:
        verb = "derives" if len(children) == 1 else "derive"
        line = f"{_count(len(children), 'Blueprint')} {verb} from {name}: {_names(children)}." + _among(other, children)
    else:
        line = f"No indexed Blueprint derives from {name}." + _among(other, [])
    return GraphAnswer("children", line, {node.kind: node.key, "children": [child.key for child in children]})


def _class_in_words(graph: Graph, text: str) -> Node | None:
    """A class that a relation question names as a plain word.

    "Derive from Character", "use Pawn as their parent": a single word is not an entity,
    so the word next to the relation is looked up as a class here.
    """
    candidates: list[str] = []
    for pattern in (_DERIVE_VERB, _CHILD_NOUN, _PARENT_NOUN):
        match = pattern.search(text)
        if match:
            candidates += [word for word in words(text[match.end():]) if word not in STOP_WORDS and word not in _FILLER_AFTER][:1]
    as_parent = _AS_PARENT.search(text)
    if as_parent:
        candidates += [word for word in words(text[:as_parent.start()]) if word not in STOP_WORDS][-1:]
    for word in candidates:
        found = graph.find_by_name("class", word)
        if found:
            return found[0]
    return None


def _class_family(graph: Graph, class_node: Node, direction: str) -> GraphAnswer:
    """A question about a class rather than an asset ("which Blueprints derive from Actor?")."""
    if direction == "children":
        return _children(graph, class_node, None)
    ancestors = [name for name, depth in query.class_ancestors(graph, class_node.key) if depth > 0]
    line = f"{_name(class_node.key)} derives from {' -> '.join(_name(name) for name in ancestors[:8])}." if ancestors else f"The index records no parent class of {_name(class_node.key)}."
    return GraphAnswer("class", line, {"class": class_node.key, "parents": ancestors})


# -- references ------------------------------------------------------------------------


def _scoped_dependencies(graph: Graph, asset: Node, found: list[tuple[Node, int]], deep: bool, kind: str, folder: str) -> GraphAnswer:
    """What an asset depends on, kept to the kind and folder the question names, and what else."""
    name = _name(asset.name)
    noun, where = _scope_words(kind, folder)
    assets, actors, stale = _split([node for node, hops in found if hops == 1])
    direct, others = _in_scope(graph, assets, kind, folder)
    rest = _rest_text(graph, others, actors)
    if direct:
        line = f"{name} depends on {_count(len(direct), noun)}{where} directly: {_names(direct)}."
        line += f" It also depends directly on {rest}." if rest else ""
    elif rest:
        line = f"{name} depends directly on no {noun}s{where}, only on {rest}."
    elif stale:
        line = f"{name} ({_path(asset.key)}) depends on nothing that is saved in the project."
    else:
        line = f"The index records no dependencies of {name} ({_path(asset.key)})."
    indirect = deep and len(found) > len(assets) + len(actors) + len(stale)
    every = direct
    if indirect:
        all_assets, _all_actors, stale = _split([node for node, _hops in found])
        every = _in_scope(graph, all_assets, kind, folder)[0]
        line += f" Including indirect dependencies (up to {DEEP_HOPS} hops): {_count(len(every), noun)}{where}" + (f": {_names(every, 8)}." if every else ".")
    line += _stale_text(stale, along_the_way=indirect)
    return GraphAnswer(
        "dependencies",
        line,
        {"asset": asset.key, "kind": kind, "folder": folder, "direct": [node.key for node in direct], "all": [node.key for node in every], "stale": [node.key for node in stale]},
    )


def _dependencies(graph: Graph, asset: Node, deep: bool, kind: str = "", folder: str = "") -> GraphAnswer:
    found = query.dependencies(graph, asset, DEEP_HOPS if deep else 1)
    if kind or folder:
        return _scoped_dependencies(graph, asset, found, deep, kind, folder)
    name = _name(asset.name)
    assets, actors, stale = _split([node for node, hops in found if hops == 1])
    if assets or actors:
        line = f"{name} depends on {_count(len(assets), 'asset')} directly: {_names(assets)}" if assets else f"{name} depends directly on {_placed(graph, actors)}"
        line += f"; and on {_placed(graph, actors)}." if assets and actors else "."
    elif stale:
        line = f"{name} ({_path(asset.key)}) depends on nothing that is saved in the project."
    else:
        line = f"The index records no dependencies of {name} ({_path(asset.key)})."
    indirect = deep and len(found) > len(assets) + len(actors) + len(stale)
    if indirect:
        all_assets, all_actors, stale = _split([node for node, _hops in found])
        line += f" Including indirect dependencies (up to {DEEP_HOPS} hops): {_count(len(all_assets), 'asset')}"
        line += f" and {_count(len(all_actors), 'placed actor')}." if all_actors else "."
    line += _stale_text(stale, along_the_way=indirect)
    gone = {node.id for node in stale}
    return GraphAnswer(
        "dependencies",
        line,
        {
            "asset": asset.key,
            "direct": [node.key for node, hops in found if hops == 1 and node.id not in gone],
            "all": [node.key for node, _ in found if node.id not in gone],
            "stale": [node.key for node in stale],
        },
    )


def _stale_subjects(graph: Graph, decision: Decision) -> tuple[list[Node], list[Entity]]:
    """``(stale targets the request names, its other names the index does not know)``.

    Only names that are no asset that exists are looked at. One name can stand for several
    stale targets (an asset deleted from two folders): all of them are returned.
    """
    targets: dict[int, Node] = {}
    unknown: list[Entity] = []
    for entity in decision.entities:
        if entity.kind not in ("asset", "path") or entity.resolved or entity.target:
            continue
        found = query.stale_named(graph, entity.text)
        for node in found:
            targets.setdefault(node.id, node)
        if not found and entity.kind == "asset":
            unknown.append(entity)  # a name, not a path: an unresolved path may be a folder full of assets
    return sorted(targets.values(), key=lambda node: node.key), unknown


def _still_referenced(graph: Graph, node: Node) -> tuple[str, list[Node]]:
    """Who still points at a stale target, as text, and the nodes."""
    users = [other for other, _hops in query.referencers(graph, node, 1)]
    assets, actors, _stale = _split(users)
    holders = ([f"{_count(len(assets), 'asset')}: {_names(assets)}"] if assets else []) + ([_placed(graph, actors)] if actors else [])
    return "; and by ".join(holders), users


def _stale_answer(graph: Graph, targets: list[Node], unknown: list[Entity]) -> GraphAnswer:
    """For names that only survive in other assets' references: say so, and who holds them."""
    lines = []
    referencers: dict[str, list[str]] = {}
    for node in targets[:MAX_ANSWERED]:
        holders, users = _still_referenced(graph, node)
        referencers[node.key] = [other.key for other in users]
        line = f"Nothing is saved at {_path(node.key)}: the asset was deleted or moved."
        if holders:
            line += f" The path is still referenced by {holders}."
        lines.append(line)
    if len(targets) > MAX_ANSWERED:
        rest = targets[MAX_ANSWERED:]
        lines.append(f"{_count(len(rest), 'more path')} with nothing saved that other assets still reference: {_paths(rest)}.")
    lines.extend(_unknown_lines(unknown))
    return GraphAnswer(
        "stale",
        "\n".join(lines),
        {"package": targets[0].key, "referencers": referencers[targets[0].key], "packages": [node.key for node in targets], "referencers_by_package": referencers},
    )


def _unknown_lines(unknown: list[Entity]) -> list[str]:
    """One line per name the index does not know, and a count of the rest."""
    lines = [f"{_name(entity.text)} is not in the project index." for entity in unknown[:MAX_ANSWERED]]
    if len(unknown) > MAX_ANSWERED:
        lines.append(f"{_count(len(unknown) - MAX_ANSWERED, 'more name')} in the question {'is' if len(unknown) - MAX_ANSWERED == 1 else 'are'} not in the project index either.")
    return lines


def _noting_old_paths(graph: Graph, named: _Named, answer: GraphAnswer | None) -> GraphAnswer | None:
    """Add what an answer about an existing asset would otherwise hide: stale references to
    a path of the same name. Moving an asset without fixing what pointed at it leaves these,
    and "nothing references X" would be read as "X is safe to change"."""
    if answer is None or named.entity.kind != "asset":
        return answer
    notes = []
    old = [node for node in query.stale_named(graph, named.entity.text)]
    for node in old[:MAX_ANSWERED]:
        holders, users = _still_referenced(graph, node)
        if users:
            notes.append(f"nothing is saved at {_path(node.key)}, which is still referenced by {holders}")
    if not notes:
        return answer
    text = answer.text + "\nAlso under this name: " + "; ".join(notes) + ". The asset may have been moved from there."
    return GraphAnswer(answer.kind, text, {**answer.data, "stale_namesakes": [node.key for node in old]})


def _scoped_users_text(graph: Graph, asset: Node, found: list[tuple[Node, int]], deep: bool, kind: str, folder: str) -> str:
    """Who references an asset, kept to the kind and folder the question names, and who else."""
    name = _name(asset.name)
    noun, where = _scope_words(kind, folder)
    assets, actors, _stale = _split([node for node, hops in found if hops == 1])
    direct, others = _in_scope(graph, assets, kind, folder)
    rest = _rest_text(graph, others, actors)
    if direct:
        line = f"{name} is referenced by {_count(len(direct), noun)}{where} directly: {_names(direct)}."
        line += f" It is also referenced directly by {rest}." if rest else ""
    elif rest:
        line = f"No {noun}{where} references {name} directly; it is referenced directly by {rest}."
    else:
        line = f"Nothing in the index references {name} ({_path(asset.key)})."
    if deep:
        more = _in_scope(graph, _split([node for node, hops in found if hops > 1])[0], kind, folder)[0]
        if more:
            line += f" Indirectly (up to {DEEP_HOPS} hops) by {_count(len(more), 'more ' + noun)}{where}: {_names(more, 8)}."
    return line


def _referencers(graph: Graph, asset: Node, deep: bool, kind: str = "", folder: str = "") -> GraphAnswer:
    found = query.referencers(graph, asset, DEEP_HOPS if deep else 1)
    if kind or folder:
        keep = {node.id for node in _in_scope(graph, _split([node for node, _hops in found])[0], kind, folder)[0]}
        return GraphAnswer(
            "referencers",
            _scoped_users_text(graph, asset, found, deep, kind, folder),
            {"asset": asset.key, "kind": kind, "folder": folder, "direct": [node.key for node, hops in found if hops == 1 and node.id in keep], "all": [node.key for node, _ in found if node.id in keep]},
        )
    return GraphAnswer(
        "referencers",
        _users_text(graph, asset, found, deep),
        {"asset": asset.key, "direct": [node.key for node, hops in found if hops == 1], "all": [node.key for node, _ in found]},
    )


def _actor_label(node: Node) -> str:
    return str(node.data.get("label") or "")


def _actor_kind(graph: Graph, kind: str) -> bool:
    """Whether a question's kind is placed actors: "Actor", or a class that derives from it."""
    return kind == "Actor" or (bool(kind) and query.is_subclass(graph, kind, "Actor"))


def _placed_users(graph: Graph, asset: Node, lookup: dict[str, Any], deep: bool) -> GraphAnswer | None:
    """Placed actors that use an asset, counted in the level the question names (or per level).

    "How many actors in L use X": the actors placed in L whose packages depend on X, at the
    depth asked for, of the class asked for. Actors in other levels are counted apart, so a
    number for L is never a number for the whole project. Labels are listed when the index
    records them.
    """
    kind = str(lookup.get("kind") or "")
    level_key = str(lookup.get("level") or "")
    level = graph.node("asset", level_key) if level_key else None
    if level_key and level is None:
        return None  # a level the index does not hold: no count for it
    found = query.referencers(graph, asset, DEEP_HOPS if deep else 1)
    actors = [node for node, _hops in found if node.kind == "actor" and not query.is_stale(node)]
    if kind and kind != "Actor":
        allowed = set(query.class_descendants(graph, kind))
        actors = [node for node in actors if str(node.data.get("class") or "") in allowed]
    name = _name(asset.name)
    how = "directly or through others (up to {} hops)".format(DEEP_HOPS) if deep else "directly"
    noun = f"{_name(kind)} actor" if kind and kind != "Actor" else "placed actor"
    if level is None:
        verb = "uses" if len(actors) == 1 else "use"
        if not actors:
            line = f"No {noun} in the index uses {name} {how}."
        else:
            line = f"{_placed(graph, actors)} {verb} {name} {how}." if noun == "placed actor" else f"{_count(len(actors), noun)} {verb} {name} {how}: {_placed(graph, actors)}."
        return GraphAnswer("placed", line, {"asset": asset.key, "kind": kind, "level": "", "actors": [node.key for node in actors]})
    homes = query.actor_levels(graph, actors)
    inside = [node for node in actors if node.id in homes and homes[node.id].id == level.id]
    where = _name(level.name) if len(graph.find_by_name("asset", level.name)) == 1 else _path(level.key)
    line = f"{_count(len(inside), noun)} in {where} {'uses' if len(inside) == 1 else 'use'} {name} {how}."
    labels = sorted({_actor_label(node) for node in inside if _actor_label(node)})
    shown = [label for label in labels if SAFE_NAME.match(label)]
    if shown:
        line += f" Their labels: {', '.join(shown[:MAX_LISTED])}" + (f", +{len(shown) - MAX_LISTED} more" if len(shown) > MAX_LISTED else "") + "."
    others = len(actors) - len(inside)
    if others:
        line += f" Another {others} in other levels."
    return GraphAnswer("placed", line, {"asset": asset.key, "kind": kind, "level": level.key, "count": len(inside), "actors": [node.key for node in inside], "elsewhere": others})


def _with_total(answer: GraphAnswer | None, kind: str) -> GraphAnswer | None:
    """For "how many ... directly or through others": the total, said once."""
    if answer is None or "all" not in answer.data:
        return answer
    total = len(answer.data["all"])
    direct = len(answer.data.get("direct") or [])
    noun = f"{_name(kind)} asset" if kind else "asset"
    text = answer.text + f" In all: {_count(total, noun)} ({direct} direct, {total - direct} through others)."
    return GraphAnswer(answer.kind, text, answer.data)


def _unused_one(graph: Graph, asset: Node) -> GraphAnswer:
    """What references X, which is what "is X unused?" asks: not a list of the whole project."""
    found = query.referencers(graph, asset, 1)
    line = _users_text(graph, asset, found, deep=False)
    if found:
        line += " So it is in use."
    elif query.is_primary_asset(asset):
        line += " It is a level or another primary asset, which the project loads by name: that alone does not make it unused."
    return GraphAnswer("unused", line, {"asset": asset.key, "referencers": [node.key for node, _hops in found], "unused": not found})


def _unused_list(graph: Graph, class_name: str, folder: str) -> GraphAnswer:
    everything = query.unused_assets(graph, class_name, folder, include_primary=True)
    nodes = [node for node in everything if not query.is_primary_asset(node)]
    noun = f"{class_name} asset" if class_name else "asset"
    where = f" under {folder}" if folder else ""
    if nodes:
        line = f"{_count(len(nodes), noun)}{where} {'has' if len(nodes) == 1 else 'have'} no referencers in the index: {_names(nodes)}."
    else:
        line = f"No unreferenced {noun}s{where} in the index."
    skipped = len(everything) - len(nodes)
    if skipped:
        line += f" Levels and other primary assets are not counted ({skipped} here): the project loads them by name, not through references."
    return GraphAnswer("unused", line, {"class": class_name, "folder": folder, "assets": [node.key for node in nodes]})


# -- the lookup ------------------------------------------------------------------------


def answer_lookup(graph: Graph, lexicon: Lexicon, decision: Decision) -> GraphAnswer | None:
    """Answer a lookup question from the graph, or return None when it cannot.

    An answer is about the first asset the question names (and, where the question relates
    two, the second). Any other name in it that is no asset in the index gets a line of its
    own, so it is not passed over in silence.
    """
    answer = _lookup(graph, lexicon, decision)
    if answer is None or answer.kind in ("stale", "missing", "candidates"):
        return answer  # these already speak about the names the index does not hold
    gone: list[Node] = []
    unknown: list[Entity] = []
    for entity in decision.entities:
        if entity.kind != "asset" or entity.resolved or entity.target:
            continue
        stale = query.stale_named(graph, entity.text)
        gone.extend(stale)
        if not stale:
            unknown.append(entity)
    if not gone and not unknown:
        return answer
    lines = [answer.text]
    if gone:
        lines.append(f"Nothing is saved at {_paths(gone, MAX_ANSWERED)} any more, though other assets still reference {'it' if len(gone) == 1 else 'them'}.")
    lines.extend(_unknown_lines(unknown))
    return GraphAnswer(answer.kind, "\n".join(lines), {**answer.data, "not_in_index": [entity.text for entity in unknown], "stale_names": [node.key for node in gone]})


def _lookup(graph: Graph, lexicon: Lexicon, decision: Decision) -> GraphAnswer | None:
    text = " ".join(decision.request.lower().replace("’", "'").split())
    named = _named(graph, decision, text)
    subject = named[0] if named else None
    used = subject  # what a question about what uses what is about
    lookup = decision.lookup
    if lookup is not None:
        # The thing used, not the level it is asked about ("how many actors in L use X" is
        # about X). A subject the index cannot stand for is no reason to answer about
        # another name instead. (Class family questions read both names their own way.)
        used = next((item for item in named if item.entity.text == lookup.get("subject")), None)
        if used is None and lookup.get("subject_paths"):
            return None
    other = named[1] if len(named) > 1 else next((item for item in decision.entities if item.kind == "class" and item.class_hint), None)
    folder = _folder(decision)
    # An index built without asset dependencies (the in-editor cache) cannot say what
    # references what. Declining sends the question to the live tools instead.
    has_dependencies = graph.get_meta("asset_dependencies", True) is not False
    # The decision engine's operations settle the direction when it recognized one:
    # "what does X use" asks for X's dependencies, "does anything use X" for its users.
    breaks = bool(_BREAKS.search(text))
    wants_users = "where_used" in decision.operations or breaks or ("depends_on" not in decision.operations and bool(_REFERENCED.search(text)))
    wants_dependencies = not breaks and ("depends_on" in decision.operations or ("where_used" not in decision.operations and bool(_DEPENDS.search(text))))
    deep = breaks or bool(_DEEP.search(text)) or (lookup is not None and int(lookup.get("depth") or 1) > 1)
    # The kind of asset an answer keeps to: a class, "" for any kind, None when unclear. The
    # decision's lookup names it when the words before the thing asked about do.
    kind = _asked_kind(graph, lexicon, text, decision)
    if lookup is not None and kind is not None and lookup.get("kind") and lookup["kind"] != "Actor":
        kind = lookup["kind"]

    # A name that is no asset any more but is still referenced: say that, whatever was
    # asked about it. Answering about the whole project instead would be a different answer.
    if subject is None and has_dependencies and (wants_users or wants_dependencies or _UNUSED.search(text) or _EXISTS.search(text) or _WHERE.search(text)):
        targets, unknown = _stale_subjects(graph, decision)
        if targets:
            return _stale_answer(graph, targets, unknown)

    if _UNUSED.search(text):
        if not has_dependencies:
            return None
        if subject is not None:
            return _noting_old_paths(graph, subject, _for_each(subject, lambda asset: _unused_one(graph, asset)))
        if kind is None:
            return None  # a kind the rules cannot pin down: not a list of every unused asset instead
        return _unused_list(graph, kind, folder)

    if subject is not None:
        at = subject.at
        if lookup is not None and lookup.get("relation") == "referencers" and (lookup.get("level") or _actor_kind(graph, str(lookup.get("kind") or ""))):
            # "How many actors in L use X": placed actors, counted in L.
            if not has_dependencies or used is None:
                return None
            return _for_each(used, lambda asset: _placed_users(graph, asset, lookup, deep))

        def level(asset: Node) -> GraphAnswer | None:
            # Placed actors by class answer "what is in Main", not "which static meshes are in Main".
            if asset.data.get("class") != "World" or not _LEVEL.search(text) or wants_users or kind != "":
                return None
            counts = query.level_contents(graph, asset)
            if not counts:
                return None
            listing = ", ".join(f"{count} {_name(name)}" for name, count in counts.most_common(MAX_LISTED))
            return GraphAnswer("level", f"{_name(asset.name)} holds {sum(counts.values())} placed actors: {listing}.", {"level": asset.key, "classes": dict(counts)})

        def family(patterns: tuple[tuple[str, re.Pattern[str]], ...]) -> Callable[[Node], GraphAnswer | None]:
            direction = "" if breaks else _relation(text, at, patterns)

            def answer(asset: Node) -> GraphAnswer | None:
                if direction == "parents":
                    return _parents(graph, asset, other)
                if direction == "children":
                    return _children(graph, asset, other)
                return None

            return answer

        # Derive and child words outrank reference words ("which Blueprints are derived
        # from X" is not "what uses X"); "what class" and "parent" words do not.
        for answer_one in (level, family(_FAMILY_WORDS)):
            answer = _for_each(subject, answer_one)
            if answer is not None:
                return answer
        if wants_dependencies or wants_users:
            if not has_dependencies or kind is None or used is None:
                return None  # no references in the index, a kind the rules cannot pin down, or a subject it does not hold
            if wants_dependencies:
                return _for_each(used, lambda asset: _dependencies(graph, asset, deep, kind, folder))
            total = bool(lookup and lookup.get("count") and deep and kind)
            return _noting_old_paths(graph, used, _for_each(used, lambda asset: _with_total(_referencers(graph, asset, deep, kind, folder), kind) if total else _referencers(graph, asset, deep, kind, folder)))
        answer = _for_each(subject, family(_LINEAGE_WORDS))
        if answer is not None:
            return answer
    else:
        # A class, not an asset ("which Blueprints derive from Actor?"), read the same way.
        named_class = graph.node("class", other.class_hint) if isinstance(other, Entity) else None
        at = _mention_at(text, other) if named_class is not None else -1
        direction = _relation(text, at, _FAMILY_WORDS) or ("" if wants_users or wants_dependencies else _relation(text, at, _LINEAGE_WORDS))
        if direction:
            class_node = named_class or _class_in_words(graph, text)
            # Nothing to answer it for: a list of every Blueprint would not be an answer.
            return _class_family(graph, class_node, direction) if class_node is not None else None

    listing = bool(_COUNT.search(text) or re.search(r"\b(?:list|show|which|what are|give me|find)\b.*\b(?:all|every)\b", text) or (subject is None and re.search(r"^(?:list|show|which)\b", text)))
    # "Is there a texture in /Game/Props?", "where are the levels under /Game/Maps": a folder
    # asked about on its own, with no other name in the question.
    unnamed = not any(entity.kind == "asset" and not entity.resolved and not entity.target for entity in decision.entities)
    in_folder = bool(folder) and subject is None and unnamed and bool(_EXISTS.search(text) or _WHERE.search(text))
    if (listing or in_folder) and kind:
        nodes = query.assets_of_class(graph, kind, folder=folder)
        where = f" under {folder}" if folder else ""
        return GraphAnswer(
            "list",
            f"{_count(len(nodes), kind + ' asset')}{where}: {_names(nodes)}." if nodes else f"No {kind} assets{where} in the index.",
            {"class": kind, "folder": folder, "assets": [node.key for node in nodes]},
        )
    # A kind that is named but unclear is not answered with a count of every asset.
    if kind == "" and ((_COUNT.search(text) and re.search(r"\bassets?\b", text)) or in_folder):
        counts = query.class_counts(graph, folder)
        where = f" under {folder}" if folder else ""
        if not counts:
            return GraphAnswer("counts", f"No assets{where} in the index.", {"classes": {}, "folder": folder})
        listing_text = ", ".join(f"{count} {_name(name)}" for name, count in counts.most_common(MAX_LISTED))
        return GraphAnswer("counts", f"{sum(counts.values())} assets{where}: {listing_text}.", {"classes": dict(counts), "folder": folder})

    if subject is not None and (_WHERE.search(text) or _EXISTS.search(text)):

        def locate(asset: Node) -> GraphAnswer:
            line = f"{_label(asset)}."
            if has_dependencies:
                line += f" Referenced by {_users_count(graph, asset)} in the index."
            return GraphAnswer("locate", line, {"asset": asset.key, "object_path": query.object_path(asset)})

        return _noting_old_paths(graph, subject, _for_each(subject, locate))

    if subject is None and (_EXISTS.search(text) or _WHERE.search(text)):
        # A folder the index lists assets under is not missing ("is there a T_Rock under /Game/Tex?").
        unresolved = [item for item in decision.entities if item.kind in ("asset", "path") and not item.resolved and not item.folder]
        if unresolved:
            return GraphAnswer("missing", f"{_name(unresolved[0].text) if unresolved[0].kind == 'asset' else _path(unresolved[0].text)} is not in the project index.", {"name": unresolved[0].text})
        content = [stem(word) for word in words(decision.request) if word not in STOP_WORDS and len(word) > 2]
        hits = graph.search(SCOPE_ASSET, content, limit=5)
        nodes = graph.nodes_by_ids(node_id for node_id, _ in hits)
        candidates = [nodes[node_id] for node_id, score in hits if node_id in nodes and score >= 4.0 and SAFE_NAME.match(nodes[node_id].name)]
        if candidates:
            return GraphAnswer("candidates", "Closest assets by name: " + "; ".join(_label(node) for node in candidates) + ".", {"assets": [node.key for node in candidates]})
    return None
