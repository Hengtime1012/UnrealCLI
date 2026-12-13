"""The command line in front of a stranger: errors, input checks, help and the editor commands.

Every failure a user can act on must end in a short message and exit code 1 (2 for a
usage error), never a traceback; a bug keeps its traceback. Nothing here starts Unreal
Engine or touches the network: editors are the in-process fake MCP server, and the
default editor address is pointed at a closed port, so no test can reach an editor that
happens to run on this machine.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from tests import fixtures
from tests.fake_mcp import FakeUnreal
from ucli import cli, paths, snapshot
from ucli.graph.build import build_database
from ucli.mcp.client import McpError
from ucli.ue import engine, headless

GLOSS_RED = "set the gloss on PT_Red to 0.8"


def closed_port_url() -> str:
    """An MCP address on this machine where nothing listens."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/mcp"


def run(*argv: str, stdin: str | None = None) -> tuple[int, str, str]:
    """``ucli <argv>`` in process: (exit code, stdout, stderr), a SystemExit included."""
    out, err = io.StringIO(), io.StringIO()
    feed = mock.patch.object(sys, "stdin", io.StringIO(stdin)) if stdin is not None else contextlib.nullcontext()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), feed:
        try:
            code = cli.main(list(argv))
        except SystemExit as done:
            if done.code is None or isinstance(done.code, int):
                code = int(done.code or 0)
            else:
                code = 1
                err.write(str(done.code))
    return code, out.getvalue(), err.getvalue()


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class CliCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_cli_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in list(os.environ):
            if name.startswith("UCLI_"):
                os.environ.pop(name)
        os.environ["LOCALAPPDATA"] = self.path("appdata")  # an empty editor instance registry
        os.environ["UCLI_CACHE_DIR"] = self.path("cache")
        # No test may reach an editor that runs on this machine's default MCP port.
        default = mock.patch.object(engine, "DEFAULT_URL", closed_port_url())
        default.start()
        self.addCleanup(default.stop)

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)

    def graph(self, name: str = "graph.db", data: dict | None = None) -> str:
        path = self.path(name)
        build_database(data if data is not None else fixtures.snapshot(), path)
        return path

    def project(self, name: str = "Game", association: str = "0.0-test") -> str:
        return write(self.path(name, f"{name}.uproject"), json.dumps({"FileVersion": 3, "EngineAssociation": association}))

    def fake_engine(self, version: tuple[int, int, int] = (5, 9, 0)) -> str:
        """An engine root that passes for one: an empty editor file (never run) and a version file."""
        root = self.path("UE")
        write(engine.editor_cmd(root), "")
        write(os.path.join(root, "Engine", "Build", "Build.version"), json.dumps({"MajorVersion": version[0], "MinorVersion": version[1], "PatchVersion": version[2]}))
        return root

    def never(self, what: str):
        return mock.Mock(side_effect=AssertionError(f"{what} must not be reached"))


# -- one handler for errors a user can act on --------------------------------------------------


