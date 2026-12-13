import unittest

from tests import fixtures
from ucli import text
from ucli.catalog import Catalog
from ucli.signature import GUID_PATTERN, SignatureSyntaxError, TypeNode, TypeTable, normalize_schema, parameter_notes, parse_signature, render_signature, render_tool


class TextTests(unittest.TestCase):
    def test_identifiers_split_on_case_digits_and_underscores(self):
        self.assertEqual(text.split_identifier("SetLODScreenSize"), ["set", "lod", "screen", "size"])
        self.assertEqual(text.split_identifier("Texture2D"), ["texture", "2d"])
        self.assertEqual(text.split_identifier("get_node_by_guid"), ["get", "node", "by", "guid"])
        self.assertEqual(text.split_identifier("bOverride"), ["override"])
        self.assertEqual(text.split_identifier("PCGEditorSubsystem"), ["pcg", "editor", "subsystem"])

    def test_inflections_of_a_word_share_a_stem(self):
        for group in (
            ("create", "creates", "creating", "created", "creation"),
            ("scale", "scaling", "scaled"),
            ("connect", "connection", "connected", "connecting"),
            ("add", "adding", "adds"),
            ("property", "properties"),
            ("mesh", "meshes"),
        ):
            self.assertEqual(len({text.stem(word) for word in group}), 1, group)

    def test_stemmer_leaves_lookalikes_alone(self):
        self.assertEqual(text.stem("string"), "string")
        self.assertEqual(text.stem("physics"), "physics")
        self.assertEqual(text.stem("class"), "class")
        self.assertNotEqual(text.singular("settings"), text.stem("set"))  # the noun must not become the verb

    def test_terms_drop_stop_words_but_keep_tool_verbs(self):
        self.assertEqual(text.terms("Please get the names of all the nodes"), ["get", "nam", "nod"])

    def test_negated_clauses_are_removed(self):
        self.assertEqual(text.strip_negated("Don't delete the lights, just turn off their shadows"), ", just turn off their shadows")
        self.assertNotIn("material", text.strip_negated("rename the mesh without touching its materials"))

    def test_other_scripts_survive_tokenizing(self):
        self.assertEqual(text.words("créer un matériau"), ["créer", "un", "matériau"])
        self.assertGreater(text.non_ascii_share("マテリアルを作成して"), 0.9)
        self.assertEqual(text.non_ascii_share("create a material"), 0.0)

    def test_class_names_are_shortened(self):
        self.assertEqual(text.short_class_name("/Script/Engine.MaterialInstanceConstant"), "MaterialInstanceConstant")
        self.assertEqual(text.short_class_name("Class@/Script/Engine.Actor"), "Actor")
        self.assertEqual(text.module_of_class("/Script/Niagara.NiagaraSystem"), "Niagara")


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.from_unreal(fixtures.toolsets())

    def test_every_fixture_schema_survives_tree_and_text_round_trips(self):
        for toolset in self.catalog.toolsets.values():
            table = TypeTable()
            printed = [(tool, render_signature(tool.short_name, tool.input_schema, None, table)) for tool in toolset.tools]
            for tool, signature in printed:
                for schema in (tool.input_schema, tool.output_schema):
                    if schema is not None:
                        self.assertEqual(TypeNode.parse(schema).to_schema(), normalize_schema(schema), tool.name)
                name, shape = parse_signature(signature, table.definitions)
                self.assertEqual(name, tool.short_name)
                self.assertEqual(shape, TypeNode.parse(tool.input_schema).shape(), signature)

    def test_awkward_schemas_round_trip(self):
        schema = {
            "type": "object",
            "properties": {
                "id": {"type": "string", "pattern": GUID_PATTERN},
                "code": {"type": "string", "pattern": "^a/b(c)$"},
                "weights": {"type": "object", "additionalProperties": {"type": "number"}},
                "choice": {"oneOf": [{"type": "string"}, {"type": "integer", "minimum": 1, "maximum": 5}]},
                "maybe": {"type": ["string", "null"]},
                "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string", "enum": ["a, b", "c|d"]}}, "minItems": 1},
                "odd name": {"type": "boolean", "default": True},
                "tree": {"$ref": "#/definitions/Node", "definitions": {"Node": {"type": "object"}}},
                "tags": {"type": "array", "items": {"type": "string"}, "uniqueItems": True},
                "free": {},
            },
            "required": ["id", "choice"],
        }
        node = TypeNode.parse(schema)
        self.assertEqual(node.to_schema(), normalize_schema(schema))
        table = TypeTable()
        signature = render_signature("Odd", schema, None, table)
        self.assertEqual(parse_signature(signature, table.definitions)[1], node.shape())
        self.assertIn("id: guid", signature)
        self.assertIn('"odd name"?: boolean = true', signature)

    def test_references_print_as_ref_and_class(self):
        tool = self.catalog.tool("demo.StageTools.AddToStage")
        table = TypeTable()
        signature = render_signature(tool.short_name, tool.input_schema, tool.output_schema, table)
        self.assertEqual(signature, "AddToStage(propType: class<Prop>, at: Point) -> ref<Prop>")
        self.assertEqual(table.definitions, {"Point": "{x!: number, y!: number}"})

    def test_same_title_with_different_shapes_is_not_merged(self):
        table = TypeTable()
        first = TypeNode.parse({"type": "object", "title": "Pair", "properties": {"a": {"type": "string"}}}).render(table)
        second = TypeNode.parse({"type": "object", "title": "Pair", "properties": {"b": {"type": "number"}}}).render(table)
        self.assertEqual(first, "Pair")
        self.assertEqual(second, "{b: number}")

    def test_notes_keep_information_and_drop_repetition(self):
        tool = self.catalog.tool("demo.PaintTools.SetFinish")
        notes = parameter_notes(tool.input_schema, known_terms=frozenset(text.terms("SetFinish")))
        self.assertEqual(notes, ["name: Finish value name, for example Gloss or Grain."])
        self.assertEqual(parameter_notes(self.catalog.tool("demo.PaintTools.SetTone").input_schema), [])

    def test_compact_form_is_smaller_than_the_definition(self):
        for tool in self.catalog.tools.values():
            compact = render_tool(tool.short_name, tool.description, tool.input_schema, tool.output_schema, tool.access, TypeTable())
            self.assertLess(len(compact), tool.call_chars, tool.name)
            self.assertLess(tool.call_chars, tool.describe_chars + 1)

    def test_bad_signature_text_is_rejected(self):
        with self.assertRaises(SignatureSyntaxError):
            parse_signature("not a signature")
        with self.assertRaises(SignatureSyntaxError):
            parse_signature("Tool(a: string, b)")

    def test_clones_share_an_equivalence_key(self):
        first = self.catalog.tool("demo.GraphTools.ConnectNodes")
        second = self.catalog.tool("demo.GraphSubsystem.ConnectNodes")
        self.assertEqual(first.equivalence_key, second.equivalence_key)
        self.assertNotEqual(first.equivalence_key, self.catalog.tool("demo.GraphTools.DisconnectNodes").equivalence_key)


if __name__ == "__main__":
    unittest.main()
