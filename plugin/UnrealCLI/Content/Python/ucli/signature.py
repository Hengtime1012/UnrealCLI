"""Compact tool signatures: the same information as a JSON Schema in a fraction of the text.

A tool descriptor from Unreal's MCP server is a JSON Schema. It is verbose by design: an
asset reference alone is::

    {"type":"object","title":"/Script/Engine.Texture","required":["refPath"],
     "properties":{"refPath":{"type":"string","description":"The reference stored as a soft path string."}}}

A model does not need that shape repeated for every parameter of every tool. This module
parses a schema into a small typed tree (``TypeNode``) and prints it as a signature::

    SetTextureParameter(instance: ref<MaterialInstanceConstant>, name: string, value: ref<Texture>)

The tree is what makes the compaction safe: ``TypeNode.to_schema()`` rebuilds a JSON
Schema from it, and the tests check that it equals the original after a documented
normalization (descriptions, trivial defaults and ``additionalProperties: false`` are
dropped; everything that affects how a call is written is kept). A schema fragment the
tree cannot rebuild exactly (a keyword it does not model, such as ``const`` or
``format``, or a malformed part) is kept verbatim and printed as exact JSON, so nothing
is ever dropped from a signature.

Notation (printed once per pack as a legend):

=================  ======================================================================
``ref<T>``         an object reference: pass ``{"refPath": "/Game/Path/Asset.Asset"}``
``class<T>``       a class reference: pass ``{"refPath": "/Script/Module.Class"}``
``name?: T``       optional parameter (top level); struct fields are optional unless ``!``
``T[]``            array of T
``"a"|"b"``        enumeration of string values
``{[key]: T}``     map with string keys
``= value``        default value, shown only when it is not empty/zero/false
``json{...}``      a schema fragment the notation does not cover, as exact JSON
=================  ======================================================================
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from .text import short_class_name, terms

GUID_PATTERN = "^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
REF_DESCRIPTION = "The reference stored as a soft path string."
CLASS_MARKER = "Class@"

LEGEND = (
    'Notation: ref<T> = {"refPath": "<object path of a T>"}; class<T> = {"refPath": "<class path>"}; '
    "name? = optional; struct fields are optional unless marked !; T[] = array."
)

_TRIVIAL_DEFAULTS: tuple[Any, ...] = (None, "", 0, 0.0, False, [], {})
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PRIMITIVES = frozenset({"string", "number", "integer", "boolean", "null", "any", "object", "guid", "json"})
_SCALARS = ("string", "number", "integer", "boolean", "null")
# Rare constraints with no dedicated notation are printed after the type as @{...}.
_EXTRA_CONSTRAINTS = frozenset({"minItems", "maxItems", "minLength", "maxLength"})
_CONSTRAINTS = ("minimum", "maximum", "pattern", "uniqueItems", "minItems", "maxItems", "minLength", "maxLength")

# The keywords each kind of node models, which are also the ones its notation prints.
# A schema with any other keyword (const, format, multipleOf, patternProperties, $defs,
# exclusiveMinimum, ...) is kept raw and printed as exact JSON instead of losing it.
_ANNOTATIONS = frozenset({"title", "description", "default"})
_KEYWORDS = {
    "scalar": _ANNOTATIONS | {"type", "minimum", "maximum", "pattern"} | _EXTRA_CONSTRAINTS,
    "enum": _ANNOTATIONS | {"type", "enum"} | _EXTRA_CONSTRAINTS,
    "array": _ANNOTATIONS | {"type", "items", "uniqueItems"} | _EXTRA_CONSTRAINTS,
    "object": _ANNOTATIONS | {"type", "properties", "required", "additionalProperties"},
    # Keywords next to oneOf apply to every option; the notation cannot say that.
    "union": _ANNOTATIONS | {"oneOf"},
}


def _is_type_name(name: str) -> bool:
    """Whether a struct or enum title can be printed as a bare name and read back.

    Names starting with "json" are printed inline instead, so that ``json`` followed by a
    JSON value always means a raw schema.
    """
    return bool(name) and bool(_IDENT_RE.match(name)) and name not in _PRIMITIVES and not name.startswith("json")


def _is_number(value: Any) -> bool:
    """A finite JSON number; ``True`` is an int in Python but not a number in a schema."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_name_list(value: Any) -> bool:
    """``required`` as JSON Schema means it: a list of distinct property names."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value) and len(set(value)) == len(value)


def _valid_constraints(schema: dict[str, Any]) -> bool:
    """Whether every constraint has a value the notation prints and reads back unchanged."""
    if any(key in schema and not _is_number(schema[key]) for key in ("minimum", "maximum")):
        return False
    if "pattern" in schema and not isinstance(schema["pattern"], str):
        return False
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        return False
    return all(_is_count(schema[key]) for key in _EXTRA_CONSTRAINTS if key in schema)


def _printable_enum(values: Any, declared: Any, nullable: bool) -> bool:
    """An enum the notation can print: string values, and null only where null is allowed.

    Numbers, booleans and objects have no enum notation; such an enum stays raw.
    """
    if not isinstance(values, list):
        return False
    strings = [value for value in values if value is not None]
    if not strings or not all(isinstance(value, str) for value in strings):
        return False
    # A plain "string" type rejects null even when the enum lists it: say that exactly.
    return len(strings) == len(values) or declared is None or nullable


@dataclass
class Field:
    name: str
    type: "TypeNode"
    required: bool = False


@dataclass
class TypeNode:
    """A parsed schema fragment.

    ``kind`` is one of: string, number, integer, boolean, null, any, object, struct, ref,
    class, array, enum, union, map, raw.
    """

    kind: str
    title: str = ""  # struct/enum name, or the referenced class path for ref/class
    fields: list[Field] = field(default_factory=list)  # object / struct
    items: "TypeNode | None" = None  # array element, map value
    values: list[Any] = field(default_factory=list)  # enum values
    options: list["TypeNode"] = field(default_factory=list)  # union members
    description: str = ""
    default: Any = None
    has_default: bool = False
    constraints: dict[str, Any] = field(default_factory=dict)  # minimum, maximum, pattern, ...
    nullable: bool = False
    raw: Any = None  # verbatim schema for constructs this module does not model
    closed: bool = False  # additionalProperties: false
    # Whether the source spelled these keys out; only needed to rebuild the schema exactly.
    typed: bool = True
    has_properties: bool = False
    has_items: bool = False

    # -- schema -> tree ----------------------------------------------------------------

    @classmethod
    def parse(cls, schema: Any) -> "TypeNode":
        if not isinstance(schema, dict):
            # A boolean schema (false accepts nothing) or something that is not a schema
            # at all: printed exactly as given, never read as "any".
            return cls(kind="raw", raw=schema)
        if not schema:
            return cls(kind="any")
        description = str(schema.get("description") or "")
        if "$ref" in schema or "definitions" in schema or "allOf" in schema or "anyOf" in schema or "not" in schema:
            return cls(kind="raw", raw=schema, description=description)
        node = cls._parse_core(schema)
        node.description = description
        if "default" in schema:
            node.default = schema["default"]
            node.has_default = True
        if node.kind != "raw" and node.to_schema() != normalize_schema(schema):
            # A combination the tree does not rebuild exactly: keep the schema whole
            # rather than print a signature that says less than it does.
            return cls(kind="raw", raw=schema, description=description, default=node.default, has_default=node.has_default)
        return node

    @classmethod
    def _parse_member(cls, schema: Any) -> "TypeNode":
        """An array item, map value or union option: places where no default is printed."""
        node = cls.parse(schema)
        if node.kind != "raw" and _shows_default(node):
            return cls(kind="raw", raw=schema, description=node.description, default=node.default, has_default=True)
        return node

    @classmethod
    def _parse_core(cls, schema: dict[str, Any]) -> "TypeNode":
        raw = cls(kind="raw", raw=schema)
        title = schema.get("title", "")
        if not isinstance(title, str) or not _valid_constraints(schema):
            return raw
        keys = set(schema)
        if "oneOf" in schema:
            options = schema["oneOf"]
            if keys - _KEYWORDS["union"] or not isinstance(options, list) or not options:
                return raw
            return cls(kind="union", title=title, options=[cls._parse_member(option) for option in options])
        declared = schema.get("type")
        nullable = False
        if isinstance(declared, list):
            nullable = "null" in declared
            remaining = [item for item in declared if item != "null"]
            if len(remaining) != 1:
                return raw
            declared = remaining[0]
        if declared is not None and not isinstance(declared, str):
            return raw
        constraints = {key: schema[key] for key in _CONSTRAINTS if key in schema}

        if "enum" in schema:
            if keys - _KEYWORDS["enum"] or declared not in (None, "string") or not _printable_enum(schema["enum"], declared, nullable):
                return raw
            return cls(kind="enum", title=title, values=list(schema["enum"]), nullable=nullable, constraints=constraints, typed=declared is not None)
        if declared == "object" or (declared is None and "properties" in schema):
            return cls._parse_object(schema, title, nullable, typed=declared is not None)
        if declared == "array":
            # Tuple-form items (one schema per position) have no notation.
            if keys - _KEYWORDS["array"] or isinstance(schema.get("items"), list):
                return raw
            has_items = "items" in schema
            items = cls._parse_member(schema["items"]) if has_items else None
            return cls(kind="array", title=title, items=items, nullable=nullable, constraints=constraints, has_items=has_items)
        if declared in _SCALARS:
            if keys - _KEYWORDS["scalar"]:
                return raw
            return cls(kind=declared, title=title, nullable=nullable, constraints=constraints)
        if declared is None and keys <= _ANNOTATIONS:
            return cls(kind="any", title=title)
        return raw

    @classmethod
    def _parse_object(cls, schema: dict[str, Any], title: str, nullable: bool, typed: bool) -> "TypeNode":
        raw = cls(kind="raw", raw=schema)
        properties = schema.get("properties")
        # Draft-3 schemas say "required": true on a property; anything but a list of
        # names cannot be printed as ! and ? markers, so it is kept as written.
        required = schema.get("required") or []
        additional = schema.get("additionalProperties")
        if set(schema) - _KEYWORDS["object"] or not _is_name_list(required):
            return raw
        if "properties" in schema and not (isinstance(properties, dict) and all(isinstance(name, str) for name in properties)):
            return raw
        if set(required) - set(properties or {}):
            return raw  # a required name with no schema of its own
        if "additionalProperties" in schema and additional is not False and not isinstance(additional, dict):
            return raw
        closed = additional is False
        if properties is not None and set(properties) == {"refPath"} and title and typed and not isinstance(additional, dict):
            # An asset/object reference. Nested ones often omit "required"; the call
            # shape is the same, so both print as ref<T> and the flag is only kept to
            # rebuild the schema exactly.
            if normalize_schema(properties["refPath"]) == {"type": "string"} and _IDENT_RE.match(short_class_name(title)):
                kind = "class" if title.startswith(CLASS_MARKER) else "ref"
                return cls(kind=kind, title=title, nullable=nullable, closed=closed, has_properties="refPath" in required)
        if isinstance(additional, dict):
            if properties:
                return raw
            return cls(kind="map", title=title, items=cls._parse_member(additional), nullable=nullable, typed=typed, has_properties=properties is not None)
        if properties is not None:
            fields = [Field(name, cls.parse(sub), name in required) for name, sub in properties.items()]
            return cls(kind="struct" if title else "object", title=title, fields=fields, nullable=nullable, closed=closed, typed=typed, has_properties=True)
        return cls(kind="object", title=title, nullable=nullable, closed=closed, typed=typed)

    @property
    def accepts_null(self) -> bool:
        """Nullable by its type, or an enum that lists null among its values."""
        return self.nullable or (self.kind == "enum" and None in self.values)

    # -- tree -> schema (for verifying the compaction keeps the structure) --------------

    def to_schema(self) -> Any:
        if self.kind == "raw":
            return normalize_schema(self.raw)
        out: dict[str, Any] = {}
        if self.kind == "any":
            pass
        elif self.kind == "union":
            out["oneOf"] = [option.to_schema() for option in self.options]
        elif self.kind in ("ref", "class"):
            out.update(type="object", properties={"refPath": {"type": "string"}})
            if self.has_properties:  # for references this flag records `required: ["refPath"]`
                out["required"] = ["refPath"]
        elif self.kind in ("object", "struct"):
            if self.typed:
                out["type"] = "object"
            if self.has_properties:
                out["properties"] = {item.name: item.type.to_schema() for item in self.fields}
            required = sorted(item.name for item in self.fields if item.required)
            if required:
                out["required"] = required
        elif self.kind == "map":
            if self.typed:
                out["type"] = "object"
            if self.has_properties:
                out["properties"] = {}
            out["additionalProperties"] = self.items.to_schema() if self.items else {}
        elif self.kind == "array":
            out["type"] = "array"
            if self.has_items:
                out["items"] = self.items.to_schema() if self.items else {}
        elif self.kind == "enum":
            if self.typed:
                out["type"] = "string"
            out["enum"] = list(self.values)
        else:
            out["type"] = self.kind
        if self.title:
            out["title"] = self.title
        if self.nullable:
            out["type"] = sorted([str(out.get("type")), "null"])
        out.update(self.constraints)
        if self.has_default and not is_trivial_default(self.default):
            out["default"] = self.default
        return out

    # -- tree -> text ------------------------------------------------------------------

    def render(self, types: "TypeTable | None" = None, inline_depth: int = 0) -> str:
        """The type expression. Named structs and enums are registered in ``types``."""
        text = self._render_core(types, inline_depth)
        if self.kind == "raw":
            return text  # the JSON already says everything, null and constraints included
        if self._extras():
            text += "@" + json.dumps(self._extras(), separators=(",", ":"), sort_keys=True)
        if self.accepts_null:
            text = (f"({text})" if self.kind == "union" else text) + "|null"
        return text

    def _extras(self) -> dict[str, Any]:
        return {key: value for key, value in self.constraints.items() if key in _EXTRA_CONSTRAINTS}

    def _bracketed_in_array(self) -> bool:
        """Whether this type needs parentheses as an array item.

        A union or enum would read as several items, and a trailing ``@{...}`` or
        ``|null`` would read as the array's own.
        """
        return self.kind != "raw" and (self.kind in ("union", "enum") or self.accepts_null or bool(self._extras()))

    def shape(self) -> dict[str, Any]:
        """Everything about this type that affects how a call is written.

        This is the yardstick for the compact notation: ``parse_signature`` rebuilds a
        shape from the printed text alone, and the tests require it to equal this one.
        Struct and enum names are not part of the shape (their bodies are); the class a
        reference points to is.
        """
        kind = self.kind
        out: dict[str, Any]
        if kind == "raw":
            return {"raw": normalize_schema(self.raw)}
        if kind == "any":
            out = {}
        elif kind == "ref":
            out = {"ref": short_class_name(self.title)}
        elif kind == "class":
            out = {"class": short_class_name(self.title)}
        elif kind == "array":
            out = {"type": "array", "items": self.items.shape() if self.items is not None else {}}
            if self.constraints.get("uniqueItems"):
                out["uniqueItems"] = True
        elif kind == "map":
            out = {"type": "object", "additionalProperties": self.items.shape() if self.items is not None else {}}
        elif kind == "union":
            out = {"oneOf": [option.shape() for option in self.options]}
        elif kind == "enum":
            out = {"enum": [value for value in self.values if value is not None]}  # a listed null prints as |null
        elif kind in ("object", "struct"):
            out = {"type": "object"}
            if self.fields:
                out["properties"] = {item.name: item.type.shape() for item in self.fields}
            required = sorted(item.name for item in self.fields if item.required)
            if required:
                out["required"] = required
        else:
            out = {"type": kind}
            for key in ("minimum", "maximum", "pattern"):
                if key in self.constraints:
                    out[key] = self.constraints[key]
        if self._extras():
            out["extra"] = self._extras()
        if self.accepts_null:
            out["nullable"] = True
        if _shows_default(self):
            out["default"] = self.default
        return out

    def _render_core(self, types: "TypeTable | None", inline_depth: int) -> str:
        kind = self.kind
        if kind == "raw":
            return "json" + json.dumps(self.raw, separators=(",", ":"))
        if kind == "any":
            return "any"
        if kind == "ref":
            return f"ref<{short_class_name(self.title)}>"
        if kind == "class":
            return f"class<{short_class_name(self.title)}>"
        if kind == "array":
            inner = self.items.render(types, inline_depth) if self.items else "any"
            if self.items is not None and self.items._bracketed_in_array():
                inner = f"({inner})"
            suffix = "[]"
            if self.constraints.get("uniqueItems"):
                suffix = "[] unique"
            return inner + suffix
        if kind == "map":
            return "{[key]: " + (self.items.render(types, inline_depth) if self.items else "any") + "}"
        if kind == "union":
            # A union inside a union keeps its parentheses, or it would read as one flat list.
            return " | ".join(f"({option.render(types, inline_depth)})" if option.kind == "union" else option.render(types, inline_depth) for option in self.options)
        if kind == "enum":
            body = "|".join(json.dumps(value) for value in self.values if value is not None)
            name = short_type_name(self.title)
            if types is not None and _is_type_name(name):
                return types.register(name, body)
            return body
        if kind in ("object", "struct"):
            name = short_type_name(self.title)
            if not self.fields:
                return name if _is_type_name(name) else "object"
            body = "{" + ", ".join(_render_field(item, types, inline_depth + 1, struct=True) for item in self.fields) + "}"
            if types is not None and _is_type_name(name):
                return types.register(name, body)
            return body
        text = kind
        pattern = self.constraints.get("pattern")
        if pattern == GUID_PATTERN and kind == "string":
            text = "guid"
        elif pattern is not None:
            text += f"(pattern={json.dumps(pattern)})"
        low, high = self.constraints.get("minimum"), self.constraints.get("maximum")
        if low is not None and high is not None:
            text += f"({_number(low)}..{_number(high)})"
        elif low is not None:
            text += f"(>={_number(low)})"
        elif high is not None:
            text += f"(<={_number(high)})"
        return text


class TypeTable:
    """Named structs and enums used by a set of signatures, each defined once."""

    def __init__(self) -> None:
        self.definitions: dict[str, str] = {}

    def register(self, name: str, body: str) -> str:
        existing = self.definitions.get(name)
        if existing is None:
            self.definitions[name] = body
            return name
        if existing == body:
            return name
        # Two different shapes share a title: keep the second one inline rather than lie.
        return body

    def render(self) -> list[str]:
        return [f"{name} = {body}" for name, body in self.definitions.items()]


def short_type_name(title: str) -> str:
    return short_class_name(title) if "/" in title or "." in title else title


def is_trivial_default(value: Any) -> bool:
    return any(value == trivial and type(value) is type(trivial) for trivial in _TRIVIAL_DEFAULTS) or value is None


def _shows_default(node: TypeNode) -> bool:
    """Whether a field of this type prints ``= value``.

    Scalar defaults tell the model what happens when it omits the value. Struct and array
    defaults only repeat the shape, so they are left out of the printed form.
    """
    return node.has_default and not is_trivial_default(node.default) and isinstance(node.default, (str, int, float, bool))


def _number(value: Any) -> str:
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _render_field(item: Field, types: TypeTable | None, inline_depth: int, struct: bool) -> str:
    name = item.name if _IDENT_RE.match(item.name) else json.dumps(item.name)
    if struct:
        marker = "!" if item.required else ""
    else:
        marker = "" if item.required else "?"
    text = f"{name}{marker}: {item.type.render(types, inline_depth)}"
    if item.type.kind != "raw" and _shows_default(item.type):  # raw JSON carries its own default
        text += f" = {json.dumps(item.type.default)}"
    return text


def normalize_schema(schema: Any) -> Any:
    """The parts of a JSON Schema that decide how a call is written.

    Dropped: ``description``, trivial ``default`` values (empty, zero, false, null) and
    ``additionalProperties: false``. Kept: types, titles, property names and order,
    ``required``, enum values, numeric and pattern constraints, non-trivial defaults.
    """
    if isinstance(schema, list):
        return [normalize_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "description":
            continue
        if key == "default" and is_trivial_default(value):
            continue
        if key == "additionalProperties" and value is False:
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {name: normalize_schema(sub) for name, sub in value.items()}
        elif key == "type" and isinstance(value, list):
            out[key] = sorted(str(item) for item in value)
        elif key == "required":
            if value:  # sorted when it is a list of names; a malformed value is kept as written
                out[key] = sorted(value) if isinstance(value, list) and all(isinstance(item, str) for item in value) else value
        elif key in ("items", "additionalProperties", "oneOf", "anyOf", "allOf", "not", "definitions", "propertyNames"):
            out[key] = normalize_schema(value)
        else:
            out[key] = value
    return out


def _first_paragraph(text: str, limit: int) -> str:
    text = " ".join(text.strip().split("\n\n", 1)[0].split())
    if limit and len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:")
        return cut + "…"
    return text


def render_signature(
    name: str,
    input_schema: dict[str, Any] | None,
    output_schema: dict[str, Any] | None = None,
    types: TypeTable | None = None,
    define_return_types: bool = False,
) -> str:
    """``Name(param: T, other?: U) -> R`` for a tool."""
    params = TypeNode.parse(input_schema or {"type": "object", "properties": {}})
    if params.kind in ("object", "struct"):
        rendered = [_render_field(item, types, 0, struct=False) for item in params.fields]
        if rendered and rendered[0].startswith("args: "):
            # "args: T" is how parameters that are not an object print; a first
            # parameter really named args is quoted so the two cannot be confused.
            rendered[0] = json.dumps("args") + rendered[0][len("args"):]
        arguments = ", ".join(rendered)
    else:
        arguments = "args: " + params.render(types)
    text = f"{name}({arguments})"
    returns = render_return(output_schema, types, define_return_types)
    if returns:
        text += f" -> {returns}"
    return text


def render_return(output_schema: dict[str, Any] | None, types: TypeTable | None = None, define: bool = False) -> str:
    """The return type. Unless ``define`` is set, named result structs are only named.

    The model needs input shapes to write a call; it sees the result itself when the call
    returns, so spelling out result structs is optional detail.
    """
    if not output_schema:
        return ""
    node = TypeNode.parse(output_schema)
    if node.kind in ("object", "struct") and not node.fields:
        return ""
    if node.kind in ("object", "struct") and len(node.fields) == 1 and node.fields[0].name == "returnValue":
        node = node.fields[0].type
    if define:
        return node.render(types)
    text = node.render(TypeTable())  # a throwaway table: names are used, definitions dropped
    return text if len(text) <= 96 else _summarize_type(node)


def _summarize_type(node: TypeNode) -> str:
    if node.kind == "array":
        inner = _summarize_type(node.items) if node.items else "any"
        return inner + "[]"
    if node.kind in ("object", "struct"):
        return short_type_name(node.title) if node.title else "object"
    if node.kind == "enum":
        return short_type_name(node.title) if node.title else "string"
    if node.kind == "union":
        return "union"
    return node.kind


# Words a parameter description can use without telling the model anything new.
_GENERIC_NOTE_TERMS = frozenset(
    terms(
        "the a an to of for on in from with by this that which whose given specified target new current "
        "name path value object asset reference instance class type id index list array string number flag "
        "modify use used set get return returns optional default true false whether should must be is are"
    , keep_stop_words=True)
)


def parameter_notes(
    input_schema: dict[str, Any] | None,
    limit: int = 110,
    known_terms: frozenset[str] | set[str] = frozenset(),
    min_new_terms: int = 2,
) -> list[str]:
    """``name: description`` lines, only for descriptions that add information.

    "instance: The MaterialInstanceConstant to modify." repeats the parameter's name and
    type, so it is dropped. A note is kept when it contributes at least ``min_new_terms``
    terms that are not already in the tool name, the parameter name, its type or a small
    list of filler words.
    """
    notes: list[str] = []
    properties = input_schema.get("properties") if isinstance(input_schema, dict) else None
    for name, sub in (properties.items() if isinstance(properties, dict) else ()):
        if not isinstance(sub, dict):
            continue
        description = str(sub.get("description") or "").strip()
        if not description or description == REF_DESCRIPTION:
            continue
        if min_new_terms > 0:
            covered = set(known_terms) | set(terms(name, keep_stop_words=True)) | _GENERIC_NOTE_TERMS
            covered |= set(terms(_type_words(sub), keep_stop_words=True))
            new_terms = {term for term in terms(description, keep_stop_words=True) if term not in covered}
            if len(new_terms) < min_new_terms:
                continue
        # A property name is printed the way the signature prints it: quoted unless it is
        # a plain identifier, so an odd name cannot start a line of its own.
        label = name if _NAME_AT.fullmatch(str(name)) else json.dumps(str(name))
        notes.append(f"{label}: {_first_paragraph(description, limit)}")
    return notes


def _type_words(schema: dict[str, Any]) -> str:
    """Titles and primitive type names found in a schema fragment (shallow)."""
    found: list[str] = []
    stack: list[Any] = [schema]
    while stack and len(found) < 24:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("title"), str):
                found.append(short_type_name(node["title"]))
            if isinstance(node.get("type"), str):
                found.append(node["type"])
            stack.extend(value for key, value in node.items() if key in ("items", "properties", "oneOf") or isinstance(value, dict))
        elif isinstance(node, list):
            stack.extend(node)
    return " ".join(found)


def render_tool(
    name: str,
    description: str,
    input_schema: dict[str, Any] | None,
    output_schema: dict[str, Any] | None = None,
    access: str = "",
    types: TypeTable | None = None,
    description_limit: int = 280,
    parameter_limit: int = 110,
    with_parameter_notes: bool = True,
    define_return_types: bool = False,
) -> str:
    """A complete compact tool entry: signature, access mode, description, parameter notes."""
    head = render_signature(name, input_schema, output_schema, types, define_return_types)
    if access:
        head += f"  [{access}]"
    lines = [head]
    summary = _first_paragraph(description or "", description_limit)
    if summary:
        lines.append("  " + summary)
    if with_parameter_notes:
        known = frozenset(terms(name + " " + (description or ""), keep_stop_words=True))
        lines.extend("  - " + note for note in parameter_notes(input_schema, parameter_limit, known))
    return "\n".join(lines)


# -- text -> shape: the proof that the notation loses nothing a call needs ---------------


class SignatureSyntaxError(ValueError):
    pass


_NAME_AT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NAME_CHAR_AT = re.compile(r"[A-Za-z0-9_]")
_NUMBER_AT = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?")
_RANGE_AT = re.compile(r"\(-?[0-9]")


class _Parser:
    """Recursive-descent reader for the notation ``TypeNode.render`` prints."""

    def __init__(self, text: str, definitions: dict[str, str] | None = None) -> None:
        self.text = text
        self.pos = 0
        self.definitions = definitions or {}
        self._resolved: dict[str, dict[str, Any]] = {}
        self._resolving: set[str] = set()

    def peek(self, token: str) -> bool:
        return self.text.startswith(token, self.pos)

    def take(self, token: str) -> bool:
        if self.peek(token):
            self.pos += len(token)
            return True
        return False

    def expect(self, token: str) -> None:
        if not self.take(token):
            raise SignatureSyntaxError(f"expected {token!r} at {self.pos}: {self.text[self.pos:self.pos + 40]!r}")

    def json_value(self) -> Any:
        try:
            value, end = json.JSONDecoder().raw_decode(self.text, self.pos)
        except json.JSONDecodeError as error:
            raise SignatureSyntaxError(f"bad JSON at {self.pos}: {self.text[self.pos:self.pos + 40]!r}") from error
        self.pos = end
        return value

    def raw_json(self) -> tuple[bool, Any]:
        """``json`` and the JSON value right after it (any value: ``jsonfalse`` is the
        false schema), or ``(False, None)`` when the word is a name such as ``jsonish``."""
        try:
            value, end = json.JSONDecoder().raw_decode(self.text, self.pos + 4)
        except json.JSONDecodeError:
            return False, None
        if _NAME_CHAR_AT.match(self.text, end):
            return False, None
        self.pos = end
        return True, value

    def identifier(self) -> str:
        match = _NAME_AT.match(self.text, self.pos)
        if not match:
            raise SignatureSyntaxError(f"expected a name at {self.pos}: {self.text[self.pos:self.pos + 40]!r}")
        self.pos = match.end()
        return match.group()

    def number(self) -> float | int:
        match = _NUMBER_AT.match(self.text, self.pos)
        if not match:
            raise SignatureSyntaxError(f"expected a number at {self.pos}")
        self.pos = match.end()
        text = match.group()
        return float(text) if any(ch in text for ch in ".eE") else int(text)

    def type(self) -> dict[str, Any]:
        options = [self.postfix()]
        while self.take(" | "):
            options.append(self.postfix())
        return options[0] if len(options) == 1 else {"oneOf": options}

    def postfix(self) -> dict[str, Any]:
        node = self.primary()
        while True:
            if self.take("[] unique"):
                node = {"type": "array", "items": node, "uniqueItems": True}
            elif self.take("[]"):
                node = {"type": "array", "items": node}
            else:
                break
        if self.take("@"):
            node = {**node, "extra": self.json_value()}
        if self.take("|null"):
            node = {**node, "nullable": True}
        return node

    def primary(self) -> dict[str, Any]:
        if self.take("("):
            node = self.type()
            self.expect(")")
            return node
        for marker, key in (("ref<", "ref"), ("class<", "class")):
            if self.take(marker):
                end = self.text.index(">", self.pos)
                name = self.text[self.pos:end]
                self.pos = end + 1
                return {key: name}
        if self.take("{[key]: "):
            node = self.type()
            self.expect("}")
            return {"type": "object", "additionalProperties": node}
        if self.take("{"):
            node = self.fields("}", struct=True)
            self.expect("}")
            return node
        if self.peek('"'):
            values = [self.json_value()]
            while self.peek('|"'):
                self.pos += 1
                values.append(self.json_value())
            return {"enum": values}
        if self.peek("json"):
            found, value = self.raw_json()
            if found:
                return {"raw": normalize_schema(value)}
        name = self.identifier()
        if name == "guid" or name in _SCALARS:
            node: dict[str, Any] = {"type": "string", "pattern": GUID_PATTERN} if name == "guid" else {"type": name}
            # A pattern and a range can both follow the type, in that order.
            if name != "guid" and self.take("(pattern="):
                node["pattern"] = self.json_value()
                self.expect(")")
            if self.take("(>="):
                node["minimum"] = self.number()
                self.expect(")")
            elif self.take("(<="):
                node["maximum"] = self.number()
                self.expect(")")
            elif _RANGE_AT.match(self.text, self.pos):
                self.pos += 1
                node["minimum"] = self.number()
                self.expect("..")
                node["maximum"] = self.number()
                self.expect(")")
            return node
        if name == "any":
            return {}
        if name == "object":
            return {"type": "object"}
        return self.named(name)

    def named(self, name: str) -> dict[str, Any]:
        if name in self._resolved:
            return self._resolved[name]
        body = self.definitions.get(name)
        if body is None or name in self._resolving:
            return {"type": "object"}  # an opaque struct: named but never spelled out
        self._resolving.add(name)
        sub = _Parser(body, self.definitions)
        sub._resolved, sub._resolving = self._resolved, self._resolving
        node = sub.type()
        self._resolving.discard(name)
        self._resolved[name] = node
        return node

    def fields(self, closer: str, struct: bool) -> dict[str, Any]:
        properties: dict[str, Any] = {}
        required: list[str] = []
        while not self.peek(closer):
            name = self.json_value() if self.peek('"') else self.identifier()
            marked = self.take("!") if struct else self.take("?")
            self.expect(": ")
            node = dict(self.type())
            if self.take(" = "):
                node["default"] = self.json_value()
            properties[name] = node
            if marked == struct:  # "!" marks required in structs; "?" marks optional in parameters
                required.append(name)
            if not self.take(", "):
                break
        out: dict[str, Any] = {"type": "object"}
        if properties:
            out["properties"] = properties
        if required:
            out["required"] = sorted(required)
        return out


def parse_signature(signature: str, definitions: dict[str, str] | None = None) -> tuple[str, dict[str, Any]]:
    """Read a printed signature back into ``(tool name, parameter shape)``.

    ``definitions`` are the named types a pack prints in its "Types" section
    (``TypeTable.definitions``). The shape has the same form as ``TypeNode.shape()``.
    """
    head = signature.split("\n", 1)[0]
    name, separator, rest = head.partition("(")
    if not separator:
        raise SignatureSyntaxError(f"not a signature: {head[:60]!r}")
    parser = _Parser(rest, definitions)
    if parser.peek("args: "):
        parser.pos += len("args: ")
        shape = parser.type()
    else:
        shape = parser.fields(")", struct=False)
    parser.expect(")")
    return name, shape