class FriendlyErrorTests(CliCase):
    def one_line(self, text: str) -> str:
        lines = [line for line in text.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, text)
        self.assertNotIn("Traceback", text)
        return lines[0]

    def test_a_file_that_is_not_a_graph_gets_a_rebuild_hint(self):
        bogus = write(self.path("notes.db"), "this is not a database, just text " * 40)
        for argv in (["route", "--db", bogus, GLOSS_RED], ["graph", "stats", "--db", bogus], ["map", "--db", bogus]):
            with self.subTest(argv=argv[0]):
                code, _out, err = run(*argv)
                self.assertEqual(code, 1)
                self.assertIn("not an UnrealCLI knowledge graph", err)
                self.assertIn("rebuild it with ucli index", err)
                self.assertNotIn("Traceback", err)

    def test_a_graph_from_another_schema_version_gets_a_rebuild_hint(self):
        db = self.graph()
        with contextlib.closing(sqlite3.connect(db)) as connection:
            connection.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
            connection.commit()
        code, _out, err = run("route", "--db", db, GLOSS_RED)
        self.assertEqual(code, 1)
        self.assertIn("schema version 1", err)
        self.assertIn("rebuild it with ucli index", err)

    def test_database_errors_are_one_line(self):
        db = self.graph()
        with mock.patch.object(cli, "cmd_map", side_effect=sqlite3.OperationalError("database is locked")):
            code, _out, err = run("map", "--db", db)
        self.assertEqual(code, 1)
        line = self.one_line(err)
        self.assertTrue(line.startswith("ucli: "), line)
        self.assertIn("database is locked", line)

    def test_file_errors_are_one_line(self):
        db = self.graph()
        os.makedirs(self.path("a folder"))
        code, _out, err = run("map", "--db", db, "--out", self.path("a folder"))  # a folder where a file should go
        self.assertEqual(code, 1)
        line = self.one_line(err)
        self.assertTrue(line.startswith("ucli: "), line)
        self.assertIn("a folder", line)

    def test_the_packages_own_errors_are_one_line_even_when_their_text_is_not(self):
        with mock.patch.object(cli, "cmd_trim", side_effect=McpError("no MCP server at http://127.0.0.1:1/mcp:\nConnectionRefusedError")):
            code, _out, err = run("trim")
        self.assertEqual(code, 1)
        self.assertEqual(self.one_line(err), "ucli: no MCP server at http://127.0.0.1:1/mcp: ConnectionRefusedError")

    def test_a_bug_keeps_its_traceback(self):
        with mock.patch.object(cli, "cmd_trim", side_effect=KeyError("unexpected")):
            with self.assertRaises(KeyError):
                cli.main(["trim"])

    def test_ucli_debug_shows_the_traceback(self):
        os.environ["UCLI_DEBUG"] = "1"
        with mock.patch.object(cli, "cmd_trim", side_effect=PermissionError(13, "Permission denied", "x.db")):
            with self.assertRaises(PermissionError):
                cli.main(["trim"])

    def test_an_interrupt_exits_130_quietly(self):
        with mock.patch.object(cli, "cmd_trim", side_effect=KeyboardInterrupt):
            code, _out, err = run("trim")
        self.assertEqual((code, err.strip()), (130, "ucli: interrupted"))


# -- arguments ---------------------------------------------------------------------------------


