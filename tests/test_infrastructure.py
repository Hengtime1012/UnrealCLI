"""Robustness, safety and portability of the plumbing around the router.

Covers the graph build and graph files, the prompt hook, the MCP client, the headless
export and the command line. Nothing here starts Unreal Engine or uses the network:
editors are in-process servers or patched process launches, and "a regular install" is a
copy of the package alone in a temporary folder.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests import fixtures
from tests.fake_mcp import FakeUnreal, ScriptedServer, event, http_reply
from ucli import cli, hook, paths, snapshot
from ucli.graph import build
from ucli.graph.build import build_assets, build_database
from ucli.graph.store import Graph
from ucli.mcp.client import DEFAULT_URL, McpClient, McpError, wait_for_tools
from ucli.pack import HOOK_MAX_CHARS, RISK_NOTE
from ucli.router import Router
from ucli.ue import engine, headless

PYTHON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))  # <plugin>/Content/Python
GLOSS_RED = "set the gloss on PT_Red to 0.8"
RED_LINE = "PT_Red = /Game/Paints/PT_Red.PT_Red"


def read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def run_cli(*argv: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(list(argv))
    assert code == 0, f"ucli {' '.join(argv)} exited {code}"
    return out.getvalue()


@contextlib.contextmanager
def working_directory(path: str):
    previous = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def child_env(**extra: str) -> dict[str, str]:
    """The environment for a child Python: none of the caller's PYTHON* or UCLI_* settings."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "UCLI_"))}
    env.update(PYTHONPATH=PYTHON_ROOT, PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def installed_copy(folder: str) -> str:
    """The ``ucli`` package alone in a site-packages folder, the way a regular pip install leaves it."""
    site = os.path.join(folder, "site-packages")
    shutil.copytree(os.path.join(PYTHON_ROOT, "ucli"), os.path.join(site, "ucli"), ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return site


def synthetic_assets(count: int) -> list[dict]:
    """Invented static meshes with a dozen index terms each."""
    rows = []
    for index in range(count):
        package = f"/Game/Zone{index % 50}/Kind{index % 7}/Set{index % 13}/SM_Rock{index}Part{index * 7 % 101}"
        rows.append({"package": package, "name": package.rsplit("/", 1)[-1], "class": "StaticMesh", "deps": [], "tags": {}})
    return rows


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_infra_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        environment = mock.patch.dict(os.environ)  # whatever a test sets is undone
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("UCLI_DB", "UCLI_HOOK", "UCLI_MCP_URL", "UCLI_ENGINE"):
            os.environ.pop(name, None)
        os.environ["LOCALAPPDATA"] = self.path("appdata")  # an empty editor instance registry

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)

    def make_project(self, name: str = "Game", folder: str | None = None) -> str:
        return write(os.path.join(folder or self.path(name), f"{name}.uproject"), json.dumps({"FileVersion": 3, "EngineAssociation": "0.0-test"}))

    def fake_engine(self) -> str:
        """An engine root that passes for one: an empty editor file (never run) and the sandbox template."""
        root = self.path("UE")
        write(engine.editor_cmd(root), "")
        for part in ("Config", "Content"):
            os.makedirs(os.path.join(root, "Templates", "TP_ThirdPersonBP", part), exist_ok=True)
        return root

    def register_editor(self, project: str, port: int, started: str = "2026-11-28T10:00:00Z") -> str:
        """An instance record like the one a running editor writes, for this (live) process."""
        record = {"pid": os.getpid(), "project": project, "ports": {"mcp": port}, "start_utc": started}
        return write(self.path("appdata", "UnrealEngine", "Instances", f"{port}.json"), json.dumps(record))


# -- building and opening the graph ------------------------------------------------------


class GraphBuildTests(TempDirCase):
    def test_a_fresh_build_never_deletes(self):
        # Deleting a document's terms walks every term of its scope. Once per asset, that
        # made a build quadratic; a fresh graph has nothing to delete.
        statements: list[str] = []
        with Graph() as graph:
            graph.db.set_trace_callback(statements.append)
            build_assets(graph, synthetic_assets(300))
            graph.db.set_trace_callback(None)
        self.assertGreater(len(statements), 300)
        self.assertEqual([sql for sql in statements if sql.lstrip().upper().startswith("DELETE")], [])

    def test_build_work_grows_linearly_with_assets(self):
        def work(count: int) -> int:
            steps = [0]

            def tick() -> int:
                steps[0] += 1
                return 0

            with Graph() as graph:
                graph.db.set_progress_handler(tick, 100)  # called every 100 SQLite instructions
                build_assets(graph, synthetic_assets(count))
                graph.db.set_progress_handler(None, 0)
            return steps[0]

        small, large = work(400), work(1600)
        # Four times the assets: about four times the work when linear, sixteen when quadratic.
        self.assertLess(large / small, 6.0, (small, large))

    def test_five_thousand_assets_build_in_seconds(self):
        data = fixtures.snapshot()
        data["assets"] = data["assets"] + synthetic_assets(5000)
        started = time.perf_counter()
        stats = build_database(data, self.path("big.db"))
        elapsed = time.perf_counter() - started
        self.assertEqual(stats["assets"]["assets"], 10 + 5000)
        self.assertLess(elapsed, 4.0)  # well under a second after the fix; the quadratic build took about 10 s

    def test_indexing_a_document_again_replaces_its_terms(self):
        with Graph() as graph:
            node = graph.add_node("asset", "/Game/A", "A")
            graph.index_terms("asset", node, {"rock": 1.0, "moss": 1.0})
            graph.index_terms("asset", node, {"sand": 2.0})
            self.assertEqual(graph.search("asset", ["rock"]), [])
            self.assertEqual([found for found, _score in graph.search("asset", ["sand"])], [node])
            self.assertEqual(graph.scope_stats("asset"), (1, 2.0))

    def test_actors_belong_to_the_longest_matching_level(self):
        def row(package: str, class_name: str) -> dict:
            return {"package": package, "name": package.rsplit("/", 1)[-1], "class": class_name, "deps": [], "tags": {}}

        rows = [
            row("/Game/Maps/Arena", "World"),
            row("/Game/Maps/Arena_Night", "World"),
            row("/Game/Maps/Arena/Night", "World"),
            row("/Game/__ExternalActors__/Maps/Arena/0/AB/A1", "Prop"),
            row("/Game/__ExternalActors__/Maps/Arena_Night/0/AB/A2", "Prop"),
            row("/Game/__ExternalActors__/Maps/Arena/Night/1/CD/A3", "Prop"),
            row("/Game/__ExternalActors__/Maps/Elsewhere/0/AB/A4", "Prop"),
        ]
        with Graph() as graph:
            build_assets(graph, rows)

            def level(actor: str) -> list[str]:
                node = graph.node("actor", f"/Game/__ExternalActors__/{actor}")
                return [graph.node_by_id(target).key for _kind, target, _w in graph.out_edges(node.id, ["in_level"])]

            self.assertEqual(level("Maps/Arena/0/AB/A1"), ["/Game/Maps/Arena"])
            self.assertEqual(level("Maps/Arena_Night/0/AB/A2"), ["/Game/Maps/Arena_Night"])
            self.assertEqual(level("Maps/Arena/Night/1/CD/A3"), ["/Game/Maps/Arena/Night"])
            self.assertEqual(level("Maps/Elsewhere/0/AB/A4"), [])


class ReadOnlyOpenTests(TempDirCase):
    # '?' cannot be part of a Windows file name.
    FOLDERS = ["C#Game", "Game 100%25", "Gr\u00fcn Spiel", "a%20b"] + ([] if os.name == "nt" else ["what?", "a#b?c"])

    def test_odd_folder_names_open_read_only_without_stray_files(self):
        for number, folder in enumerate(self.FOLDERS):
            with self.subTest(folder=folder):
                parent = self.path(f"case{number}")
                db = os.path.join(parent, folder, "graph.db")
                build_database(fixtures.snapshot(), db)
                graph = Graph(db, readonly=True)
                try:
                    self.assertEqual(graph.count("tool"), 19)
                    with self.assertRaises(sqlite3.OperationalError):
                        graph.add_node("tool", "written")
                finally:
                    graph.close()
                self.assertEqual(os.listdir(parent), [folder])  # no file named after a cut-off path
                self.assertEqual(os.listdir(os.path.join(parent, folder)), ["graph.db"])

    def test_a_missing_graph_is_never_created(self):
        folder = self.path("C#Game")
        os.makedirs(folder)
        with self.assertRaises(sqlite3.OperationalError):
            Graph(os.path.join(folder, "graph.db"), readonly=True).close()  # close() only if it wrongly opened
        self.assertEqual(os.listdir(folder), [])
        self.assertEqual(sorted(os.listdir(self.dir)), ["C#Game"])


class BuildDatabaseTests(TempDirCase):
    def temp_files(self) -> list[str]:
        return [name for name in os.listdir(self.dir) if name.startswith("graph-")]

    def test_a_failed_build_keeps_the_old_graph_and_leaves_no_temp_file(self):
        target = self.path("graph.db")
        build_database(fixtures.snapshot(), target)
        with open(target, "rb") as handle:
            before = handle.read()
        broken = fixtures.snapshot()
        broken["skills"] = {"/Skills/Broken": 5}  # not text: indexing the skill fails
        with self.assertRaises(Exception):
            build_database(broken, target)
        self.assertEqual(self.temp_files(), [])
        with open(target, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_a_swap_that_fails_removes_the_temp_file(self):
        target = self.path("graph.db")
        with mock.patch("ucli.graph.build.replace_file", side_effect=PermissionError("held open")):
            with self.assertRaises(PermissionError):
                build_database(fixtures.snapshot(), target)
        self.assertEqual(self.temp_files(), [])
        self.assertFalse(os.path.exists(target))

    def test_the_swap_waits_for_a_reader_that_holds_the_old_graph(self):
        target = self.path("graph.db")
        build_database(fixtures.snapshot(), target)
        reader = open(target, "rb")  # noqa: SIM115 - Windows refuses to replace a file that is open
        self.addCleanup(reader.close)
        timer = threading.Timer(0.4, reader.close)
        self.addCleanup(timer.cancel)
        timer.start()
        build_database(fixtures.snapshot(), target)
        self.assertEqual(self.temp_files(), [])
        with Graph(target, readonly=True) as graph:
            self.assertEqual(graph.count("tool"), 19)

    def test_replace_retries_then_explains(self):
        calls = []

        def flaky(source: str, target: str) -> None:
            calls.append(target)
            if len(calls) < 3:
                raise PermissionError(13, "in use")

        with mock.patch("ucli.graph.build.os.replace", side_effect=flaky):
            build.replace_file("a.db", "b.db", attempts=5, delay=0)
        self.assertEqual(len(calls), 3)
        with mock.patch("ucli.graph.build.os.replace", side_effect=PermissionError(13, "in use")):
            with self.assertRaises(PermissionError) as caught:
                build.replace_file("a.db", "b.db", attempts=2, delay=0)
        self.assertIn("another program has it open", str(caught.exception))

    def exported(self, project: str) -> str:
        """A snapshot where a headless export leaves it."""
        return write(os.path.join(os.path.dirname(project), "Saved", "UnrealCLI", "snapshot.json"), json.dumps(fixtures.snapshot()))

    def test_index_keeps_the_exported_snapshot_until_the_graph_is_built(self):
        project = self.make_project()
        snapshot_path = self.exported(project)
        with mock.patch.object(headless, "export_snapshot", return_value=snapshot_path):
            with mock.patch("ucli.graph.build.replace_file", side_effect=PermissionError("graph.db is open in another program")):
                with self.assertRaises(SystemExit) as caught:
                    run_cli("index", "--project", project)
            self.assertIn("ucli index --snapshot", str(caught.exception.code))
            self.assertTrue(os.path.isfile(snapshot_path))
            run_cli("index", "--project", project)  # the swap works now
        self.assertFalse(os.path.exists(snapshot_path))
        self.assertTrue(os.path.isfile(self.path("Game", "Saved", "UnrealCLI", "graph.db")))

    def test_index_project_writes_where_ucli_db_says(self):
        project = self.make_project()
        os.environ["UCLI_DB"] = self.path("elsewhere", "graph.db")
        with mock.patch.object(headless, "export_snapshot", return_value=self.exported(project)):
            run_cli("index", "--project", project)
        self.assertTrue(os.path.isfile(self.path("elsewhere", "graph.db")))
        self.assertFalse(os.path.exists(self.path("Game", "Saved", "UnrealCLI", "graph.db")))


# -- the prompt hook -----------------------------------------------------------------------


class HookProcessTests(TempDirCase):
    """``ucli hook`` run the way Claude Code runs it: a child process with the event on a pipe."""

    def setUp(self):
        super().setUp()
        data = fixtures.snapshot()
        data["assets"].append({"package": "/Game/Paints/PT_Ros\u00e9", "name": "PT_Ros\u00e9", "class": "Paint", "deps": [], "tags": {}})
        self.db = self.path("graph.db")
        build_database(data, self.db)

    def run_child(self, event_data, *args: str, env=None, code: str | None = None, site: str | None = None) -> subprocess.CompletedProcess:
        command = [sys.executable, "-B", "-s"] + (["-c", code] if code else ["-m", "ucli", "hook", *args])
        payload = event_data if isinstance(event_data, bytes) else json.dumps(event_data, ensure_ascii=False).encode("utf-8")
        return subprocess.run(command, input=payload, capture_output=True, env=env or child_env(**({"PYTHONPATH": site} if site else {})), cwd=self.dir, timeout=60)

    def test_the_event_is_read_as_utf8_whatever_the_code_page(self):
        prompt = "tint \u201cPT_Ros\u00e9\u201d and T_Rock_D\u2019s\u00a0base"
        echo = "import sys\nfrom ucli import hook\nhook.context_for_prompt = lambda prompt, *args, **kwargs: prompt\nhook.run_hook(sys.stdin, sys.stdout)\n"
        # What Windows gives a piped stdin (the ANSI code page, surrogateescape), and a strict code page.
        for encoding in ("cp1252:surrogateescape", "cp1252:strict"):
            with self.subTest(encoding=encoding):
                done = self.run_child({"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": self.dir}, env=child_env(PYTHONIOENCODING=encoding), code=echo)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"], prompt)

    def test_a_curly_quoted_name_is_grounded_from_a_piped_prompt(self):
        prompt = "set the gloss on \u201cPT_Red\u201d to 0.8"
        os.environ["UCLI_DB"] = self.db
        expected = hook.context_for_prompt(prompt, self.dir, "")  # in process: no code page involved
        self.assertIn(RED_LINE, expected)
        done = self.run_child({"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": self.dir}, env=child_env(PYTHONIOENCODING="cp1252", UCLI_DB=self.db))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"], expected)

    def test_the_latency_benchmark_times_runs_that_print_a_pack(self):
        # With one session id for every sample the hook found everything already sent and
        # returned early: the benchmark timed a hook that printed nothing.
        from ucli.bench.routing import hook_latency

        before = set(os.listdir(tempfile.gettempdir()))
        timed = hook_latency(self.db, 3, prompt=GLOSS_RED)
        self.assertEqual((timed["samples"], timed["packs_emitted"]), (3, 3))
        self.assertGreater(timed["p50"], 0)
        self.assertEqual([name for name in set(os.listdir(tempfile.gettempdir())) - before if name.startswith("ucli_bench_hook_")], [])
        self.assertEqual(hook_latency(self.db, 0), {})

    def test_hook_takes_db_and_ignores_what_it_does_not_know(self):
        done = self.run_child({"hook_event_name": "UserPromptSubmit", "prompt": GLOSS_RED, "cwd": self.dir}, "--db", self.db, "--verbose", "extra")
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertIn(RED_LINE, json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_hook_exits_zero_and_prints_nothing_on_bad_arguments_or_input(self):
        cases = [(["--db"], b"not json"), (["--db=" + self.path("missing.db")], b"{}"), (["--help"], b""), (["-x", "--db", self.db], b"\xff\xfe{")]
        for args, payload in cases:
            with self.subTest(args=args):
                done = self.run_child(payload, *args)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))

    def test_hook_exits_zero_and_prints_nothing_when_the_package_is_broken(self):
        site = installed_copy(self.path("site"))
        for broken in ("router.py", "cli.py"):
            with self.subTest(broken=broken):
                target = os.path.join(site, "ucli", broken)
                original = read(target)
                write(target, "this is not Python (\n")
                try:
                    done = self.run_child({"prompt": GLOSS_RED, "cwd": self.dir}, site=site)
                finally:
                    write(target, original)
                self.assertEqual((done.returncode, done.stdout), (0, b""), done.stderr)


class HookCommandTests(TempDirCase):
    def call(self, argv: list[str], stdin: str | io.StringIO) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        stream = io.StringIO(stdin) if isinstance(stdin, str) else stdin
        with mock.patch.object(sys, "stdin", stream), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_at_a_terminal_it_explains_instead_of_waiting(self):
        class Terminal(io.StringIO):
            def isatty(self) -> bool:
                return True

        code, out, err = self.call(["hook", "--help"], Terminal(""))
        self.assertEqual((code, out), (0, ""))
        self.assertIn("UserPromptSubmit", err)
        self.assertIn("ucli setup --project", err)  # setup registers it; no hand-written entry to double it
        self.assertIn(paths.DOCS_URL + "claude-code-hook.md", err)

    def test_arguments_never_make_the_hook_exit_nonzero(self):
        for argv in (["hook", "--db"], ["hook", "--nonsense", "1"], ["hook", "-k", "3", "--json"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.call(argv, "not json"), (0, "", ""))

    def test_an_import_failure_is_kept_quiet(self):
        with mock.patch.dict(sys.modules, {"ucli.hook": None}):
            self.assertEqual(self.call(["hook"], json.dumps({"prompt": GLOSS_RED})), (0, "", ""))


class HookSessionTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.db = self.path("graph.db")
        build_database(fixtures.snapshot(), self.db)
        os.environ["UCLI_DB"] = self.db
        self.session = f"infra-{os.getpid()}-{id(self)}"
        self.addCleanup(self.forget)

    def forget(self) -> None:
        with contextlib.suppress(OSError):
            os.remove(hook._state_path(self.session))

    def ask(self, prompt: str, session: str | None = None) -> str:
        return hook.context_for_prompt(prompt, self.dir, self.session if session is None else session)

    def route(self, prompt: str):
        with Graph(self.db, readonly=True) as graph:
            return Router(graph).route(prompt, build_pack=False)

    def seed(self, sent: list[str]) -> None:
        hook._save_state(self.session, {"sent": sent, "facts": [], "chars": 0})

    def test_a_session_repeats_nothing_and_drops_nothing_new(self):
        self.assertIn(RED_LINE, self.ask(GLOSS_RED))
        self.assertEqual(self.ask("set the gloss on PT_Red to 0.5"), "")  # same tools, same asset
        self.assertIn("PT_Blue = /Game/Paints/PT_Blue.PT_Blue", self.ask("set the gloss on PT_Blue to 0.8"))

    def test_a_pack_the_budget_trimmed_is_not_sent_again(self):
        # The budget can drop candidates from a pack. Only the tools a pack shows are in the
        # conversation, so they are what "already sent" has to be judged by: judged by the
        # candidates, such a pack came back whole on every repeat of the prompt.
        real = hook.build_pack

        def tight(graph, result, budget, counter, **options):
            return real(graph, result, 150, counter, **options)  # a budget only the first tools fit

        with mock.patch.object(hook, "build_pack", tight):
            first = self.ask(GLOSS_RED)
            self.assertIn(RED_LINE, first)
            with Graph(self.db, readonly=True) as graph:
                router = Router(graph)
                candidates = router.route(GLOSS_RED, build_pack=False)
                _text, shown = real(graph, candidates, 150, router.counter)
            self.assertLess(len(shown), len(candidates.tools), "the fixture pack is meant to lose tools to this budget")
            self.assertEqual(self.ask(GLOSS_RED), "")
            self.assertEqual(self.ask("set the gloss on PT_Red to 0.5"), "")

    def test_when_every_tool_was_sent_a_new_asset_still_is(self):
        prompt = "set the gloss on PT_Blue to 0.8"
        full = self.ask(prompt, session="")
        self.seed([tool.name for tool in self.route(prompt).tools])
        text = self.ask(prompt)
        self.assertIn("PT_Blue = /Game/Paints/PT_Blue.PT_Blue", text)
        self.assertIn('"refPath": "/Game/Paints/PT_Blue.PT_Blue"', text)  # the example call names it too
        self.assertIn("listed earlier in this session", text)
        self.assertLess(len(text), len(full))  # the other signatures are not repeated
        self.assertEqual(self.ask(prompt), "")  # and once that is sent, nothing is new

    def test_when_every_tool_was_sent_a_risk_note_still_is(self):
        prompt = "delete every paint asset"
        result = self.route(prompt)
        self.assertEqual(result.decision.risk, "high", "the fixture request is meant to read as destructive")
        self.seed([tool.name for tool in result.tools])
        self.assertIn(RISK_NOTE, self.ask(prompt))

    def test_graph_answers_are_always_added(self):
        self.ask(GLOSS_RED)
        for _ in range(2):
            self.assertIn("referenced by 2 assets", self.ask("what uses TX_Grain?"))

    def test_the_session_cap_still_holds(self):
        hook._save_state(self.session, {"sent": [], "facts": [], "chars": hook.SESSION_CHAR_CAP - 100})
        self.assertEqual(self.ask(GLOSS_RED), "")

    def test_a_pack_over_the_hook_cap_is_not_sent_at_all(self):
        with mock.patch.object(hook, "build_pack", return_value=("x" * (HOOK_MAX_CHARS + 1), [])):
            self.assertEqual(self.ask(GLOSS_RED), "")
        with mock.patch.object(hook, "build_pack", return_value=("x" * HOOK_MAX_CHARS, [])):
            self.assertEqual(len(self.ask(GLOSS_RED)), HOOK_MAX_CHARS)

    def test_wide_schemas_never_push_the_hook_past_its_cap(self):
        data = fixtures.snapshot()
        paint = next(toolset for toolset in data["toolsets"] if toolset["name"] == "demo.PaintTools")
        for tool in paint["tools"]:
            for index in range(70):
                tool["inputSchema"]["properties"][f"extraNumericSetting{index:02d}"] = {"type": "number", "description": "An invented setting that only makes the schema wide."}
        os.environ["UCLI_DB"] = self.path("wide.db")
        build_database(data, os.environ["UCLI_DB"])
        for prompt in (GLOSS_RED, "delete every paint in the project and remove PT_Red"):
            with self.subTest(prompt=prompt):
                self.assertLessEqual(len(self.ask(prompt, session="")), HOOK_MAX_CHARS)


class HookStateTests(TempDirCase):
    def test_private_means_a_real_folder_of_this_user_closed_to_others(self):
        def info(mode: int, uid: int = 1000) -> os.stat_result:
            return os.stat_result((mode, 0, 0, 0, uid, 0, 0, 0, 0, 0))

        self.assertTrue(hook._is_private(info(stat.S_IFDIR | 0o700), 1000))
        self.assertFalse(hook._is_private(info(stat.S_IFDIR | 0o700, uid=1001), 1000))  # another account's
        self.assertFalse(hook._is_private(info(stat.S_IFDIR | 0o755), 1000))  # others can read it
        self.assertFalse(hook._is_private(info(stat.S_IFDIR | 0o770), 1000))  # the group can write it
        self.assertFalse(hook._is_private(info(stat.S_IFLNK | 0o700), 1000))  # a link planted in its place

    def test_a_state_that_cannot_be_saved_does_not_cost_the_pack(self):
        os.environ["UCLI_DB"] = self.path("graph.db")
        build_database(fixtures.snapshot(), os.environ["UCLI_DB"])
        blocker = write(self.path("not-a-folder"), "a file where the state folder should be")
        with mock.patch.object(hook, "_state_dir", return_value=blocker):
            self.assertIn(RED_LINE, hook.context_for_prompt(GLOSS_RED, self.dir, "a-session"))

    @unittest.skipIf(os.name == "nt", "Windows keeps the state in the per-user %TEMP%")
    def test_state_lives_in_a_private_folder_of_this_user(self):
        os.environ["XDG_CACHE_HOME"] = self.path("cache")
        directory = hook._state_dir()
        self.assertTrue(directory.startswith(self.path("cache")), directory)
        hook._save_state("s1", {"sent": [], "facts": [], "chars": 1})
        info = os.lstat(directory)
        self.assertEqual((stat.S_IMODE(info.st_mode), info.st_uid), (0o700, os.getuid()))
        os.chmod(directory, 0o777)  # opened up by someone's umask: closed again on the next save
        hook._save_state("s1", {"sent": [], "facts": [], "chars": 2})
        self.assertEqual(stat.S_IMODE(os.lstat(directory).st_mode), 0o700)
        self.assertEqual(hook._load_state("s1")["chars"], 2)

    @unittest.skipIf(os.name == "nt", "Windows keeps the state in the per-user %TEMP%")
    def test_a_folder_owned_by_another_account_is_not_used(self):
        os.environ["XDG_CACHE_HOME"] = self.path("cache")
        hook._save_state("s1", {"sent": ["x"], "facts": [], "chars": 5})
        with mock.patch.object(hook.os, "getuid", return_value=os.getuid() + 1):
            self.assertEqual(hook._load_state("s1"), hook._new_state())
            with self.assertRaises(OSError):
                hook._save_state("s1", {"sent": [], "facts": [], "chars": 0})


# -- the MCP client ----------------------------------------------------------------------


class McpCase(unittest.TestCase):
    STREAM_HEAD = http_reply("200 OK", content_type="text/event-stream", length=False)
    PROGRESS = event({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}})
    ANSWER = {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}

    def serve(self, *args, **kwargs) -> ScriptedServer:
        server = ScriptedServer(*args, **kwargs)
        self.addCleanup(server.close)
        return server


class McpSafetyTests(McpCase):
    def test_system_proxies_are_never_used(self):
        proxy = self.serve(http_reply("502 Bad Gateway", b"proxy"))
        editor = FakeUnreal()
        self.addCleanup(editor.close)
        # A fresh process, because proxy settings are read from its environment once.
        env = {key: value for key, value in child_env().items() if key.upper() != "NO_PROXY"}
        env.update({name: f"http://127.0.0.1:{proxy.port}" for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")})
        code = "import sys\nfrom ucli.mcp.client import McpClient\nwith McpClient(sys.argv[1], timeout=5) as client:\n    print(client.server_info['name'])\n"
        done = subprocess.run([sys.executable, "-B", "-s", "-c", code, editor.url], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(done.stdout.strip(), "unreal-mcp", done.stderr)
        self.assertEqual(proxy.requests, [])

    def test_redirects_are_not_followed(self):
        elsewhere = self.serve(http_reply("200 OK", json.dumps(self.ANSWER).encode()))
        redirecting = self.serve(http_reply("302 Found", headers=(f"Location: {elsewhere.url}",)))
        client = McpClient(redirecting.url, timeout=5)
        client.session_id = "secret-session"
        with self.assertRaises(McpError) as caught:
            client.request("tools/list")
        client.session_id = None  # nothing to close on the server
        self.assertIn("302", str(caught.exception))
        self.assertEqual(elsewhere.requests, [])  # neither the request nor the session header went there

    def test_a_json_reply_must_answer_the_request_sent(self):
        wrong = self.serve(http_reply("200 OK", json.dumps({"jsonrpc": "2.0", "id": 999, "result": {"tools": []}}).encode()))
        with self.assertRaises(McpError) as caught:
            McpClient(wrong.url, timeout=5).request("tools/list")
        self.assertIn("999", str(caught.exception))

    def test_only_this_machine_unless_allowed(self):
        for url in ("http://example.com/mcp", "http://10.1.2.3:8000/mcp", "https://192.168.1.20/mcp", "file:///etc/passwd", "ftp://127.0.0.1/mcp", "http://127.0.0.1:port/mcp", "mcp"):
            with self.subTest(url=url):
                with self.assertRaises(McpError):
                    McpClient(url)
        for url in ("http://127.0.0.1:8000/mcp", "http://localhost:8000/mcp", "http://[::1]:8000/mcp", "http://127.0.0.2:9/mcp"):
            McpClient(url)  # constructing one contacts nothing
        McpClient("http://10.1.2.3:8000/mcp", allow_remote=True)
        started = time.monotonic()
        with self.assertRaises(McpError):
            wait_for_tools("http://example.com/mcp", seconds=60)
        with self.assertRaises(McpError):
            snapshot.from_mcp("http://example.com/mcp")
        self.assertLess(time.monotonic() - started, 5)  # refused at once, not after a wait


class McpStreamTests(McpCase):
    def test_the_answer_returns_while_the_stream_stays_open(self):
        server = self.serve(self.STREAM_HEAD + self.PROGRESS + event(self.ANSWER), trickle=b": keep-alive\n\n", seconds=10)
        started = time.monotonic()
        self.assertEqual(McpClient(server.url, timeout=20).request("tools/call"), {"ok": True})
        self.assertLess(time.monotonic() - started, 5)

    def test_a_stream_that_never_answers_ends_at_the_deadline(self):
        server = self.serve(self.STREAM_HEAD + self.PROGRESS, trickle=b": keep-alive\n\n", seconds=10)
        started = time.monotonic()
        with self.assertRaises(McpError) as caught:
            McpClient(server.url, timeout=1).request("tools/call")
        self.assertLess(time.monotonic() - started, 4)
        self.assertIn("within 1 s", str(caught.exception))

    def test_an_event_may_span_several_data_lines(self):
        text = json.dumps(self.ANSWER)
        cut = text.index('"id"')
        server = self.serve(self.STREAM_HEAD + b"data: " + text[:cut].encode() + b"\ndata: " + text[cut:].encode() + b"\n\n")
        self.assertEqual(McpClient(server.url, timeout=5).request("tools/call"), {"ok": True})

    def test_a_server_request_that_reuses_the_id_is_not_the_answer(self):
        server_request = event({"jsonrpc": "2.0", "id": 1, "method": "sampling/createMessage", "params": {}})
        server = self.serve(self.STREAM_HEAD + server_request + event(self.ANSWER))
        self.assertEqual(McpClient(server.url, timeout=5).request("tools/call"), {"ok": True})

    def test_malformed_replies_are_mcp_errors(self):
        cases = {
            "html": http_reply("200 OK", b"<html><body>a dev server</body></html>", content_type="text/html"),
            "not http": b"garbage\r\n\r\n",
            "cut short": b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n" + json.dumps(self.ANSWER).encode(),
            "empty": http_reply("200 OK", b""),
            "a list": http_reply("200 OK", b"[]"),
            "result not an object": http_reply("200 OK", json.dumps({"jsonrpc": "2.0", "id": 1, "result": [1, 2]}).encode()),
        }
        for name, reply in cases.items():
            with self.subTest(name):
                server = self.serve(reply)
                with self.assertRaises(McpError):
                    McpClient(server.url, timeout=5).request("tools/list")

    def test_waiting_on_a_server_that_is_not_mcp_ends_in_an_mcp_error(self):
        server = self.serve(http_reply("200 OK", b"<html></html>", content_type="text/html"))
        with self.assertRaises(McpError):
            wait_for_tools(server.url, seconds=1)


# -- finding the project, the plugin and the editor ------------------------------------


class PathTests(TempDirCase):
    def test_project_folders_with_pattern_characters_are_found(self):
        names = ["Game [Test]", "Game [1]"] + ([] if os.name == "nt" else ["Game*", "Game?"])
        for name in names:
            with self.subTest(name=name):
                folder = self.path(name)
                uproject = self.make_project("Game", folder)
                inner = os.path.join(folder, "Content", "Maps")
                os.makedirs(inner)
                self.assertEqual(paths.find_project_dir(inner), folder)
                self.assertEqual(paths.find_project_file(inner), uproject)
                self.assertEqual(paths.default_db_path(start=inner), os.path.join(folder, "Saved", "UnrealCLI", "graph.db"))

    def test_the_plugin_is_found_from_a_checkout(self):
        folder = paths.plugin_dir()
        self.assertTrue(os.path.isfile(os.path.join(folder, "UnrealCLI.uplugin")))
        self.assertEqual(paths.plugin_python_dir(folder), PYTHON_ROOT)
        self.assertEqual(paths.plugin_dir(folder), folder)

    def test_a_package_without_its_plugin_raises_instead_of_guessing(self):
        site = installed_copy(self.path("site"))
        with mock.patch.object(paths, "_PACKAGE_DIR", os.path.join(site, "ucli")):
            with self.assertRaises(paths.PluginNotFound) as caught:
                paths.plugin_dir()
        self.assertIn("--plugin-dir", str(caught.exception))
        with self.assertRaises(paths.PluginNotFound):
            paths.plugin_dir(site)  # not a plugin folder


class RegularInstallTests(TempDirCase):
    def run_installed(self, site: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", "-s", "-m", "ucli", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=child_env(PYTHONPATH=site), cwd=self.dir, timeout=120,
        )

    def test_index_and_sandbox_fail_clearly_without_the_plugin(self):
        site = installed_copy(self.path("site"))
        out = self.path("Sandbox")
        commands = (["index", "--project", self.make_project(), "--engine", self.path("no-engine")], ["sandbox", "--engine", self.fake_engine(), "--out", out])
        for args in commands:
            with self.subTest(command=args[0]):
                done = self.run_installed(site, *args)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("--plugin-dir", done.stderr)
                self.assertIn("pip install -e", done.stderr)
                self.assertNotIn("Traceback", done.stderr)
        self.assertFalse(os.path.exists(out))

    def test_routing_and_an_explicit_plugin_dir_work_from_a_regular_install(self):
        site = installed_copy(self.path("site"))
        db = self.path("graph.db")
        build_database(fixtures.snapshot(), db)
        routed = self.run_installed(site, "route", "--db", db, GLOSS_RED)
        self.assertEqual(routed.returncode, 0, routed.stderr)
        self.assertIn(RED_LINE, routed.stdout)
        made = self.run_installed(site, "sandbox", "--engine", self.fake_engine(), "--out", self.path("Sandbox"), "--plugin-dir", paths.plugin_dir())
        self.assertEqual(made.returncode, 0, made.stderr)
        project = json.loads(read(self.path("Sandbox", "Sandbox.uproject")))
        self.assertEqual(project["AdditionalPluginDirectories"], [os.path.dirname(paths.plugin_dir()).replace("\\", "/")])


class SandboxTests(TempDirCase):
    def test_a_checkout_points_the_sandbox_at_its_own_plugin(self):
        root = self.fake_engine()
        run_cli("sandbox", "--engine", root, "--out", self.path("Sandbox"))
        project = json.loads(read(self.path("Sandbox", "Sandbox.uproject")))
        self.assertEqual(project["AdditionalPluginDirectories"], [os.path.dirname(paths.plugin_dir()).replace("\\", "/")])
        self.assertIn({"Name": "UnrealCLI", "Enabled": True}, project["Plugins"])

    def test_a_wrong_plugin_dir_is_refused_before_anything_is_created(self):
        with self.assertRaises(SystemExit):
            run_cli("sandbox", "--engine", self.fake_engine(), "--out", self.path("Sandbox"), "--plugin-dir", self.path("nowhere"))
        self.assertFalse(os.path.exists(self.path("Sandbox")))


class EditorDiscoveryTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.game = self.make_project("Game")
        self.other = self.make_project("Other")

    def test_the_editor_of_this_project_wins_over_a_newer_one(self):
        self.register_editor(self.game, 8001, "2026-11-28T10:00:00Z")
        self.register_editor(self.other, 8002, "2026-11-28T11:00:00Z")
        self.assertEqual(engine.default_mcp_url(self.game), "http://127.0.0.1:8001/mcp")
        self.assertEqual(engine.default_mcp_url(), "http://127.0.0.1:8002/mcp")  # no project known: the newest

    def test_an_explicit_url_wins_over_discovery(self):
        self.register_editor(self.game, 8001)
        os.environ["UCLI_MCP_URL"] = "http://127.0.0.1:9000/mcp"
        self.assertEqual(engine.default_mcp_url(self.game), "http://127.0.0.1:9000/mcp")
        self.assertEqual(engine.default_mcp_url(), "http://127.0.0.1:9000/mcp")

    def test_another_projects_editor_is_never_read_for_this_one(self):
        record = self.register_editor(self.other, 8002)
        with self.assertRaises(engine.EditorNotRunning):
            engine.default_mcp_url(self.game)
        os.remove(record)
        self.assertEqual(engine.default_mcp_url(self.game), DEFAULT_URL)  # no editor registered at all

    def test_project_paths_and_names_are_matched_carefully(self):
        self.assertTrue(engine.same_project("C:/Work/Game/Game.uproject", "c:\\work\\game\\Game.uproject"))
        self.assertTrue(engine.same_project("C:/Work/Game", "C:/Work/Game/Game.uproject"))
        self.assertTrue(engine.same_project("Game", "C:/Work/Game/Game.uproject"))
        self.assertFalse(engine.same_project("D:/Copy/Game/Game.uproject", "C:/Work/Game/Game.uproject"))  # another checkout
        self.assertFalse(engine.same_project("", "C:/Work/Game/Game.uproject"))

    def test_index_mcp_reads_the_editor_of_the_enclosing_project(self):
        self.register_editor(self.game, 8001, "2026-11-28T10:00:00Z")
        self.register_editor(self.other, 8002, "2026-11-28T11:00:00Z")
        seen = []

        def from_mcp(url: str, timeout: float = 120.0, allow_remote: bool = False) -> dict:
            seen.append(url)
            return fixtures.snapshot()

        with mock.patch.object(snapshot, "from_mcp", side_effect=from_mcp):
            run_cli("index", "--mcp", "--project", self.game, "--db", self.path("a.db"))
            with working_directory(os.path.dirname(self.game)):
                run_cli("index", "--mcp", "--db", self.path("b.db"))
            run_cli("index", "--mcp", "http://127.0.0.1:9999/mcp", "--db", self.path("c.db"))
        self.assertEqual(seen, ["http://127.0.0.1:8001/mcp", "http://127.0.0.1:8001/mcp", "http://127.0.0.1:9999/mcp"])


# -- the headless export -----------------------------------------------------------------


class HeadlessExportTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.engine = self.path("UE")
        self.uproject = self.make_project()
        self.project = os.path.dirname(self.uproject)
        self.settings = os.path.join(self.project, "Saved", "Config", "WindowsEditor", "EditorPerProjectUserSettings.ini")

    def fake_editor(self, during=None):
        """Stands in for the editor process: records the launch, then does what an export does."""
        calls = []

        def run(command, **kwargs):
            self.assertEqual(command[0], engine.editor_cmd(self.engine))  # never a real editor
            calls.append((command, kwargs))
            if during:
                during(command, kwargs)
            out = kwargs["env"]["UCLI_SNAPSHOT"]
            write(out, json.dumps(fixtures.snapshot()))
            write(out + ".status", "ok " + out)
            return subprocess.CompletedProcess(command, 0)

        return calls, run

    def export(self, run, **kwargs) -> str:
        with mock.patch.object(headless.subprocess, "run", side_effect=run), mock.patch.object(headless, "find_engine_root", return_value=self.engine):
            return headless.export_snapshot(self.uproject, **kwargs)

    def test_settings_are_put_back_and_the_ones_the_run_made_are_removed(self):
        write(self.settings, "[Mine]\nKeep=1\n")
        created = os.path.join(self.project, "Saved", "Config", "LinuxEditor", "EditorPerProjectUserSettings.ini")

        def during(_command, _kwargs):
            write(self.settings, "[Headless]\nRewritten=1\n")
            write(created, "[Headless]\nNew=1\n")

        _calls, run = self.fake_editor(during)
        self.assertTrue(os.path.isfile(self.export(run)))
        self.assertEqual(read(self.settings), "[Mine]\nKeep=1\n")
        self.assertFalse(os.path.exists(created))

    def test_settings_that_cannot_be_put_back_are_reported_with_a_copy(self):
        write(self.settings, "[Mine]\nKeep=1\n")

        def during(_command, _kwargs):
            os.remove(self.settings)
            os.makedirs(self.settings)  # something now stands where the file was

        _calls, run = self.fake_editor(during)
        with self.assertRaises(headless.SettingsRestoreError) as caught:
            self.export(run)
        self.assertTrue(os.path.isfile(caught.exception.snapshot_path))
        self.assertIn(self.settings, str(caught.exception))
        self.assertEqual(read(self.settings + ".before-ucli"), "[Mine]\nKeep=1\n")

    def test_refuses_while_an_editor_has_the_project_open(self):
        self.register_editor(self.uproject, 8123)
        calls, run = self.fake_editor()
        with self.assertRaises(headless.HeadlessRunError) as caught:
            self.export(run)
        self.assertIn("--force", str(caught.exception))
        self.assertEqual(calls, [])
        self.export(run, force=True)
        self.assertEqual(len(calls), 1)

    def test_the_editor_gets_no_splash_no_pause_no_stdin_and_the_plugin_python(self):
        calls, run = self.fake_editor()
        self.export(run)
        command, kwargs = calls[0]
        for flag in ("-AgentMode", "-nullrhi", "-unattended", "-nosplash", "-nopause", headless.CRASH_REPORTER_OFF):
            self.assertIn(flag, command)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"]["UCLI_PYTHON_ROOT"], PYTHON_ROOT)

    def test_a_regular_install_is_refused_before_anything_runs(self):
        site = installed_copy(self.path("site"))
        calls, run = self.fake_editor()
        with mock.patch.object(paths, "_PACKAGE_DIR", os.path.join(site, "ucli")):
            with self.assertRaises(headless.HeadlessRunError) as caught:
                self.export(run)
        self.assertIn("--plugin-dir", str(caught.exception))
        self.assertEqual(calls, [])

    def test_a_plugin_path_with_a_space_reaches_the_editor_without_one(self):
        plugin = self.path("Plug In", "UnrealCLI")
        write(os.path.join(plugin, "UnrealCLI.uplugin"), "{}")
        entry = os.path.join(plugin, "Content", "Python", "ucli", "ue", "export_entry.py")
        write(entry, read(os.path.join(PYTHON_ROOT, "ucli", "ue", "export_entry.py")))
        seen = {}

        def during(command, kwargs):
            script = next(arg.split("=", 1)[1] for arg in command if arg.startswith("-ExecutePythonScript="))
            seen.update(script=script, content=read(script), root=kwargs["env"]["UCLI_PYTHON_ROOT"])

        _calls, run = self.fake_editor(during)
        self.export(run, plugin=plugin)
        self.assertNotIn(" ", seen["script"])
        self.assertEqual(seen["content"], read(entry))
        self.assertEqual(seen["root"], os.path.join(plugin, "Content", "Python"))
        if os.path.basename(os.path.dirname(seen["script"])).startswith("ucli_entry_"):
            self.assertFalse(os.path.exists(seen["script"]))  # a temporary copy is removed afterward


class SpaceFreePathTests(TempDirCase):
    def test_a_path_without_a_space_is_used_as_it_is(self):
        with headless.space_free_path("C:/NoSpace/export_entry.py", short_name=lambda path: self.fail("not needed")) as path:
            self.assertEqual(path, "C:/NoSpace/export_entry.py")

    def test_the_folders_short_name_is_used_and_the_file_keeps_its_own_name(self):
        if " " in self.dir:
            self.skipTest("the temporary folder itself has a space")
        # Seen on UE 5.9: given ...\EXPORT~1.PY the editor ran the path as Python code,
        # because the value no longer ended in ".py". Only the folder may be shortened.
        script = write(self.path("WITHSP~1", "export_entry.py"), "x")
        asked = []

        def short_name(path):
            asked.append(path)
            return self.path("WITHSP~1")

        with headless.space_free_path(os.path.join("C:/With Space", "export_entry.py"), short_name=short_name) as path:
            self.assertEqual(path, script)
            self.assertTrue(path.endswith("export_entry.py"))
        self.assertEqual(asked, ["C:/With Space"])  # the folder, not the file

    def test_otherwise_a_copy_in_a_space_free_folder_is_used_and_removed(self):
        if " " in self.dir:
            self.skipTest("the temporary folder itself has a space")
        original = write(self.path("With Space", "export_entry.py"), "print('entry')\n")
        folder = self.path("tmp")
        os.makedirs(folder)
        with headless.space_free_path(original, short_name=lambda path: None, folders=[self.path("With Space"), folder]) as path:
            self.assertTrue(path.startswith(folder))
            self.assertEqual((os.path.basename(path), read(path)), ("export_entry.py", "print('entry')\n"))
        self.assertFalse(os.path.exists(path))
        self.assertEqual(os.listdir(folder), [])

    def test_a_copy_of_a_file_whose_own_name_has_a_space_gets_a_name_without_one(self):
        if " " in self.dir:
            self.skipTest("the temporary folder itself has a space")
        original = write(self.path("plain", "export entry.py"), "print('entry')\n")
        folder = self.path("tmp")
        os.makedirs(folder)
        with headless.space_free_path(original, short_name=lambda path: self.fail("a folder's short name cannot help here"), folders=[folder]) as path:
            self.assertNotIn(" ", path)
            self.assertEqual((os.path.basename(path), read(path)), ("export_entry.py", "print('entry')\n"))
        self.assertEqual(os.listdir(folder), [])

    def test_no_space_free_folder_is_a_clear_error(self):
        original = write(self.path("With Space", "export_entry.py"), "x")
        with self.assertRaises(headless.HeadlessRunError):
            with headless.space_free_path(original, short_name=lambda path: None, folders=[self.path("With Space")]):
                pass

    @unittest.skipUnless(os.name == "nt", "8.3 short names are a Windows feature")
    def test_windows_short_names_point_at_the_same_file(self):
        original = write(self.path("With Space", "export_entry.py"), "x")
        short = headless.short_path_name(original)
        if short is not None:
            self.assertTrue(os.path.samefile(short, original))
        with headless.space_free_path(original) as path:  # the folder's short name where the volume has them, else a copy
            self.assertNotIn(" ", path)
            self.assertEqual(os.path.basename(path), "export_entry.py")  # ".py" as written, never ".PY"
            self.assertEqual(read(path), "x")


if __name__ == "__main__":
    unittest.main()
