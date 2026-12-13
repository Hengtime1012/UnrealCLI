"""The decision engine: work out what is being asked before any model sees it.

Given a request in plain language it produces a ``Decision``:

* **intent**: one of ``lookup`` (answerable from the project graph), ``inspect`` (needs a
  live read), ``mutate`` (one change), ``build`` (several steps), ``debug``, ``code``,
  ``conceptual`` (no tools needed);
* **domains** and **verb** class, from the lexicon;
* **entities**: asset paths, asset names and class names found in the text, resolved
  against the knowledge graph when one is available; placed actors found by their label
  (live, from a resolver the caller passes, or in the index); classes named in words
  ("point light");
* **subjects**: what the request acts on (an actor, a component, the level, an asset, a
  Blueprint), and the **operations** that apply: first steps and the steps a task of that
  shape closes with, each with the conditions the vocabulary gives it;
* a **lookup** for a question about what uses what: the relation, the thing used (not the
  level it is asked about), the kind of asset the answer keeps to, the depth, whether it
  asks how many, and the level it is scoped to;
* a **route** (answer from the graph, hand the model a context pack, or pass through),
  a **model tier**, and a tool and token **budget**.

It is rule based on purpose. It runs in well under a millisecond, costs no tokens, can be
read and unit-tested, and every decision carries the reasons that produced it. When the
rules are unsure the confidence is low, and low confidence widens the pack and keeps the
engine's own discovery tools in play, so a wrong guess costs tokens, not capability.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .graph import query
from .graph.store import Graph
from .lexicon import Lexicon
from .text import STOP_WORDS, non_ascii_share, normalize_name, singular, split_identifier, stem, strip_negated, words

INTENTS = ("lookup", "inspect", "mutate", "build", "debug", "code", "conceptual")

ROUTE_GRAPH = "graph"  # answer from the knowledge graph, no model call needed
ROUTE_PACK = "pack"  # hand the model a context pack
ROUTE_DISCOVER = "pack+discovery"  # pack, but tell the model discovery is likely needed
ROUTE_DIRECT = "direct"  # no tools: a conceptual question

# Boundaries are spelled out in ASCII: with Unicode word boundaries a name glued to text in
# another script has no boundary on that side and would be missed.
_B = r"(?<![A-Za-z0-9_])"
_E = r"(?![A-Za-z0-9_])"
_PATH_RE = re.compile(r"(?<![A-Za-z0-9_/.])/(?:[A-Za-z][A-Za-z0-9_]*)(?:/[A-Za-z0-9_.\-]+)+")
_QUOTED_RES = [re.compile(r"(?<![A-Za-z0-9])" + quote + r"([^" + quote + r"\n]{2,80})" + quote + r"(?![A-Za-z0-9])") for quote in ('"', "'", "`")]
_NAME_RE = re.compile(_B + r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+" + _E)
_CAMEL_RE = re.compile(_B + r"(?:(?:[A-Z][a-z0-9]+){2,}[A-Z]?|[A-Z]{2,}[a-z][A-Za-z0-9]+)" + _E)
# "DG_MuscleJiggle", "Style_MenuButton": a short capitalized prefix, an underscore, a
# capitalized rest. Read as an asset name even when no prefix convention is known.
_ASSET_LIKE_RE = re.compile(r"^[A-Z][A-Za-z0-9]{0,7}_[A-Z0-9][A-Za-z0-9_]*$")
_KIND_THEN_NAME_RE = re.compile(
    r"\b(?:level|map|blueprint|material|texture|mesh|asset|actor|widget|sequence|montage|animation|sound|system|table)\s+(?:called\s+|named\s+)?([A-Za-z][A-Za-z0-9]{2,})\b",
    re.IGNORECASE,
)
# "the Arena level", "in Arena": a capitalized plain word next to a level word, or after "in",
# names a level when a level is called that.
_LEVEL_NAME_RES = (
    re.compile(r"\b([A-Z][A-Za-z0-9]{2,})\s+(?:level|map)\b"),
    re.compile(r"\b(?:in|inside|within)\s+([A-Z][A-Za-z0-9]{2,})\b"),
)

# Phrases are matched on lowercase text with single spaces.
_LOOKUP_PATTERNS = [
    r"\bwhere (?:is|are|do|does|did) [^.;?!]{0,80}\b(?:used|referenced|use|live|located|defined|stored|placed)\b",
    r"\bwhere(?:'s| is| are) (?:the |my |our )?\S+",
    r"\b(?:what|which|who) (?:\w+ ){0,4}(?:uses?|using|references?|referencing|depends? on|point(?:s)? to|relies on)\b",
    r"\b(?:what|which) (?:\w+ ){0,3}(?:does|do) [^.;?!]{0,80} (?:use|reference|depend on|need|require)\b",
    r"\b(?:referencers?|references|dependenc(?:y|ies)|dependents?) (?:of|for|on)\b",
    r"\bused by\b|\bin use\b|\bunused\b|\borphan(?:ed)?\b",
    r"\bhow many\b|\bcount (?:of|the|all|how)\b|\bnumber of\b",
    r"\b(?:list|show|find|give me|what are|which are) (?:me )?(?:all |every |the |our |my )?(?:\w+ ){0,3}(?:assets?|blueprints?|materials?|textures?|meshes|levels?|maps?|widgets?|sequences?|animations?|montages?|sounds?|actors?)\b",
    r"\bdoes [^.;?!]{0,80} exist\b|\bis there (?:a|an|any)\b|\bdo we have\b|\bdo i have\b",
    r"\bwhat (?:class|type|kind) (?:is|of)\b|\bwhat is the parent\b|\bparent class of\b|\bchild(?:ren)? of\b|\bsubclass(?:es)? of\b|\bderive[sd]? from\b|\binherits? from\b|\bthe parent of\b",
    r"\bwhat does [^.;?!]{0,60} (?:extend|inherit)\b|\bwhat (?:\w+ ){0,2}(?:derives?|inherits?|extends?) (?:from )?\S+",
    r"\bwhat(?:'s| is) in (?:the |my )?(?:level|map)\b|\bwhat would break\b|\bsafe to delete\b",
    r"\bdoes (?:anything|something|anyone) (?:\w+ )?(?:use|reference|depend on|need)\b|\bis (?:\w+ )?(?:used|referenced) (?:anywhere|by anything|at all)\b",
    r"\bwhat(?:'s| is| will| might)? (?:going to |gonna )?break|\bwhat breaks\b|\b(?:will|would|could) (?:anything|something) break\b|\bcan i (?:safely )?(?:delete|remove)\b",
]
# "Which blueprints spawn NS_Sparks?": asking for assets by their relation to a named one.
_WHICH_ASSETS_RE = re.compile(
    r"^(?:which|what) (?:of (?:the|our|my) )?(?:(?!does\b|do\b|did\b|is\b|are\b|was\b|were\b|can\b|could\b|will\b|would\b|should\b|has\b|have\b)\w+ ){0,2}"
    r"(?:blueprints?|materials?|instances?|widgets?|levels?|maps?|sequences?|meshes|animations?|montages?|"
    r"actors?|assets?|contexts?|trees?|queries|tables?|systems?|effects?|sounds?|textures?)\b"
)
_LIST_ALL_RE = re.compile(r"^(?:list|show|find|give me|count|what are|which are)\b[^.;?!]{0,40}\b(?:all|every|each)\b")
_ANYTHING_USES_RE = re.compile(r"\bdoes (?:anything|something|anyone|any(?:one| \w+)?)\b")
# Verbs that either ask to see data or ask to make something visible: no preference.
_VIEW_VERBS = frozenset({"show", "display", "visualize", "visualise", "preview", "highlight"})
_WH_WORDS = frozenset({"what", "which", "where", "who", "whose", "why"})
_CLAUSE_LEADS = frozenset({"then", "also", "and", "please", "next", "finally", "afterwards", "now", "in", "to", "just"})
# Where one request ends and the next begins.
_CLAUSE_SPLIT_RE = re.compile(r"(?:[;.!?]\s+|,\s*(?:and\s+|then\s+)*|\s+and\s+then\s+|\s+then\s+|\s+and\s+)")
# The rules read at most this much of a prompt and this many names: a pasted log is not a request.
MAX_REQUEST_CHARS = 6000
MAX_ENTITIES = 24
# Longer than this is no asset name or content path but a run of text: the most a pack
# prints of either (text.SAFE_NAME, text.SAFE_PATH).
MAX_NAME_CHARS = 96
MAX_PATH_CHARS = 240
# Common function words of a few Latin-script languages, none of them also an English word
# ("a", "in", "die", "also", "no" are left out). Requests in these languages pass the
# non-ASCII test, since their letters are mostly ASCII, but the English rules misread them.
_FUNCTION_WORDS = {
    "Spanish": frozenset("el la los las del al de un una que qué por para con es en se su sus como pero más está esta este cuando también".split()),
    "French": frozenset("le la les des du de un une est et avec sur dans ce cette qui que ne pas je vous nous au aux sont être".split()),
    "German": frozenset("der das des und ist nicht mit auf für von zu ein eine einen dem ich bitte wie auch oder aber sie wird kann soll".split()),
    "Portuguese": frozenset("os da das dos de uma não para por que se seu sua são está você".split()),
    "Italian": frozenset("il la le gli della dello delle degli che di del con un una sono è questo questa anche".split()),
}
# Words with their inner hyphens and apostrophes: "un-hide" is English, "un" is not.
_LANGUAGE_WORD_RE = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")


def _latin_language(text: str) -> str:
    """The language other than English that a request is written in, or "" when unsure.

    A stop-word test, kept small and cautious: at least two function words of one
    language, a quarter of the words or more, and more of them than English stop words.
    Quoted text is a name or a label, not the language of the request, and is left out.
    """
    for pattern in _QUOTED_RES:
        text = pattern.sub(" ", text)
    tokens = [token for token in _LANGUAGE_WORD_RE.findall(text.lower()) if len(token) > 1]
    english = sum(1 for token in tokens if token in STOP_WORDS)
    best, hits = "", 0
    for language, function_words in _FUNCTION_WORDS.items():
        count = sum(1 for token in tokens if token in function_words)
        if count > hits:
            best, hits = language, count
    return best if hits >= 2 and hits >= 0.25 * len(tokens) and hits > english else ""


# "what does X use" / "where does the game use X": who is the subject of "does"?
_DOES_USE_RE = re.compile(r"\bdoes\b(?P<subject>[^.;?!]{0,60}?)\b(?:use|reference|depend on|need|require|rely on)\b(?P<object>[^.;?!]{0,60})")
# A name that follows one of these is being given to something new, or is where it goes.
_NAMED_LEAD = r"\b(?:called|named)\s+[\"'`]?"
_RENAMED_LEAD = r"\b(?:rename|renamed|renaming|duplicate|copy|clone|save|export|move|convert)\b[^.;?!]{0,80}\b(?:to|as|into)\s+[\"'`]?"


def _is_new_name(request: str, name: str) -> bool:
    """Is ``name`` being given to something ("called X", "rename A to X") rather than referred to?"""
    tail = re.escape(name) + _E
    return bool(re.search(_NAMED_LEAD + tail, request, re.IGNORECASE) or re.search(_RENAMED_LEAD + tail, request, re.IGNORECASE))


# -- relationship questions ("what uses X", "how many actors in L use X") ----------------

LOOKUP_DEEP_HOPS = 4  # how far a question about indirect users follows references (as the graph answers do)
# "use", "reference", "depend on" and the like, in the active voice.
_RELATION_VERB_RE = re.compile(r"\b(?:uses?|using|referenc(?:e|es|ing)|refers? to|referring to|depends? on|depending on|rel(?:y|ies) on|points? to|pointing to)\b")
# What "does X ..." asks for: X's dependencies.
_DOES_VERB_RE = re.compile(r"\b(?:uses?|referenc(?:e|es)|refers? to|depends? on|rel(?:y|ies) on|points? to|needs?|requires?)\b")
_USED_BY_RE = re.compile(r"\b(?:used|referenced|needed|required) by\b")
_PASSIVE_RE = re.compile(r"\b(?:used|referenced|needed|required)\b")
_DOES_RE = re.compile(r"\b(?:does|do|did)\b")
# "have X as their base material", "with X as its parent": X is the parent; the rest derive from it.
_AS_PARENT_RE = re.compile(r"\bas (?:its|their|the|a|an) (?:[a-z]+ ){0,2}?(?:parent|base)\b")
# The same phrase with the word after it: a kind there ("base material") describes the parent,
# not what the question asks for. So does one in the words for the depth ("directly or through
# another instance"): it describes the links of the chain.
AS_PARENT_PHRASE_RE = re.compile(
    r"\bas (?:its|their|the|a|an) (?:[a-z]+ ){0,2}?(?:parent|base)\b(?: [a-z]+)?"
    r"|\bthrough (?:an? )?(?:other|another|others|any|one or more)\b(?: [a-z]+)?"
)
_FROM_PARENT_RE = re.compile(r"\b(?:derived|derives?|deriving|inherit(?:s|ed|ing)?|based|built) (?:directly |indirectly |only )?(?:from|on)\b")
_OF_PARENT_RE = re.compile(r"\b(?:children|child|instances|subclass(?:es)?|descendants?|derivatives?) of\b")
_DEPENDENCIES_OF_RE = re.compile(r"\bdependenc(?:y|ies) (?:of|for)\b")
_REFERENCERS_OF_RE = re.compile(r"\b(?:referencers?|dependents?|users) (?:of|for)\b")
_BREAK_RE = re.compile(r"\bbreak\b|\bsafe(?:ly)? to (?:delete|remove)\b|\bcan i (?:safely )?(?:delete|remove)\b")
# Words that ask for more than the direct users: "directly or through another instance".
_DEEP_RE = re.compile(
    r"\bthrough (?:an? )?(?:other|another|others|any)\b|\bindirect(?:ly)?\b|\btransitive(?:ly)?\b|\brecursive(?:ly)?\b"
    r"|\bdown the (?:chain|line|tree)\b|\ball the way\b|\bat any depth\b|\bin (?:the|their|its) chain\b|\bdownstream\b|\bupstream\b"
)
_COUNT_RE = re.compile(r"\bhow many\b|\bcount\b|\bnumber of\b")
# A question form: what a relationship question opens with, or a request to report.
_QUESTION_LEAD_RE = re.compile(r"^(?:what|which|who|whose|where|how|is|are|does|do|did|can|could|will|would|list|show|find|count|tell|give|get|name)\b")
_SCOPE_LEAD_RE = re.compile(r"\b(?:in|inside|within|on|from|of|across) (?:the |my |our |this )?$")
_PLACED_WORDS = frozenset({"placed", "copy", "instance"})  # placed actors, when the question is about a level
LEVEL_WORDS = frozenset({"level", "map", "scene", "world", "outliner", "sublevel"})


@dataclass
class _Mention:
    """Where a request names an entity, in its lowercased text."""

    start: int
    end: int
    entity: Entity


def _mentions(text: str, entities: list[Entity]) -> list[_Mention]:
    """Each named entity's first place in ``text``, in order; one matched from descriptive
    words stands where its first such word does."""
    found = []
    for entity in entities:
        if entity.target or entity.kind not in ("asset", "path"):
            continue
        spelled = " ".join(entity.text.lower().split())
        match = re.search(rf"(?<![a-z0-9_]){re.escape(spelled)}(?![a-z0-9_])", text) if spelled else None
        if match is None and not entity.exact:
            match = next((hit for word in words(entity.text) if len(word) > 2 for hit in [re.search(rf"\b{re.escape(word)}\b", text)] if hit), None)
        if match is not None:
            found.append(_Mention(match.start(), match.end(), entity))
    return sorted(found, key=lambda item: item.start)


def _after(mentions: list[_Mention], at: int) -> _Mention | None:
    return next((item for item in mentions if item.start >= at), None)


def _before(mentions: list[_Mention], at: int) -> _Mention | None:
    return next((item for item in reversed(mentions) if item.end <= at), None)


def _relation_of(text: str, mentions: list[_Mention], levels: set[int]) -> tuple[str, _Mention, bool] | None:
    """``(relation, subject, parent wording)`` for a question about what uses what, or None.

    The subject is the thing being used or depended on: the name after "use" or "derived
    from", before "is used by" or "as their parent". A level named as the place the question
    is about ("in L") is a scope, never the subject, unless it is all the question names.
    """
    subjects = [item for item in mentions if id(item.entity) not in levels] or mentions
    if not subjects:
        return None
    for pattern in (_AS_PARENT_RE,):
        match = pattern.search(text)
        if match and _before(subjects, match.start()):
            return "referencers", _before(subjects, match.start()), True
    for pattern in (_FROM_PARENT_RE, _OF_PARENT_RE):
        match = pattern.search(text)
        if match and _after(subjects, match.end()):
            return "referencers", _after(subjects, match.end()), True
    match = _DEPENDENCIES_OF_RE.search(text)
    if match and _after(subjects, match.end()):
        return "dependencies", _after(subjects, match.end()), False
    match = _REFERENCERS_OF_RE.search(text)
    if match and _after(subjects, match.end()):
        return "referencers", _after(subjects, match.end()), False
    match = _USED_BY_RE.search(text)
    if match:
        user = _after(subjects, match.end())
        if user is not None and re.fullmatch(r"\s*(?:the |a |an |my |our )?", text[match.end():user.start]):
            return "dependencies", user, False  # "the textures used by MI_Rock": what MI_Rock uses
        used = _before(subjects, match.start())
        if used is not None:
            return "referencers", used, False  # "is MI_Rock used by anything"
    does = _DOES_RE.search(text)
    if does:
        verb = _DOES_VERB_RE.search(text, does.end())
        if verb:
            inside = [item for item in subjects if does.end() <= item.start and item.end <= verb.start()]
            if inside:
                return "dependencies", inside[0], False  # "what does X use"
            after = _after(subjects, verb.end())
            if after is not None:
                return "referencers", after, False  # "does anything use X"
    if _BREAK_RE.search(text):
        return "referencers", subjects[0], False
    verb = _RELATION_VERB_RE.search(text)
    if verb:
        after = _after(subjects, verb.end())
        if after is not None:
            return "referencers", after, False  # "which blueprints use X", "how many actors in L use X"
        before = _before(subjects, verb.start())
        if before is not None:
            return "dependencies", before, False  # "the textures MI_Rock uses"
    passive = _PASSIVE_RE.search(text)
    if passive and re.search(r"\b(?:where|is|are|was|were|still|anywhere|unused)\b", text):
        used = _before(subjects, passive.start())
        if used is not None:
            return "referencers", used, False  # "where is X used", "is X referenced anywhere"
    return None
_CONCEPTUAL_PATTERNS = [
    r"^(?:how do i|how do you|how to|how can i|how would i|how should i|what'?s the best way|what is the best way)\b",
    # "How does a curve atlas get sampled?", "Is a motion trail the path of the control?": about Unreal, not this project.
    r"^(?:how|why|when|where) (?:do|does|did|is|are|would|can) (?!i\b|we\b|you\b|my\b|our\b|this\b|these\b|the\b)",
    r"^(?:is|are|does|do|can) (?:a|an) ",
    r"\bdifferent from\b|\bmakes? sense\b|\bunder the hood\b|\bwhen (?:would|should|do) (?:i|you|we)\b|\bwhich (?:one )?(?:would|should) (?:you|i|we)\b|\bwhat(?:'s| is) the point of\b",
    r"\bi don'?t (?:get|understand)\b|\btrying to understand\b|\bwhy (?:does|do|would) (?:everyone|people|anyone)\b",
    # Writing that has nothing to do with the editor.
    r"\bwrite (?:me )?(?:a |an )?(?:short |quick |brief )?(?:bio|biography|email|e-mail|tweet|blog post|cover letter|resume|poem|story|speech|essay|recipe)\b",
    r"^(?:what is|what's|what are|what does) (?:a |an |the )?[\w ]{1,40}\??$",
    r"\bexplain\b|\bdifference between\b|\bbest practices?\b|\bpros and cons\b|\bwhen should i\b|\bshould i use\b|\bwhat does [^.;?!]{0,60} mean\b",
    r"\btutorial\b|\boverview of\b|\bintroduction to\b|\bteach me\b|\bwalk me through\b|\bconcept(?:ually)?\b",
    r"\b(?:vs\.?|versus)\b",
]
_DEBUG_PATTERNS = [
    r"\bwhy (?:is|isn'?t|are|aren'?t|does|doesn'?t|do|don'?t|did|didn'?t|won'?t|can'?t)\b",
    r"\bnot working\b|\bisn'?t working\b|\bdoesn'?t work\b|\bbroken\b|\bbug\b|\bcrash(?:es|ed|ing)?\b|\bfails?\b|\bfailing\b|\bfailed\b",
    r"\berrors?\b|\bwarnings?\b|\bfix\b|\bdebug\b|\bdiagnos\w+\b|\binvestigat\w+\b|\btroubleshoot\w*\b|\bwhat'?s wrong\b",
    r"\bslow\b|\blag(?:gy|s)?\b|\bstutter\w*\b|\bhitch\w*\b|\bfps\b|\bframe ?rate\b|\boptimi[sz]\w+\b|\bprofil\w+\b|\bbottleneck\b|\bperformance\b",
]
_CODE_PATTERNS = [
    r"\bc\+\+\b|\bcpp\b|\.cpp\b|\.h\b|\buproperty\b|\bufunction\b|\buclass\b|\bustruct\b|\bheader file\b",
    r"\bpython script\b|\bwrite (?:a |some |the )?(?:script|code|function|class)\b|\blive coding\b|\brecompile\b|\bhot reload\b|\bcompile (?:the )?(?:code|project|module)\b",
]
_BUILD_PATTERNS = [
    r"\b(?:set ?up|build|create|make|implement|prototype|scaffold) (?:\w+ ){0,5}(?:system|pipeline|setup|framework|feature|mechanic|flow|loop|prototype)\b",
    r"\bfrom scratch\b|\bend to end\b|\bcomplete\b|\bfull(?:y)?\b|\bwhole\b|\bstep by step\b",
    r"\band then\b|\bafter that\b|\bfinally\b|\bfirst\b[^.;?!]{0,120}\bthen\b|\bnext\b",
]
_BULK_PATTERNS = [r"\ball (?:the |of the |my |our )?\w+", r"\bevery\b|\beach\b|\bbatch\b|\bbulk\b|\beverything\b|\bacross the (?:project|level|map)\b"]
_DESTRUCTIVE_WORDS = {"delete", "remove", "destroy", "erase", "wipe", "clear", "overwrite", "revert", "reset", "purge"}

_COMPILED = {
    name: [re.compile(pattern) for pattern in patterns]
    for name, patterns in {
        "lookup": _LOOKUP_PATTERNS,
        "conceptual": _CONCEPTUAL_PATTERNS,
        "debug": _DEBUG_PATTERNS,
        "code": _CODE_PATTERNS,
        "build": _BUILD_PATTERNS,
        "bulk": _BULK_PATTERNS,
    }.items()
}

# Default budgets per intent: (candidate tools, token budget). Tokens are counted by the
# router's counter, by default characters / 2.5, so 1,300 tokens is 3,250 characters. The
# budget is for the candidates: the steps a task of the request's shape needs (first and
# closing steps, see the lexicon's operations) come on top of it (see ``pack.build_pack``).
_BUDGETS = {
    "lookup": (4, 1000),
    "inspect": (5, 1100),
    "mutate": (6, 1300),
    "build": (12, 1700),
    "debug": (8, 1800),
    "code": (5, 1200),
    "conceptual": (0, 300),
}


@dataclass
class Entity:
    """Something specific the request names: an asset, a content path, a class or a placed actor.

    A placed actor (kind ``actor``) is found by its outliner label, live (a resolver the
    caller passes) or in the index; ``resolved`` stays empty for it, since that list holds
    asset packages, and ``actor`` holds what is known about it (see ``Router.route``). A
    class named in words ("point light") is a ``class`` entity with ``exact`` False.
    """

    text: str
    kind: str  # "asset" | "path" | "class" | "name" | "actor"
    class_hint: str = ""  # class implied by a naming prefix or by resolution
    resolved: list[str] = field(default_factory=list)  # graph keys (asset packages)
    exact: bool = True  # False when matched loosely from descriptive words
    target: bool = False  # a name being given to something new ("rename X to Y", "called Y"): not a thing to look up
    stale: bool = False  # other assets still reference it, but nothing is saved there any more
    folder: bool = False  # a content path that is no asset but a folder the index lists assets under
    actor: dict[str, Any] | None = None  # a placed actor: label, class, path, components, uses (and where that came from)

    def as_dict(self) -> dict[str, Any]:
        out = {
            "text": self.text, "kind": self.kind, "class": self.class_hint, "resolved": self.resolved,
            "exact": self.exact, "target": self.target, "stale": self.stale, "folder": self.folder,
        }
        if self.actor is not None:
            out["actor"] = dict(self.actor)
        return out


@dataclass
class Decision:
    request: str
    intent: str = "mutate"
    confidence: float = 0.5
    domains: dict[str, float] = field(default_factory=dict)
    verbs: dict[str, float] = field(default_factory=dict)
    verb: str = ""
    entities: list[Entity] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)  # classes of the assets the request asks to make ("a new level sequence")
    access: str = "write"
    complexity: int = 1
    risk: str = "low"
    route: str = ROUTE_PACK
    tier: str = "medium"
    k: int = 6
    token_budget: int = 1000
    unsure: bool = False  # the intent rules were not confident
    grounded: bool = True  # something ties the request to the Unreal editor (an asset, a situation, an Unreal word)
    negated: bool = False  # the request only says what not to do
    non_english: bool = False  # written in another language: the rules are English and do not apply
    operations: list[str] = field(default_factory=list)  # situations with a known first step (lexicon "operations")
    subjects: list[str] = field(default_factory=list)  # what the request acts on: actor, component, level, asset, blueprint, class
    # A question about what uses what: {"relation": "referencers" | "dependencies", "subject":
    # entity text, "subject_paths": [package, ...], "kind": class the answer keeps to or "",
    # "depth": hops (1 direct, more for "through others"), "count": bool, "level": level
    # package or ""}. None for every other request.
    lookup: dict[str, Any] | None = None
    reasons: list[str] = field(default_factory=list)

    @property
    def top_domains(self) -> list[str]:
        return [name for name, _ in sorted(self.domains.items(), key=lambda item: -item[1])]

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "confidence": round(self.confidence, 2),
            "domains": {name: round(score, 2) for name, score in sorted(self.domains.items(), key=lambda item: -item[1])},
            "verb": self.verb,
            "entities": [entity.as_dict() for entity in self.entities],
            "access": self.access,
            "kinds": list(self.kinds),
            "operations": list(self.operations),
            "subjects": list(self.subjects),
            "lookup": dict(self.lookup) if self.lookup is not None else None,
            "grounded": self.grounded,
            "non_english": self.non_english,
            "complexity": self.complexity,
            "risk": self.risk,
            "route": self.route,
            "tier": self.tier,
            "k": self.k,
            "token_budget": self.token_budget,
            "reasons": self.reasons,
        }


MAX_RESOLVER_NAMES = 12  # names one request offers a live resolver
MAX_CLASS_MENTIONS = 4


class DecisionEngine:
    def __init__(self, lexicon: Lexicon | None = None, graph: Graph | None = None) -> None:
        self.lexicon = lexicon if lexicon is not None else Lexicon.load()
        self.graph = graph
        self._has_assets = bool(graph and graph.count("asset"))
        self._families: tuple[frozenset[str], frozenset[str]] | None = None
        self._class_words: dict[str, list[tuple[tuple[str, ...], str]]] | None = None
        self._placed: frozenset[str] | None = None

    def _placed_classes(self) -> frozenset[str]:
        if self._placed is None:
            self._placed = query.placed_asset_classes(self.graph) if self.graph is not None else frozenset()
        return self._placed

    # -- classes -----------------------------------------------------------------------

    def _class_families(self) -> tuple[frozenset[str], frozenset[str]]:
        """``(actor classes, component classes)`` the index knows, by name."""
        if self._families is None:
            if self.graph is None:
                self._families = (frozenset(), frozenset())
            else:
                self._families = (frozenset(query.class_descendants(self.graph, "Actor")), frozenset(query.class_descendants(self.graph, "ActorComponent")))
        return self._families

    def is_blueprint_class(self, class_name: str) -> bool:
        """A Blueprint asset class: derives from Blueprint in the index, or is named like one."""
        if not class_name:
            return False
        if self.graph is not None and query.is_subclass(self.graph, class_name, "Blueprint"):
            return True
        return class_name.endswith("Blueprint")

    def _class_name_table(self) -> dict[str, list[tuple[tuple[str, ...], str]]]:
        """Actor and component classes of two words or more that the index has a script path
        for, keyed by their first word: what a request can name in plain words."""
        if self._class_words is None:
            table: dict[str, list[tuple[tuple[str, ...], str]]] = {}
            if self.graph is not None:
                actors, components = self._class_families()
                for parts, name, _path in query.native_class_names(self.graph):
                    if len(parts) >= 2 and (name in actors or name in components):
                        table.setdefault(parts[0], []).append((parts, name))
            for entries in table.values():
                entries.sort(key=lambda item: -len(item[0]))
            self._class_words = table
        return self._class_words

    def class_mentions(self, request_words: list[str]) -> list[tuple[int, int, str]]:
        """``[(first word, end, class)]`` for actor and component classes a request names in
        words ("point light" for PointLight).

        Every part of the class name must be there, in order. The last part may be written as
        one of the words the vocabulary lists for it ("sphere collision" for SphereComponent),
        and a listed word may be followed by the part itself ("sphere collision component").
        """
        table = self._class_name_table()
        if not table:
            return []
        tokens = [singular(word) for word in request_words]
        found: list[tuple[int, int, str]] = []
        index = 0
        while index < len(tokens) and len(found) < MAX_CLASS_MENTIONS:
            best: tuple[int, str] | None = None
            for parts, name in table.get(tokens[index], ()):
                head = len(parts) - 1
                if tuple(tokens[index:index + head]) != parts[:head]:
                    continue
                at = index + head
                if at >= len(tokens):
                    continue
                last = parts[-1]
                end = 0
                if tokens[at] == last:
                    end = at + 1
                elif tokens[at] in self.lexicon.class_word_options(last):
                    end = at + 2 if at + 1 < len(tokens) and tokens[at + 1] == last else at + 1
                if end and (best is None or end > best[0]):
                    best = (end, name)
            if best is not None:
                found.append((index, best[0], best[1]))
                index = best[0]
            else:
                index += 1
        return found

    # -- placed actors -------------------------------------------------------------------

    def _actor_entity(self, name: str, described: dict[str, Any], source: str) -> Entity:
        actor = {key: described.get(key) for key in ("label", "class", "path", "components", "uses", "level", "others") if described.get(key) is not None}
        actor["source"] = source
        return Entity(name, "actor", str(described.get("class") or ""), [], True, actor=actor)

    def _find_actor(self, name: str, actors: dict[str, dict[str, Any]] | None) -> Entity | None:
        """A placed actor labeled ``name``: live from ``actors`` (a resolver's answers), else
        from the index when it records labels."""
        described = (actors or {}).get(name)
        if isinstance(described, dict) and described.get("path"):
            return self._actor_entity(name, described, "live")
        if self.graph is None:
            return None
        found = query.actors_labeled(self.graph, name)
        if not found:
            return None
        description = query.actor_description(self.graph, found[0])
        if len(found) > 1:
            description["others"] = len(found) - 1
        return self._actor_entity(name, description, "index")

    def resolver_names(self, request: str, decision: "Decision") -> list[str]:
        """Names in a request the index could not resolve, as written, for a live resolver.

        Asset-like names that are no asset, actors only the index knows (live data is
        fresher and names their components), and CamelCase or quoted names that are no
        entity at all. New names ("called KeyLight") are not offered.
        """
        names: list[str] = []
        taken = set()
        for entity in decision.entities:
            taken.add(normalize_name(entity.text))
            if entity.target or entity.stale or entity.folder:
                continue
            if (entity.kind == "asset" and not entity.resolved) or (entity.kind == "actor" and (entity.actor or {}).get("source") != "live"):
                names.append(entity.text)
        extra = [match.group() for match in _CAMEL_RE.finditer(request)]
        extra += [match.group(1).strip() for pattern in _QUOTED_RES for match in pattern.finditer(request)]
        for name in extra:
            key = normalize_name(name)
            if key and key not in taken and len(name) <= MAX_NAME_CHARS and not _is_new_name(request, name):
                taken.add(key)
                names.append(name)
        return names[:MAX_RESOLVER_NAMES]

    # -- entities ----------------------------------------------------------------------

    def _asset_nodes(self, name: str) -> list[Any]:
        if self.graph is None:
            return []
        if name.startswith("/"):
            node = self.graph.node("asset", name.split(".", 1)[0].rstrip("/"))
            return [node] if node else []
        return self.graph.find_by_name("asset", name)

    def _resolve_assets(self, name: str) -> list[str]:
        """Packages of the assets a name or path stands for.

        The target of a stale reference is left out: the index knows the path only because
        other assets still point at it, and nothing is saved there to open or change.
        """
        return [node.key for node in self._asset_nodes(name) if not node.data.get("stale")][:8]

    def _is_stale(self, name: str) -> bool:
        return any(node.data.get("stale") for node in self._asset_nodes(name))

    def _asset_class(self, package: str) -> str:
        node = self.graph.node("asset", package) if self.graph else None
        return str(node.data.get("class") or "") if node else ""

    def _is_folder(self, path: str) -> bool:
        return self.graph is not None and self._has_assets and query.is_folder(self.graph, path)

    def extract_entities(self, request: str, actors: dict[str, dict[str, Any]] | None = None) -> list[Entity]:
        """Names a request uses: assets, paths, classes and placed actors.

        ``actors`` holds a live resolver's answers by name (see ``Router.route``). A name that
        is no asset is looked for among placed actors, live first, then in the index.
        """
        entities: list[Entity] = []
        seen: set[str] = set()

        def add(entity: Entity) -> None:
            key = normalize_name(entity.text)
            if key and key not in seen and len(entities) < MAX_ENTITIES:
                seen.add(key)
                if not entity.resolved and _is_new_name(request, entity.text):
                    if entity.kind == "actor":
                        entity = Entity(entity.text, "name")  # a new label, whatever else has it
                    entity.target = True
                elif not entity.resolved and entity.kind in ("asset", "path"):
                    entity.stale = self._is_stale(entity.text)
                entities.append(entity)

        for match in _PATH_RE.finditer(request):
            path = match.group().rstrip(".,;:!?)")
            if len(path) > MAX_PATH_CHARS:
                continue
            resolved = self._resolve_assets(path)
            leaf = path.rsplit("/", 1)[-1].split(".", 1)[0]
            hint = self._asset_class(resolved[0]) if resolved else (self.lexicon.prefix_class(leaf) or "")
            # A path that is no asset may be a folder of them ("how many textures under /Game/Characters").
            add(Entity(path, "path", hint, resolved, folder=not resolved and self._is_folder(path)))
            seen.add(normalize_name(leaf))

        candidates = [match.group() for match in _NAME_RE.finditer(request)]
        candidates += [match.group(1).strip() for pattern in _QUOTED_RES for match in pattern.finditer(request)]
        # "the level Arena", "blueprint Door": a plain word right after a kind word is a name
        # only if an asset is actually called that.
        candidates += [match.group(1) for match in _KIND_THEN_NAME_RE.finditer(request) if len(match.group(1)) <= MAX_NAME_CHARS and self._resolve_assets(match.group(1))]
        candidates += [
            match.group(1) for pattern in _LEVEL_NAME_RES for match in pattern.finditer(request)
            if len(match.group(1)) <= MAX_NAME_CHARS and any(self._asset_class(package) == "World" for package in self._resolve_assets(match.group(1)))
        ]
        for name in candidates:
            if len(name) > MAX_NAME_CHARS or normalize_name(name) in seen:
                continue
            resolved = self._resolve_assets(name)
            if resolved:
                add(Entity(name, "asset", self._asset_class(resolved[0]), resolved))
                continue
            actor = self._find_actor(name, actors)
            if actor is not None:
                add(actor)  # "SM_Cube7" is no asset, but an actor in a level is labeled so
            elif " " in name:
                continue
            else:
                hint = self.lexicon.prefix_class(name)
                if hint:
                    add(Entity(name, "asset", hint, []))
                elif _ASSET_LIKE_RE.match(name):
                    add(Entity(name, "asset", "", []))  # looks like an asset name; class unknown

        for match in _CAMEL_RE.finditer(request):
            name = match.group()
            if len(name) > MAX_NAME_CHARS or normalize_name(name) in seen:
                continue
            resolved = self._resolve_assets(name)
            if resolved:
                add(Entity(name, "asset", self._asset_class(resolved[0]), resolved))
            elif self.graph is not None and self.graph.find_by_name("class", name):
                add(Entity(name, "class", self.graph.find_by_name("class", name)[0].key, []))
            else:
                actor = self._find_actor(name, actors)
                if actor is not None:
                    add(actor)
        return entities

    def _loose_asset_matches(self, request_words: list[str], taken: set[str]) -> list[Entity]:
        """Assets whose whole name is spelled out in words ("the third person character")."""
        if self.graph is None or not self._has_assets:
            return []
        from .graph.build import SCOPE_ASSET  # local import: build depends on this module's siblings

        content = [stem(word) for word in request_words if word not in STOP_WORDS and len(word) > 2]
        if len(content) < 2:
            return []
        present = set(content)
        found: list[Entity] = []
        for node_id, _score in self.graph.search(SCOPE_ASSET, content, limit=12):
            node = self.graph.node_by_id(node_id)
            if node is None or node.kind != "asset" or normalize_name(node.name) in taken:
                continue
            # "T_GridChecker_A" is spelled "grid checker": drop the naming prefix from the
            # raw name, then split. (Splitting first already drops one-letter parts.)
            bare = node.name[len(self.lexicon.asset_prefix(node.name)):]
            core = [stem(part) for part in split_identifier(bare) if len(part) > 1]
            if len(core) >= 2 and all(term in present for term in core):
                found.append(Entity(node.name, "asset", str(node.data.get("class") or ""), [node.key], exact=False))
                taken.add(normalize_name(node.name))
            if len(found) >= 3:
                break
        return found

    def split_clauses(self, request: str) -> list[str]:
        """The separate things a request asks for, in order.

        "Make a struct with Health, Speed and Damage, create a table from it and add two
        rows" is three requests. A piece with no action word of its own ("Speed",
        "Damage floats") is a list item or a detail and stays with the clause before it.
        """
        clauses: list[str] = []
        for part in _CLAUSE_SPLIT_RE.split(request):
            part = (part or "").strip()
            if not part:
                continue
            # A clause is a request of its own only if it opens with an action word
            # ("create a table from it"). Plain words only: "MoveSpeed" is a name, not "move".
            plain = [token.lower() for token in re.findall(r"[A-Za-z]+", part) if token.islower() or token.istitle()]
            while plain and plain[0] in _CLAUSE_LEADS:
                plain = plain[1:]
            acts = len(plain) >= 2 and bool(self.lexicon.match_verbs(plain[:1]))
            if clauses and not acts:
                clauses[-1] += ", " + part
            else:
                clauses.append(part)
        return clauses

    # -- the decision ------------------------------------------------------------------

    def decide(self, request: str, actors: dict[str, dict[str, Any]] | None = None) -> Decision:
        """The decision for one request. ``actors`` holds what a live resolver said about
        names in it, by name (see ``Router.route``)."""
        if len(request) > MAX_REQUEST_CHARS:
            request = request[:MAX_REQUEST_CHARS]  # the rest is pasted material, not the request
        decision = Decision(request=request)
        text = " ".join(request.lower().replace("\u2019", "'").split())
        request_words = words(request)
        decision.entities = self.extract_entities(request, actors)
        # Words that are part of an exactly named asset are not evidence of anything else:
        # "BP_JumpPad" must not also match the asset NS_JumpPad or the domain "level".
        remainder = request
        for entity in sorted(decision.entities, key=lambda item: -len(item.text)):
            remainder = remainder.replace(entity.text, " ")
        remainder_words = words(remainder)
        decision.domains = self.lexicon.match_domains(remainder_words)
        # "make a new level sequence": the kind of asset right after a create word is the
        # thing to make. A kind mentioned later ("... to the current level") is not.
        create_words = {stem(word) for word in self.lexicon.verbs.get("create", []) if " " not in word}
        create_at = [index for index, word in enumerate(remainder_words) if stem(word) in create_words]
        decision.kinds = []
        for index, class_name in self.lexicon.asset_kind_spans(remainder_words):
            if any(0 < index - position <= 4 for position in create_at) and class_name not in decision.kinds:
                decision.kinds.append(class_name)
        # Action words inside a negated clause ("don't delete ...") are not requests. When
        # nothing else is left, the request only says what not to do: there is no action.
        stripped = strip_negated(remainder)
        positive_words = words(stripped)
        decision.negated = stripped != remainder and not [word for word in positive_words if word not in STOP_WORDS]
        decision.verbs = self.lexicon.match_verbs(positive_words)
        decision.entities += self._loose_asset_matches(remainder_words, {normalize_name(e.text) for e in decision.entities})
        # "a point light", "a sphere collision component": an actor or component class named in
        # words, so a spawn or add-component call can name the class at once.
        named = {normalize_name(entity.text) for entity in decision.entities}
        for start, end, class_name in self.class_mentions(remainder_words):
            phrase = " ".join(remainder_words[start:end])
            if normalize_name(phrase) not in named and len(decision.entities) < MAX_ENTITIES:
                named.add(normalize_name(phrase))
                decision.entities.append(Entity(phrase, "class", class_name, [], exact=False))

        # Entities vote for domains too (MI_Rock is a material question even if nobody says
        # "material"), but more quietly than the words the user actually wrote.
        for entity in decision.entities:
            if entity.class_hint and not entity.target:
                # A name the index knows votes fully; one only guessed from its prefix, half.
                vote = 1.0 if entity.exact and entity.resolved else 0.5
                for domain_id in self.lexicon.domains_for_class(entity.class_hint):
                    decision.domains[domain_id] = decision.domains.get(domain_id, 0.0) + vote

        hits = {name: sum(1 for pattern in patterns if pattern.search(text)) for name, patterns in _COMPILED.items()}
        verbs = decision.verbs
        # "make it bigger", "make SM_Cube7 invisible": "make" with a thing that exists as its
        # object is a change, not a creation ("make a new level" creates).
        if verbs.get("create") and re.search(r"\bmake\b", text) and not re.search(r"\b(?:create|add|new|spawn|build|generate)\b", text):
            if verbs.get("modify") or self._makes_existing(text, decision.entities):
                verbs["modify"] = verbs.get("modify", 0.0) + verbs.pop("create")
        change_verbs = sum(verbs.get(name, 0) for name in ("create", "modify", "delete", "connect", "disconnect"))
        read_verbs = verbs.get("read", 0)
        first = request_words[0] if request_words else ""
        is_question = text.endswith("?") or first in {
            "what", "which", "where", "who", "how", "why", "is", "are", "does", "do", "can", "could", "should", "will", "did", "has", "have",
        }
        imperative = stem(first) in {
            stem(word)
            for group in ("create", "delete", "modify", "connect", "disconnect", "run")
            for word in self.lexicon.verbs.get(group, [])
            if " " not in word
        }
        clause_count = 1 + len(re.findall(r"\band\b|\bthen\b|;|,| with | plus ", text))
        word_count = len(request_words)
        run_verbs = verbs.get("run", 0)

        scores = {intent: 0.0 for intent in INTENTS}
        which_assets = bool(_WHICH_ASSETS_RE.match(text)) and any(entity.resolved for entity in decision.entities)
        # "show me all the level sequences": any kind of asset the lexicon knows, not only
        # the handful spelled out in the patterns above.
        lists_kind = bool(_LIST_ALL_RE.search(text)) and bool(self.lexicon.asset_kinds(remainder_words))
        scores["lookup"] = 2.2 * (max(hits["lookup"], 1 if lists_kind else 0) + (1 if which_assets else 0)) + (0.6 if is_question and read_verbs else 0.0)
        if is_question and (hits["lookup"] or which_assets):
            scores["lookup"] += 1.2  # a recognized lookup question outranks a generic "reads something"
        scores["conceptual"] = 2.4 * hits["conceptual"]
        scores["debug"] = 2.0 * hits["debug"]
        scores["code"] = 2.6 * hits["code"]
        scores["build"] = 1.4 * hits["build"] + (1.2 if verbs.get("create", 0) and clause_count >= 3 else 0.0) + (0.8 if word_count > 28 else 0.0)
        if clause_count >= 3 and change_verbs + run_verbs >= 2:
            scores["build"] += 1.5  # several actions chained together
        # A single imperative is a single change; a chain of them is a build.
        scores["mutate"] = 1.1 * min(change_verbs + 0.5 * run_verbs, 3.0) + (1.2 if imperative and clause_count < 3 else 0.0)
        scores["inspect"] = 0.9 * min(read_verbs, 3.0) + (0.5 if is_question else 0.0)

        # A named project asset turns "what is X" style questions into project questions,
        # and so does pointing at the editor ("this widget", "the level I have open"). A
        # class named in words ("a level instance") is a concept, not a thing in the project.
        situated = self.lexicon.match_operations(text)
        things = [entity for entity in decision.entities if entity.exact or entity.kind != "class"]
        if things or {"open_asset", "selection", "current_level"} & set(situated):
            scores["conceptual"] *= 0.35
            scores["inspect"] += 0.6
        elif hits["conceptual"] and is_question:
            scores["conceptual"] += 1.2  # a recognized how-does-it-work question outranks a generic "reads something"
        if change_verbs and not is_question:
            scores["lookup"] *= 0.5
            scores["inspect"] *= 0.6
        if hits["lookup"] and change_verbs and imperative:
            scores["lookup"] *= 0.4  # "delete all unused textures" is a change, not a question
        if scores["build"] and clause_count < 2 and word_count < 12:
            scores["build"] *= 0.5
        if first in _WH_WORDS:
            # "What sockets are set up on ...?": the action words describe, they do not ask.
            scores["mutate"] *= 0.4
            scores["build"] *= 0.5

        ranked = sorted(scores.items(), key=lambda item: -item[1])
        best, best_score = ranked[0]
        runner_up = ranked[1][1]
        if best_score <= 0.0:
            best, best_score = ("inspect" if is_question else "mutate"), 0.0
            decision.reasons.append("no intent rule matched; defaulted on sentence form")
        decision.intent = best
        margin = (best_score - runner_up) / best_score if best_score > 0 else 0.0
        signal = min(1.0, best_score / 3.0)
        decision.confidence = round(max(0.15, min(0.98, 0.25 + 0.45 * signal + 0.3 * margin)), 2)
        if not decision.domains and not decision.entities and best not in ("conceptual", "code"):
            decision.confidence = round(decision.confidence * 0.7, 2)
            decision.reasons.append("no known domain or entity in the request")

        verb_order = sorted(verbs.items(), key=lambda item: -item[1])
        decision.verb = verb_order[0][0] if verb_order else ("read" if is_question else "")
        if first in _WH_WORDS and best in ("lookup", "inspect"):
            decision.verb = "read"  # "what sockets are set up ...": a question, whatever verbs it contains
        decision.access = "read" if best in ("lookup", "inspect", "conceptual") or (best == "debug" and not change_verbs) else "write"
        if decision.access == "read" and not is_question and not read_verbs:
            # "Tint MI_Rock red": an instruction whose verb the vocabulary does not know.
            # Nothing in it says it only reads, so write tools are not held back.
            decision.access = "any"
            decision.reasons.append("an instruction with no reading word: no preference for read tools")
        if first in _VIEW_VERBS and not hits["lookup"] and not text.endswith("?"):
            # "show the navmesh" may mean "tell me about it" or "turn its display on".
            decision.access = "any"
            if decision.verb == "read":
                decision.verb = ""
            decision.reasons.append("'show' can mean read or make visible: no preference for read tools")

        operations = list(situated)
        if "current_level" in operations and "open_asset" in operations:
            operations.remove("open_asset")  # "the level I have open": a level, not an asset editor
        if "depends_on" in operations:
            # "what does X use" asks for X's dependencies. "Where does the game use X" and
            # "does anything use X" ask who uses X: there X is the object of "does", not its subject.
            match = _DOES_USE_RE.search(text)
            names = [entity.text.lower() for entity in decision.entities if not entity.target]
            object_only = bool(match) and any(name in match.group("object") for name in names) and not any(name in match.group("subject") for name in names)
            if object_only or _ANYTHING_USES_RE.search(text):
                operations = [name for name in operations if name != "depends_on"]
                if "where_used" not in operations:
                    operations.append("where_used")
            elif "where_used" in operations:
                operations.remove("where_used")
        if which_assets and "where_used" not in operations and "depends_on" not in operations:
            operations.append("where_used")
        decision.subjects = self._subjects(decision, remainder_words)
        if not decision.negated and (best in ("lookup", "inspect") or (decision.access != "write" and _QUESTION_LEAD_RE.match(text))):
            decision.lookup = self._relation_question(text, decision)
        if decision.lookup is not None:
            # The relation the question asks about settles which live tool checks it.
            wanted, other = ("where_used", "depends_on") if decision.lookup["relation"] == "referencers" else ("depends_on", "where_used")
            operations = [name for name in operations if name != other]
            if wanted not in operations:
                operations.append(wanted)
            if decision.lookup["kind"] == "Actor" and decision.lookup["level"] and "level_contents" not in operations:
                operations.append("level_contents")
        creating = decision.verb == "create" and best in ("mutate", "build")
        unknown = [entity for entity in decision.entities if entity.kind == "asset" and not entity.resolved and not entity.target]
        if (unknown and not creating) or (best == "lookup" and not {"where_used", "depends_on"} & set(operations)):
            if "find_assets" not in operations:
                operations.append("find_assets")  # a name the index does not know, or a question about what exists
        # Steps that a request of this shape needs whatever its topic (lexicon operations with
        # conditions): what the request acts on, how it acts, and whether it only reads.
        names: set[str] = set()
        if unknown and not creating:
            names.add("unknown")
            if any(entity.class_hint in self._placed_classes() for entity in unknown):
                names.add("placeable")  # "SM_Cube7": no such mesh, but an actor placed from SM_Cube may be labeled so
        facts = {"intent": best, "access": decision.access, "verbs": set(verbs), "subjects": set(decision.subjects), "names": names}
        decision.operations = [
            name for name in operations
            if name in self.lexicon.operations and self.lexicon.conditions_hold(self.lexicon.operations[name].when, facts)
        ]
        if not decision.negated:
            for name, operation in self.lexicon.operations.items():
                if operation.when and not operation.patterns and name not in decision.operations and self.lexicon.conditions_hold(operation.when, facts):
                    decision.operations.append(name)
        # Is this about the Unreal editor at all? A named asset or content path, a situation
        # in the editor, or an Unreal word says so. "run the tests" and "git commit" do not.
        decision.grounded = bool(
            [entity for entity in decision.entities if not entity.target]
            or {"open_asset", "selection", "current_level", "level_contents", "add_component"} & set(decision.operations)
            or self.lexicon.strong_domains(remainder_words)
        )
        if not decision.grounded:
            decision.reasons.append("nothing ties the request to the Unreal editor: only ordinary developer words")
        if decision.negated:
            decision.verb = ""
            decision.reasons.append("the request only says what not to do: nothing to act on")
        decision.complexity = 1 + (1 if clause_count >= 3 or word_count > 22 else 0) + (1 if best == "build" and (clause_count >= 4 or word_count > 40) else 0)
        destructive = bool(_DESTRUCTIVE_WORDS & set(positive_words)) and not decision.negated
        bulk = any(pattern.search(text) for pattern in _COMPILED["bulk"])
        # The vocabulary and the rules are English. Say so instead of guessing: another script
        # shows in the letters, a Latin-script language in its function words.
        language = "" if non_ascii_share(request) > 0.3 else _latin_language(remainder)
        if language or non_ascii_share(request) > 0.3:
            decision.non_english = True
            decision.unsure = True
            decision.confidence = min(decision.confidence, 0.2)
            decision.reasons.append(f"request reads as {language}: the rules are English and do not apply" if language else "request is mostly non-English text: the rules do not apply")
        decision.risk = "high" if destructive and (bulk or best == "build") else ("medium" if destructive or (bulk and decision.access == "write") else "low")

        self._choose_route(decision, hits)
        decision.reasons.insert(0, f"intent={best} (score {best_score:.1f}, next {runner_up:.1f})")
        if decision.domains:
            decision.reasons.append("domains: " + ", ".join(f"{name}={score:.1f}" for name, score in sorted(decision.domains.items(), key=lambda item: -item[1])[:4]))
        if decision.operations:
            decision.reasons.append("operations: " + ", ".join(decision.operations))
        if decision.entities:
            decision.reasons.append(
                "entities: "
                + ", ".join(f"{e.text}->{e.class_hint or '?'}{'' if e.resolved else (' (stale: nothing saved there)' if e.stale else ' (not in index)')}" for e in decision.entities[:5])
            )
        return decision

    # -- what a request acts on, and what it asks ------------------------------------------

    @staticmethod
    def _makes_existing(text: str, entities: list[Entity]) -> bool:
        """"make it red", "make SM_Cube7 invisible", "make sure ...": "make" with a thing that
        already exists as its object. "make a ...", "make me a ..." create."""
        names = "|".join(re.escape(entity.text.lower()) for entity in entities if not entity.target and entity.text)
        objects = r"it|them|this|that|these|those|the|its|their|my|our|sure|every|all|each" + (f"|{names}" if names else "")
        return bool(re.search(rf"\bmake (?:{objects})(?![a-z0-9_])", text))

    def _subjects(self, decision: Decision, remainder_words: list[str]) -> list[str]:
        """What a request acts on: ``actor``, ``component``, ``level``, ``asset``, ``blueprint``
        or ``class``, from the names it uses, the kinds of asset it makes and its own words."""
        actors, components = self._class_families()
        found: list[str] = []

        def put(name: str) -> None:
            if name not in found:
                found.append(name)

        def asset_class(class_name: str) -> None:
            if class_name == "World":
                put("level")
                return
            put("asset")
            if self.is_blueprint_class(class_name):
                put("blueprint")

        for entity in decision.entities:
            if entity.folder or entity.stale:
                continue
            if entity.kind == "actor":
                put("actor")
            elif entity.kind == "class":
                put("class")
                if entity.class_hint in actors:
                    put("actor")
                elif entity.class_hint in components:
                    put("component")
            elif entity.kind == "asset" or (entity.kind == "path" and (entity.resolved or entity.class_hint)):
                asset_class(entity.class_hint)  # a path with no asset or class behind it is a folder
        for class_name in decision.kinds:
            asset_class(class_name)
        tokens = {singular(word) for word in remainder_words}
        if tokens & LEVEL_WORDS:
            put("level")
        for word, subject in (("actor", "actor"), ("component", "component"), ("blueprint", "blueprint")):
            if word in tokens:
                put(subject)
        return found

    def _relation_question(self, text: str, decision: Decision) -> dict[str, Any] | None:
        """``Decision.lookup`` for a question about what uses what, or None."""
        mentions = _mentions(text, decision.entities)
        if not mentions:
            return None
        levels: set[int] = set()
        for item in mentions:
            if item.entity.class_hint == "World" and (_SCOPE_LEAD_RE.search(text[:item.start]) or re.match(r"\s+(?:level|map)\b", text[item.end:])):
                levels.add(id(item.entity))  # "in Lvl_Arena", "the Lvl_Arena level": where to look, not what is used
        found = _relation_of(text, mentions, levels)
        if found is None:
            return None
        relation, subject, _parent = found
        level = next((item.entity for item in mentions if id(item.entity) in levels and item.entity is not subject.entity), None)
        kind = self._lookup_kind(text, mentions, subject)
        if not kind and level is not None and relation == "referencers":
            kind = "Actor"  # what uses X in a level are the actors placed there
        deep = bool(_DEEP_RE.search(text) or _BREAK_RE.search(text))
        return {
            "relation": relation,
            "subject": subject.entity.text,
            "subject_paths": list(subject.entity.resolved),
            "kind": kind,
            "depth": LOOKUP_DEEP_HOPS if deep else 1,
            "count": bool(_COUNT_RE.search(text)),
            "level": level.resolved[0] if level is not None and level.resolved else "",
        }

    def _lookup_kind(self, text: str, mentions: list[_Mention], subject: _Mention) -> str:
        """The class a relationship question limits its answer to, from the words before the
        thing asked about: "how many material instances ... have X as their base" asks for
        material instances, "how many actors in L use X" for placed actors. A kind written
        next to a name describes that name ("the Lvl_Arena level"), and a kind followed by
        "actor" describes actors. "" when the question names no kind, or several."""
        marker = "qqnameqq"
        pieces: list[str] = []
        position = 0
        for item in mentions:
            if item.start >= subject.start:
                break
            pieces += [text[position:item.start], f" {marker} "]
            position = item.end
        pieces += [text[position:subject.start], f" {marker} "]
        tokens = words("".join(pieces))
        stems = [stem(token) for token in tokens]
        kinds: list[str] = []
        actors = False
        for start, class_name in self.lexicon.asset_kind_spans(tokens):
            length = next((len(key) for key, name in self.lexicon.asset_nouns if name == class_name and tuple(stems[start:start + len(key)]) == key), 1)
            before = tokens[start - 1] if start > 0 else ""
            after = tokens[start + length] if start + length < len(tokens) else ""
            if marker in (before, after):
                continue
            if singular(after) == "actor":
                actors = True
                continue
            if class_name not in kinds:
                kinds.append(class_name)
        if len(kinds) == 1:
            return kinds[0]
        said = {singular(token) for token in tokens}
        placed = bool(said & _PLACED_WORDS) and bool({singular(word) for word in words(text)} & LEVEL_WORDS)
        if not kinds and (actors or "actor" in said or placed):
            return "Actor"  # "how many actors", "how many copies of X are placed in the level"
        return ""

    def _choose_route(self, decision: Decision, hits: dict[str, int]) -> None:
        intent = decision.intent
        k, budget = _BUDGETS[intent]
        # What the graph can speak about: an asset it holds, a stale name (who still
        # references it) and a folder it lists assets under.
        known = [entity for entity in decision.entities if (entity.resolved or entity.stale or entity.folder) and not entity.target]

        if intent == "conceptual":
            decision.route, decision.tier = ROUTE_DIRECT, "medium"
        elif intent == "lookup":
            if self._has_assets and (known or not decision.entities):
                decision.route, decision.tier = ROUTE_GRAPH, "small"
                decision.reasons.append("lookup over indexed project data: answered from the graph")
            else:
                decision.route, decision.tier = ROUTE_PACK, "small"
                decision.reasons.append("lookup, but the graph cannot answer it (no asset index or unknown asset)")
        elif intent == "inspect":
            decision.route, decision.tier = ROUTE_PACK, "small"
        elif intent == "mutate":
            decision.route = ROUTE_PACK
            decision.tier = "small" if decision.complexity == 1 and decision.confidence >= 0.6 else "medium"
        elif intent == "build":
            decision.route = ROUTE_PACK
            decision.tier = "large" if decision.complexity >= 3 else "medium"
        elif intent == "debug":
            decision.route, decision.tier = ROUTE_DISCOVER, "large"
        else:  # code
            decision.route, decision.tier = ROUTE_PACK, "large"

        if decision.risk == "high" and decision.tier == "small":
            decision.tier = "medium"
            decision.reasons.append("destructive or bulk change: not sent to the smallest tier")
        if (decision.confidence < 0.45 or decision.unsure) and decision.route == ROUTE_PACK:
            # The router widens the pack only if retrieval turns out to be unsure as well.
            decision.unsure = True
            if decision.tier == "small":
                decision.tier = "medium"
            decision.reasons.append("low intent confidence: not sent to the smallest tier")
        if decision.complexity >= 2 and intent in ("mutate", "inspect"):
            k, budget = k + 2, int(budget * 1.25)
        decision.k, decision.token_budget = k, budget