class ArgumentTests(CliCase):
    def test_counts_must_be_positive_whole_numbers(self):
        cases = [
            ["route", "-k", "0", "x"],
            ["route", "--budget", "-5", "x"],
            ["route", "-k", "two", "x"],
            ["graph", "refs", "PT_Red", "--depth", "0"],
            ["index", "--timeout", "0"],
            ["call", "a.b", "--timeout", "-1"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, _out, err = run(*argv)
                self.assertEqual(code, 2)
                self.assertTrue("must be 1 or more" in err or "not a whole number" in err, err)

    def test_the_ask_alias_is_gone_and_typos_get_a_suggestion(self):
        code, _out, err = run("ask", "anything")
        self.assertEqual(code, 2)
        self.assertIn("unknown command 'ask'", err)
        code, _out, err = run("roue", "anything")
        self.assertEqual(code, 2)
        self.assertIn("did you mean 'route'?", err)

    def test_no_command_prints_the_help(self):
        code, out, _err = run()
        self.assertEqual(code, 2)
        self.assertIn("Start here:", out)

    def test_graph_questions_need_a_name(self):
        db = self.graph()
        code, _out, err = run("graph", "refs", "--db", db)
        self.assertEqual(code, 1)
        self.assertIn("needs an asset name", err)


# -- ucli index checks its inputs before a long run ------------------------------------------


class IndexInputTests(CliCase):
    def export(self, path: str | None = None):
        """A stand-in for the headless export that writes the fixture snapshot."""
        def fake(project, **_kwargs):
            out = path or os.path.join(os.path.dirname(project), "Saved", "UnrealCLI", "snapshot.json")
            write(out, json.dumps(fixtures.snapshot()))
            return out

        return mock.patch.object(headless, "export_snapshot", side_effect=fake)

    def test_a_missing_or_wrong_project_is_refused_before_anything_starts(self):
        not_a_project = write(self.path("notes.txt"), "hello")
        os.makedirs(self.path("Empty"))
        cases = {
            self.path("Missing", "Missing.uproject"): "no such project file",
            not_a_project: "not an Unreal project file",
            self.path("Empty"): "no .uproject file in it",
        }
        with mock.patch.object(headless, "export_snapshot", self.never("the export")):
            for value, message in cases.items():
                with self.subTest(value=value):
                    code, _out, err = run("index", "--project", value)
                    self.assertEqual(code, 1)
                    self.assertIn(message, err)
                    self.assertNotIn("starting a headless editor", err)

    def test_a_project_folder_is_as_good_as_its_project_file(self):
        project = self.project()
        with self.export():
            code, out, err = run("index", "--project", os.path.dirname(project))
        self.assertEqual(code, 0, err)
        self.assertIn(os.path.join("Game", "Saved", "UnrealCLI", "graph.db"), out)

    def test_a_wrong_engine_folder_is_refused_before_the_announcement(self):
        project = self.project()
        os.makedirs(self.path("NotAnEngine"))
        with mock.patch.object(headless, "export_snapshot", self.never("the export")):
            code, _out, err = run("index", "--project", project, "--engine", self.path("NotAnEngine"))
        self.assertEqual(code, 1)
        self.assertIn("is not an Unreal Engine folder", err)
        self.assertNotIn("starting a headless editor", err)

    def test_an_engine_older_than_59_is_refused(self):
        project = self.project()
        root = self.fake_engine((5, 4, 4))
        with mock.patch.object(headless, "export_snapshot", self.never("the export")):
            code, _out, err = run("index", "--project", project, "--engine", root)
        self.assertEqual(code, 1)
        self.assertIn("needs 5.9 or newer", err)
        self.assertIn("5.4.4", err)

    def test_the_engine_is_named_when_the_run_is_announced(self):
        project = self.project()
        root = self.fake_engine()
        with self.export():
            code, _out, err = run("index", "--project", project, "--engine", root)
        self.assertEqual(code, 0, err)
        self.assertIn("starting a headless editor (Unreal Engine 5.9.0)", err)

    def test_an_editor_with_the_project_open_is_reported_before_the_run(self):
        project = self.project()
        record = {"pid": os.getpid(), "project": project, "ports": {"mcp": 8123}, "start_utc": "2026-11-28T10:00:00Z"}
        write(self.path("appdata", "UnrealEngine", "Instances", "8123.json"), json.dumps(record))
        with mock.patch.object(headless, "export_snapshot", self.never("the export")):
            code, _out, err = run("index", "--project", project)
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        self.assertIn("ucli index --mcp", err)

    def test_mcp_and_snapshot_do_not_mix(self):
        code, _out, err = run("index", "--mcp", "--snapshot", self.path("s.json"))
        self.assertEqual(code, 2)
        self.assertIn("not allowed with", err)

    def test_a_missing_snapshot_and_a_folder_for_db_are_refused(self):
        code, _out, err = run("index", "--snapshot", self.path("missing.json"))
        self.assertEqual((code, "no such snapshot file" in err), (1, True), err)
        snapshot_path = write(self.path("s.json"), json.dumps(fixtures.snapshot()))
        os.makedirs(self.path("folder.db"))
        code, _out, err = run("index", "--snapshot", snapshot_path, "--db", self.path("folder.db"))
        self.assertEqual((code, "is a folder" in err), (1, True), err)

    def test_zero_toolsets_fail_with_a_hint_and_leave_the_old_graph_alone(self):
        db = self.graph()
        with open(db, "rb") as handle:
            before = handle.read()
        empty = fixtures.snapshot()
        empty["toolsets"] = []
        snapshot_path = write(self.path("empty.json"), json.dumps(empty))
        code, _out, err = run("index", "--snapshot", snapshot_path, "--db", db)
        self.assertEqual(code, 1)
        self.assertIn("no toolsets came back", err)
        self.assertIn("All Toolsets", err)
        with open(db, "rb") as handle:
            self.assertEqual(handle.read(), before)
        full = write(self.path("full.json"), json.dumps(fixtures.snapshot()))
        code, _out, err = run("index", "--snapshot", full, "--db", db, "--exclude", "demo.")
        self.assertEqual(code, 1)
        self.assertIn("--exclude left out all 5 toolsets", err)

    def test_mcp_with_no_editor_anywhere_fails_at_once(self):
        with mock.patch.object(snapshot, "from_mcp", self.never("the catalog read")):
            started = time.monotonic()
            code, _out, err = run("index", "--mcp", "--db", self.path("graph.db"))
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(code, 1)
        self.assertIn("no running Unreal editor was found", err)

    def test_mcp_at_a_given_address_that_is_silent_says_it_waits(self):
        url = closed_port_url()
        with mock.patch.object(snapshot, "from_mcp", return_value=fixtures.snapshot()) as read:
            code, _out, err = run("index", "--mcp", url, "--db", self.path("graph.db"))
        self.assertEqual(code, 0, err)
        self.assertIn(f"nothing answers at {url} yet", err)
        self.assertEqual(read.call_args[0][0], url)

    def test_mcp_reads_a_live_editor_without_a_warning(self):
        editor = FakeUnreal()
        self.addCleanup(editor.close)
        code, out, err = run("index", "--mcp", editor.url, "--db", self.path("graph.db"))
        self.assertEqual(code, 0, err)
        self.assertIn("reading the tool catalog", err)
        self.assertIn("5 toolsets", out)

    def test_with_nothing_to_index_it_points_at_the_demo(self):
        with contextlib.chdir(self.dir):
            code, _out, err = run("index")
        self.assertEqual(code, 1)
        self.assertIn("ucli demo", err)


# -- help ----------------------------------------------------------------------------------------


class HelpTests(CliCase):
    OWN = ("demo", "doctor", "index", "route", "graph", "map", "trim", "hook", "call", "py", "sandbox", "cards", "legacy-coverage")

    def test_every_command_has_a_description_and_examples(self):
        parser = cli.build_parser()
        commands = parser._ucli_commands.choices
        for name in self.OWN:
            with self.subTest(command=name):
                sub = commands[name]
                self.assertGreater(len(sub.description or ""), 80)
                self.assertTrue((sub.epilog or "").startswith("examples:"), sub.epilog)
                self.assertIn(f"ucli {name}", sub.epilog)

    def test_the_top_level_help_leads_with_what_users_need(self):
        code, out, _err = run("--help")
        self.assertEqual(code, 0)
        order = [out.index(title) for title in ("Start here:", "Everyday commands:", "Maintainer commands:")]
        self.assertEqual(order, sorted(order))
        maintainers = out.index("Maintainer commands:")
        listed = {line.split()[0]: number for number, line in enumerate(out.splitlines()) if line.startswith("  ") and not line.startswith("   ")}
        boundary = out[:maintainers].count("\n")
        for name in ("cards", "legacy-coverage", "bench"):
            self.assertGreater(listed[name], boundary, name)
        for name in ("demo", "doctor", "index", "route"):
            self.assertLess(listed[name], boundary, name)
        self.assertNotIn("ask", listed)

    def test_a_command_usage_line_starts_with_the_command(self):
        code, out, _err = run("route", "--help")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("usage: ucli route"), out[:80])

    def test_setup_is_a_first_step_and_the_guides_are_links(self):
        code, out, _err = run("--help")
        self.assertEqual(code, 0)
        start, everyday = out.index("Start here:"), out.index("Everyday commands:")
        self.assertEqual([line.split()[0] for line in out[start:everyday].splitlines()[1:] if line.strip()], ["demo", "setup", "doctor"])
        # A regular install carries no README.md or docs folder: the help points at the published guides.
        self.assertIn(paths.README_URL, out)
        self.assertIn(paths.DOCS_URL + "clients.md", out)
        self.assertNotIn("README.md", out)

    def test_the_hook_help_says_setup_registers_it(self):
        # `ucli hook` runs before argparse (a hook must never exit 2), so its help is read here, and the
        # text a person at a terminal gets is HOOK_HELP (tests/test_infrastructure.py runs that).
        hook = cli.build_parser()._ucli_commands.choices["hook"]
        for text in (hook.description + hook.epilog, cli.HOOK_HELP):
            with self.subTest(text=text[:40]):
                self.assertIn("ucli setup", text)
                self.assertIn("settings.local.json", text)
                self.assertNotIn('"command": "ucli hook"', text)  # no hand-written entry next to the one setup writes

    def test_the_call_help_leads_with_a_form_every_shell_takes(self):
        code, out, _err = run("call", "--help")
        self.assertEqual(code, 0)
        examples = out[out.index("examples:"):].splitlines()[1:]
        self.assertTrue(examples[0].strip().startswith("ucli call unrealcli.Router.route @args.json"), examples[0])
        for shell in ("(bash, zsh", "(Windows PowerShell 5.1)", "(cmd)"):
            self.assertIn(shell, out)


# -- --json for graph, map and trim ------------------------------------------------------------


class JsonOutputTests(CliCase):
    def setUp(self):
        super().setUp()
        self.db = self.graph()

    def json_of(self, *argv: str):
        code, out, err = run(*argv, "--db", self.db, "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_graph_answers_as_json(self):
        refs = self.json_of("graph", "refs", "TX_Grain", "--depth", "3")
        self.assertEqual((refs["asset"], refs["relation"], refs["depth"]), ("/Game/Tex/TX_Grain", "referencers", 3))
        self.assertIn({"key": "/Game/Props/BP_TallLamp", "hops": 3, "class": "PropBlueprint"}, refs["found"])
        deps = self.json_of("graph", "deps", "PT_Red")
        self.assertIn("/Game/Tex/TX_Grain", [item["key"] for item in deps["found"]])
        tools = self.json_of("graph", "tools", "PT_Lacquer")
        self.assertIn("demo.PaintTools.SetTone", [item["tool"] for item in tools])
        found = self.json_of("graph", "find", "lamp")
        self.assertIn("/Game/Props/BP_Lamp", [item["asset"] for item in found])
        self.assertEqual(self.json_of("graph", "stats")["nodes"]["toolset"], 5)

    def test_map_as_json_holds_the_same_names_as_the_text_map(self):
        rows = self.json_of("map")["toolsets"]
        self.assertIn({"toolset": "demo.GraphTools", "tools": ["AddNode", "CompileMachine", "ConnectNodes", "DisconnectNodes", "FindNodes"]}, rows)
        _code, text, _err = run("map", "--db", self.db)
        for row in rows:
            self.assertIn(f"{row['toolset']}: {', '.join(row['tools'])}", text)

    def test_trim_as_json(self):
        payload = self.json_of("trim")
        self.assertEqual(payload["ini_section"], "[/Script/ToolsetRegistry.ToolsetRegistrySettings]")
        self.assertEqual(payload["listing_chars"], sum(item["listing_chars"] for item in payload["suggestions"]))
        self.assertEqual(len(payload["ini_lines"]), sum(len(item["toolsets"]) for item in payload["suggestions"]))


# -- commands from other modules ---------------------------------------------------------------


class ExtraCommandTests(CliCase):
    def test_extra_commands_are_added_and_listed(self):
        def add_extra_parsers(sub):
            hello = sub.add_parser("hello", help="say hello")
            hello.set_defaults(run=lambda args: print("hello") or 0)

        module = types.ModuleType("ucli.extras_cli")
        module.add_extra_parsers = add_extra_parsers
        with mock.patch.dict(sys.modules, {"ucli.extras_cli": module}):
            code, out, _err = run("hello")
            self.assertEqual((code, out.strip()), (0, "hello"))
            _code, help_text, _err = run("--help")
        self.assertIn("More commands:", help_text)
        self.assertLess(help_text.index("  hello "), help_text.index("Maintainer commands:"))

    def test_a_missing_extras_module_is_ignored_silently(self):
        with mock.patch.dict(sys.modules, {"ucli.extras_cli": None}):  # None: the import fails as "not found"
            code, out, err = run("--help")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Start here:", out)

    def test_a_broken_extras_module_costs_only_its_own_commands(self):
        module = types.ModuleType("ucli.extras_cli")
        module.add_extra_parsers = mock.Mock(side_effect=RuntimeError("half written"))
        db = self.graph()
        with mock.patch.dict(sys.modules, {"ucli.extras_cli": module}):
            code, out, err = run("map", "--db", db)
            self.assertEqual(code, 0)
            self.assertIn("demo.PaintTools", out)
            self.assertIn("the extra commands could not be loaded", err)
            os.environ["UCLI_DEBUG"] = "1"
            with self.assertRaises(RuntimeError):
                cli.build_parser()

    def test_the_guard_hook_exits_zero_even_when_it_cannot_load(self):
        with mock.patch.dict(sys.modules, {"ucli.guard": None}):
            self.assertEqual(run("guard", "--nonsense", stdin="not json")[0], 0)


# -- ucli call and ucli py -----------------------------------------------------------------------


class EditorCommandTests(CliCase):
    def setUp(self):
        super().setUp()
        self.editor = FakeUnreal()
        self.addCleanup(self.editor.close)
        self.editor.toolsets[cli.PYTHON_TOOLSET] = {"name": cli.PYTHON_TOOLSET, "description": "invented", "tools": []}

    def last_call(self) -> dict:
        name, arguments = self.editor.calls[-1]
        self.assertEqual(name, "call_tool")
        return arguments

    def test_call_prints_the_tools_text(self):
        code, out, err = run("call", "demo.PaintTools.GetFinish", '{"name": "Gloss"}', "--mcp", self.editor.url)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.last_call(), {"toolset_name": "demo.PaintTools", "tool_name": "GetFinish", "arguments": {"name": "Gloss"}})
        self.assertEqual(json.loads(out)["returnValue"]["echo"]["tool_name"], "GetFinish")

    def test_call_takes_arguments_from_a_file_or_stdin(self):
        arguments = write(self.path("args.json"), '{"name": "Grain"}')
        self.assertEqual(run("call", "demo.PaintTools.GetFinish", "@" + arguments, "--mcp", self.editor.url)[0], 0)
        self.assertEqual(self.last_call()["arguments"], {"name": "Grain"})
        self.assertEqual(run("call", "demo.PaintTools.GetFinish", "-", "--mcp", self.editor.url, stdin='{"name": "Tone"}')[0], 0)
        self.assertEqual(self.last_call()["arguments"], {"name": "Tone"})
        # Windows PowerShell pipes text to a program with a byte order mark in front.
        self.assertEqual(run("call", "demo.PaintTools.GetFinish", "-", "--mcp", self.editor.url, stdin='\ufeff{"name": "Gloss"}')[0], 0)
        self.assertEqual(self.last_call()["arguments"], {"name": "Gloss"})

    def test_piped_input_is_utf8_whatever_the_code_page(self):
        # On Windows, Python decodes a pipe with the system's code page, and Windows PowerShell 5.1
        # sends UTF-8 with a byte order mark: the bytes are what count.
        cases = (
            b'\xef\xbb\xbf{"name": "Gl\xc3\xb6ss"}\r\n',  # UTF-8 with the mark
            b'{"name": "Gl\xc3\xb6ss"}\n',  # UTF-8 without it
            b'{"name": "Gl\xf6ss"}\n',  # not UTF-8: the code page's own bytes, as cmd pipes an ANSI file
        )
        for raw in cases:
            with self.subTest(raw=raw), mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="cp1252")):
                code, _out, err = run("call", "demo.PaintTools.GetFinish", "-", "--mcp", self.editor.url)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.last_call()["arguments"], {"name": "Gl\N{LATIN SMALL LETTER O WITH DIAERESIS}ss"})
        source = io.TextIOWrapper(io.BytesIO(b"\xef\xbb\xbfprint('caf\xc3\xa9')\r\n"), encoding="cp1252")
        with mock.patch.object(sys, "stdin", source):
            code, _out, err = run("py", "-", "--mcp", self.editor.url)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.last_call()["arguments"]["script"]["content"], "print('caf\N{LATIN SMALL LETTER E WITH ACUTE}')\n")

    def test_a_tool_error_exits_1_with_its_text(self):
        code, out, _err = run("call", "nowhere.Toolset.Tool", "--mcp", self.editor.url)
        self.assertEqual(code, 1)
        self.assertIn("Unknown tool", out)

    def test_bad_input_is_explained(self):
        cases = [
            (("call", "NoDotHere", "--mcp", self.editor.url), "not a full tool name"),
            (("call", "demo.PaintTools.GetFinish", "{not json", "--mcp", self.editor.url), "not valid JSON"),
            (("call", "demo.PaintTools.GetFinish", "[1, 2]", "--mcp", self.editor.url), "must be a JSON object"),
            (("py", self.path("missing.py"), "--mcp", self.editor.url), "no such file"),
        ]
        for argv, message in cases:
            with self.subTest(argv=argv[:2]):
                code, _out, err = run(*argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)

    def test_no_editor_is_a_clear_error(self):
        code, _out, err = run("call", "demo.PaintTools.GetFinish", "--mcp", closed_port_url())
        self.assertEqual(code, 1)
        self.assertIn("no MCP server at", err)
        self.assertIn("ucli doctor", err)
        self.assertNotIn("Traceback", err)

    def test_py_runs_code_files_and_stdin_through_the_python_tool(self):
        script = write(self.path("report.py"), "import unreal\nunreal.log('hi')\n")
        for argv, stdin, content in (
            (("py", "1 + 1"), None, "1 + 1"),
            (("py", script), None, "import unreal\nunreal.log('hi')\n"),
            (("py", "-"), "print('from stdin')", "print('from stdin')"),
        ):
            with self.subTest(argv=argv):
                code, out, err = run(*argv, "--mcp", self.editor.url, stdin=stdin)
                self.assertEqual(code, 0, err)
                call = self.last_call()
                self.assertEqual((call["toolset_name"], call["tool_name"]), (cli.PYTHON_TOOLSET, cli.PYTHON_TOOL))
                self.assertEqual(call["arguments"], {"script": {"content": content, "language": "Python"}})
                self.assertIn('"echo"', out)  # the returnValue, unwrapped and printed as JSON

    def test_json_prints_the_raw_result(self):
        code, out, _err = run("call", "demo.PaintTools.GetFinish", "--mcp", self.editor.url, "--json")
        self.assertEqual(code, 0)
        self.assertIn("content", json.loads(out))

    def test_the_editor_of_the_project_here_is_found(self):
        project = self.project()
        record = {"pid": os.getpid(), "project": project, "mcp_url": self.editor.url, "start_utc": "2026-11-28T10:00:00Z"}
        write(self.path("appdata", "UnrealEngine", "Instances", "1.json"), json.dumps(record))
        with contextlib.chdir(os.path.dirname(project)):
            code, _out, err = run("call", "demo.PaintTools.ListFinishes")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.last_call()["tool_name"], "ListFinishes")


if __name__ == "__main__":
    unittest.main()
