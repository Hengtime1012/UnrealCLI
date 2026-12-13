"""The first five minutes: ``ucli demo``, ``ucli doctor`` and what a regular install carries.

Nothing here starts Unreal Engine or uses the network. An engine is a folder with an
empty editor file and a version file, a running editor is the in-process fake MCP server,
and "a regular install" is the package laid out the way the wheel lays it out (read from
pyproject.toml), in a temporary folder.
"""

from __future__ import annotations

import contextlib
import glob
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

from tests import fixtures
from tests.fake_mcp import FakeUnreal
from ucli import cli, demo, doctor, hook, paths
from ucli.graph.build import build_database
from ucli.ue import engine

PYTHON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))  # <plugin>/Content/Python
PLUGIN_ROOT = os.path.dirname(os.path.dirname(PYTHON_ROOT))  # plugin/UnrealCLI
REPO = os.path.dirname(os.path.dirname(PLUGIN_ROOT))
GLOSS_RED = "set the gloss on PT_Red to 0.8"


def closed_port_url() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/mcp"


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as done:
            code = done.code if isinstance(done.code, int) else (0 if done.code is None else 1)
            if not isinstance(done.code, int) and done.code is not None:
                err.write(str(done.code))
    return code, out.getvalue(), err.getvalue()


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def pyproject() -> dict:
    with open(os.path.join(REPO, "pyproject.toml"), "rb") as handle:
        return tomllib.load(handle)


def wheel_plugin_files() -> list[str]:
    """The plugin files the wheel carries, by the package-data patterns of pyproject.toml."""
    patterns = pyproject()["tool"]["setuptools"]["package-data"]["ucli._plugin"]
    found = set()
    for pattern in patterns:
        found.update(os.path.relpath(path, PLUGIN_ROOT) for path in glob.glob(os.path.join(PLUGIN_ROOT, pattern), recursive=True) if os.path.isfile(path))
    return sorted(found)


def installed_copy(folder: str, with_plugin: bool = True) -> str:
    """The package as a regular install leaves it in site-packages, plugin files included."""
    site = os.path.join(folder, "site-packages")
    shutil.copytree(os.path.join(PYTHON_ROOT, "ucli"), os.path.join(site, "ucli"), ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if with_plugin:
        for relative in wheel_plugin_files():
            target = os.path.join(site, "ucli", paths.INSTALLED_PLUGIN, relative)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(os.path.join(PLUGIN_ROOT, relative), target)
    return site


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_first_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in list(os.environ):
            if name.startswith("UCLI_"):
                os.environ.pop(name)
        os.environ["LOCALAPPDATA"] = self.path("appdata")  # an empty editor instance registry
        os.environ["UCLI_CACHE_DIR"] = self.path("cache")
        os.environ["UCLI_MCP_URL"] = closed_port_url()  # never an editor that runs on this machine
        os.environ["HOME"] = os.environ["USERPROFILE"] = self.path("home")  # no user-level Claude Code settings

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)


# -- ucli demo ---------------------------------------------------------------------------------


class DemoTests(Case):
    def test_the_demo_and_the_tests_read_one_invented_catalog(self):
        data = demo.load_snapshot()
        self.assertIn("invented", data["about"].lower())
        self.assertEqual(fixtures.toolsets(), data["toolsets"])
        self.assertEqual(fixtures.assets()[:-1], data["assets"])  # the tests add one hostile name
        self.assertEqual((fixtures.CLASS_PARENTS, fixtures.SKILLS), (data["class_parents"], data["skills"]))
        data["toolsets"].clear()
        self.assertTrue(demo.load_snapshot()["toolsets"])  # every call gets its own copy

    def test_three_examples_each_under_a_screen_and_no_files_left(self):
        temp = self.path("tmp")
        os.makedirs(temp)
        with mock.patch.object(tempfile, "tempdir", temp):
            code, out, err = run("demo")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(os.listdir(temp), [])  # the throwaway graph is gone
        self.assertIn("INVENTED", out)
        self.assertIn("nothing in them comes from Unreal Engine", " ".join(out.split()))
        nxt = out[out.index("\nNext"):]
        steps = [nxt.index(command) for command in ("ucli setup --project path/to/Game.uproject --dry-run", "ucli index --project", "ucli doctor --project")]
        self.assertEqual(steps, sorted(steps))  # the order README.md gives: setup, then index, then doctor
        blocks = out.split("\n\n[")
        self.assertEqual(len(blocks), 4)  # the intro and three examples
        for block in blocks[1:]:
            self.assertLessEqual(len(block.split("\n\nNext")[0].splitlines()), 45, block)
        change, question, silent = blocks[1], blocks[2], blocks[3]
        self.assertIn(GLOSS_RED, change)
        self.assertIn("  | [unrealcli]", change)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red (Paint)", change)
        self.assertIn('"refPath": "/Game/Paints/PT_Red.PT_Red"', change)  # the example call is never cut
        self.assertIn("demo.PaintTools.SetFinish", change)
        self.assertIn("referenced by 2 assets directly", question)
        self.assertIn("Indirectly (up to 4 hops)", question)
        self.assertIn("stays silent", silent)
        self.assertIn("nothing ties the request to the Unreal editor", silent)

    def test_the_payload_is_exactly_what_the_hook_adds(self):
        examples, _stats = demo.run_examples([("change", GLOSS_RED)])
        db = self.path("graph.db")
        build_database(demo.load_snapshot(), db)
        self.assertEqual(examples[0].payload, hook.context_for_prompt(GLOSS_RED, self.dir, "", db_path=db))
        self.assertEqual(examples[0].ranked[0]["tool"], "demo.PaintTools.SetFinish")

    def test_your_own_request(self):
        code, out, _err = run("demo", "--request", "add a node to MC_Crane")
        self.assertEqual(code, 0)
        self.assertIn("[1/1] Your request", out)
        self.assertIn("demo.GraphTools", out)
        self.assertIn("MC_Crane = /Game/Machines/MC_Crane.MC_Crane (Machine)", out)
        self.assertNotIn("ucli demo --request", out)  # the next steps do not suggest what was just done
        code, out, _err = run("demo", "--request", "write a haiku about the rain")
        self.assertEqual(code, 0)
        self.assertIn("stays silent", out)
        self.assertEqual(run("demo", "--request", "  ")[0], 1)

    def test_ucli_hook_off_does_not_hide_the_demo_and_is_restored(self):
        os.environ["UCLI_HOOK"] = "off"
        code, out, _err = run("demo", "--request", GLOSS_RED)
        self.assertEqual(code, 0)
        self.assertIn("UCLI_HOOK=off is set", out)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red", out)
        self.assertEqual(os.environ["UCLI_HOOK"], "off")

    def test_json(self):
        code, out, _err = run("demo", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("invented", payload["catalog"])
        self.assertTrue(payload["next"][0].startswith("ucli setup --project"))
        self.assertEqual([example["silent"] for example in payload["examples"]], [False, False, True])
        self.assertEqual(payload["examples"][0]["payload_chars"], len(payload["examples"][0]["payload"]))

    def test_a_long_payload_is_cut_in_the_middle_unless_full(self):
        example = demo.Example("t", "r", "\n".join(f"line {number}" for number in range(60)), 100, {"intent": "mutate", "confidence": 0.9, "route": "pack", "reasons": []})
        cut = [line for line in demo._render(example, 1, 1, full=False) if line.startswith("  | ")]
        self.assertEqual(len(cut), demo.PAYLOAD_LINES)
        self.assertEqual((cut[0], cut[-1]), ("  | line 0", "  | line 59"))  # the head and the example call at the end stay
        self.assertIn(f"  | ... {60 - demo.PAYLOAD_LINES + 1} more lines (ucli demo --full shows all of them) ...", cut)
        whole = [line for line in demo._render(example, 1, 1, full=True) if line.startswith("  | ")]
        self.assertEqual(len(whole), 60)


# -- ucli doctor ---------------------------------------------------------------------------------


class DoctorTests(Case):
    def setUp(self):
        super().setUp()
        self.editor = FakeUnreal()
        self.addCleanup(self.editor.close)
        self.project = self.make_project()
        self.project_dir = os.path.dirname(self.project)
        self.engine = self.make_engine((5, 9, 0))
        os.environ["UCLI_ENGINE"] = self.engine
        os.environ["UCLI_MCP_URL"] = self.editor.url
        self.db = os.path.join(self.project_dir, "Saved", "UnrealCLI", "graph.db")
        data = fixtures.snapshot()
        data["engine_version"] = "5.9.0-test"
        build_database(data, self.db)
        command = f'"{sys.executable}" -m ucli hook'
        write(os.path.join(self.project_dir, ".claude", "settings.json"), json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": command}]}]}}))
        ini = f"[/Script/EngineSettings.GeneralProjectSettings]\nProjectID=1\n\n{doctor.MCP_SETTINGS_SECTION}\nInstructions={doctor.ROUTE_INSTRUCTION}\n"
        write(os.path.join(self.project_dir, "Config", "DefaultGame.ini"), ini)

    def make_project(self, plugins: list | None = None) -> str:
        data = {"FileVersion": 3, "EngineAssociation": "0.0-test", "Plugins": plugins if plugins is not None else [{"Name": "UnrealCLI", "Enabled": True}]}
        return write(self.path("Game", "Game.uproject"), json.dumps(data))

    def make_engine(self, version: tuple[int, int, int]) -> str:
        root = self.path(f"UE_{version[0]}.{version[1]}")
        write(engine.editor_cmd(root), "")
        build = {"MajorVersion": version[0], "MinorVersion": version[1], "PatchVersion": version[2], "Changelist": 1}
        write(os.path.join(root, "Engine", "Build", "Build.version"), json.dumps(build))
        return root

    def checks(self, project: str | None = "", cwd: str | None = None) -> dict[str, doctor.Check]:
        found = doctor.run_checks(project=self.project if project == "" else project, cwd=cwd or self.dir, home=self.path("home"), mcp_timeout=5)
        return {check.id: check for check in found}

    def test_a_healthy_setup_passes_every_check(self):
        code, out, err = run("doctor", "--project", self.project, "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        everything = ("python", "plugin", "project", "engine", "graph", "hook", "editor", "instructions")
        self.assertEqual({check["id"]: check["status"] for check in payload["checks"]}, dict.fromkeys(everything, "ok"))
        self.assertTrue(payload["ok"])
        graph = next(check for check in payload["checks"] if check["id"] == "graph")
        self.assertEqual((graph["data"]["toolsets"], graph["data"]["tools"], graph["data"]["path"]), (5, 19, self.db))
        code, text, _err = run("doctor", "--project", self.project)
        self.assertEqual(code, 0)
        self.assertIn("Everything is in place.", text)
        self.assertIn("unreal-mcp fake answers at", text)

    def test_each_problem_gets_one_fix_line(self):
        os.remove(self.db)
        code, text, _err = run("doctor", "--project", self.project)
        self.assertEqual(code, 1)
        lines = text.splitlines()
        failing = [index for index, line in enumerate(lines) if line.lstrip().startswith("FAIL")]
        self.assertEqual(len(failing), 1)
        self.assertIn("no knowledge graph at", lines[failing[0]])
        self.assertTrue(lines[failing[0] + 1].strip().startswith("fix: build it: ucli index --project"), lines[failing[0] + 1])
        self.assertIn("1 thing to fix", text)

    def test_a_graph_from_another_schema_or_no_graph_at_all_fails(self):
        with contextlib.closing(sqlite3.connect(self.db)) as connection:
            connection.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
            connection.commit()
        check = self.checks()["graph"]
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("schema 1", check.result)
        self.assertIn("rebuild it with ucli index", check.fix)
        write(self.db, "not a database " * 100)
        check = self.checks()["graph"]
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("not a readable knowledge graph", check.result)

    def test_a_graph_built_with_another_engine_is_a_warning(self):
        data = fixtures.snapshot()
        data["engine_version"] = "5.8.1-older"
        build_database(data, self.db)
        check = self.checks()["graph"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("the project now uses 5.9", check.result)

    def test_an_engine_older_than_59_fails(self):
        os.environ["UCLI_ENGINE"] = self.make_engine((5, 4, 4))
        check = self.checks()["engine"]
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("5.4.4", check.result)
        self.assertIn("5.9 or newer", check.result)

    def test_a_missing_engine_fails_with_a_fix(self):
        os.environ.pop("UCLI_ENGINE")
        check = self.checks()["engine"]
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("UCLI_ENGINE", check.fix)
        self.assertIn("could not find Unreal Engine 0.0-test (tried: ", check.result)
        self.assertNotIn("--engine", check.result)  # doctor takes no --engine: only the fix mentions where it goes

    def test_the_hook_entry(self):
        settings = os.path.join(self.project_dir, ".claude", "settings.json")
        self.assertEqual(self.checks()["hook"].status, doctor.OK)
        write(settings, json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "ucli hook"}]}]}}))
        with mock.patch.object(doctor.shutil, "which", return_value=None):
            check = self.checks()["hook"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("not on PATH", check.result)
        os.remove(settings)
        check = self.checks()["hook"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn(f'run: ucli setup --project "{self.project}"', check.fix)  # setup writes it, so nobody adds a second by hand
        self.assertIn("settings.local.json", check.fix)
        write(os.path.join(self.project_dir, ".claude", "settings.local.json"), "{not json")
        self.assertIn("cannot read", self.checks()["hook"].result)
        os.environ["UCLI_HOOK"] = "off"
        self.assertIn("UCLI_HOOK=off", self.checks()["hook"].result)

    def test_two_hooks_that_both_run_ucli_hook_are_a_warning(self):
        entry = {"type": "command", "command": sys.executable, "args": ["-m", "ucli", "hook"]}
        write(os.path.join(self.project_dir, ".claude", "settings.local.json"), json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [entry]}]}}))
        check = self.checks()["hook"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("2 UserPromptSubmit hooks run ucli hook", check.result)
        self.assertIn("keep one", check.fix)

    def test_a_hook_whose_python_is_gone_is_a_warning(self):
        gone = self.path("removed-venv", "Scripts", "python.exe")
        entry = {"type": "command", "command": gone, "args": ["-m", "ucli", "hook"]}
        write(os.path.join(self.project_dir, ".claude", "settings.json"), json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [entry]}]}}))
        check = self.checks()["hook"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("does not exist any more", check.result)
        self.assertIn("ucli setup --project", check.fix)

    def test_the_hook_forms_doctor_recognizes(self):
        bootstrap = "import runpy, sys; sys.path.insert(0, 'C:/x'); runpy.run_module('ucli', run_name='__main__', alter_sys=True)"
        cases = {
            "ucli hook": True,
            '"C:/Program Files/Python311/python.exe" -m ucli hook --db x.db': True,
            "C:/Users/me/.local/bin/ucli.exe hook": True,
            "ucli guard": False,
            "echo hook": False,
        }
        for command, runs in cases.items():
            with self.subTest(command=command):
                settings = {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": command}]}]}}
                self.assertEqual(bool(doctor.hook_commands(settings)), runs)
        exec_forms = {
            ("C:/Program Files/Python311/python.exe", "-m", "ucli", "hook"): '"C:/Program Files/Python311/python.exe" -m ucli hook',
            ("/usr/bin/python3", "-c", bootstrap, "hook", "--db", "g.db"): "/usr/bin/python3 -c \"import runpy, sys; sys.path.insert(0,...\" hook --db g.db",
            ("ucli", "hook"): "ucli hook",
            ("/usr/bin/python3", "-m", "ucli", "guard"): None,
        }
        for (command, *args), shown in exec_forms.items():
            with self.subTest(command=command, args=args):
                settings = {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": command, "args": args}]}]}}
                self.assertEqual(doctor.hook_entries(settings), [(shown, command)] if shown else [])

    def test_a_silent_editor_is_only_a_warning(self):
        os.environ["UCLI_MCP_URL"] = closed_port_url()
        code, out, _err = run("doctor", "--project", self.project, "--json")
        self.assertEqual(code, 0)
        editor = next(check for check in json.loads(out)["checks"] if check["id"] == "editor")
        self.assertEqual(editor["status"], doctor.WARN)
        self.assertIn("nothing answers at", editor["result"])

    def test_the_route_instruction_and_the_plugin_it_needs(self):
        self.assertEqual(self.checks()["instructions"].status, doctor.OK)
        self.make_project(plugins=[])
        check = self.checks()["instructions"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("does not load the UnrealCLI plugin", check.result)
        write(os.path.join(self.project_dir, "Plugins", "UnrealCLI", "UnrealCLI.uplugin"), "{}")
        self.assertEqual(self.checks()["instructions"].status, doctor.OK)  # a project plugin is enabled by default
        write(os.path.join(self.project_dir, "Config", "DefaultGame.ini"), "[/Script/EngineSettings.GeneralProjectSettings]\nProjectID=1\n")
        check = self.checks()["instructions"]
        self.assertEqual(check.status, doctor.WARN)
        self.assertIn("Instructions=", check.fix)

    def test_without_a_project_it_says_where_to_run(self):
        elsewhere = self.path("elsewhere")
        os.makedirs(elsewhere)
        found = self.checks(project=None, cwd=elsewhere)
        self.assertEqual((found["project"].status, found["engine"].status, found["instructions"].status), (doctor.WARN, doctor.OK, doctor.SKIP))  # UCLI_ENGINE is still checked
        os.environ.pop("UCLI_ENGINE")
        found = self.checks(project=None, cwd=elsewhere)
        self.assertEqual(found["engine"].status, doctor.SKIP)
        self.assertEqual(found["graph"].status, doctor.FAIL)
        self.assertIn(os.path.join(elsewhere, ".ucli", "graph.db"), found["graph"].result)
        self.assertIn("ucli demo", found["graph"].fix)
        code, _out, _err = run("doctor", "--project", self.path("Missing", "Missing.uproject"))
        self.assertEqual(code, 1)

    def test_a_package_without_its_plugin_fails_the_plugin_check(self):
        site = installed_copy(self.path("bare"), with_plugin=False)
        with mock.patch.object(paths, "_PACKAGE_DIR", os.path.join(site, "ucli")):
            check = self.checks()["plugin"]
        self.assertEqual(check.status, doctor.FAIL)
        self.assertIn("--plugin-dir", check.fix)

    def test_the_doctor_changes_nothing(self):
        def files() -> list[str]:
            return sorted(os.path.relpath(os.path.join(root, name), self.dir) for root, _dirs, names in os.walk(self.dir) for name in names)

        site = installed_copy(self.path("installed"))
        before = files()
        with mock.patch.object(paths, "_PACKAGE_DIR", os.path.join(site, "ucli")):
            found = self.checks()
        self.assertEqual(found["plugin"].status, doctor.OK)
        self.assertIn("on first use", found["plugin"].result)
        self.assertFalse(os.path.exists(self.path("cache")))  # the plugin copy is made by setup, index and sandbox, never by the doctor
        self.assertEqual(files(), before)


class SetupThenDoctorTests(Case):
    """The README's order: ``ucli setup``, then ``ucli doctor``, which must find the hook setup wrote."""

    def test_doctor_finds_the_hook_setup_wrote(self):
        from ucli import setup as setup_module

        home = self.path("home")
        for importable in (True, False):  # -m ucli, or the -c bootstrap for a Python that cannot import ucli alone
            with self.subTest(importable=importable):
                project = write(self.path(f"Game{int(importable)}", "Game.uproject"), json.dumps({"FileVersion": 3, "EngineAssociation": "0.0-test"}))
                options = setup_module.SetupOptions(
                    project=project, launcher=setup_module.Launcher(sys.executable, PYTHON_ROOT, importable), plugin_dir=PLUGIN_ROOT,
                    home=home, appdata=os.path.join(home, "AppData", "Roaming"),
                )
                self.assertEqual(setup_module.run_setup(options, io.StringIO()), 0)
                found = {check.id: check for check in doctor.run_checks(project=project, cwd=self.dir, home=home, mcp_timeout=1)}
                hook_check = found["hook"]
                self.assertEqual(hook_check.status, doctor.OK, f"{hook_check.result} / {hook_check.fix}")
                self.assertIn("settings.local.json", hook_check.result)
                self.assertIn("-m ucli hook" if importable else " hook", hook_check.result)
                self.assertEqual(found["instructions"].status, doctor.OK)  # the route instruction and the plugin it needs


# -- a regular install carries the plugin -----------------------------------------------------------


class InstalledPluginTests(Case):
    def test_the_wheel_carries_every_plugin_file_but_the_package(self):
        expected = []
        for root, dirs, names in os.walk(PLUGIN_ROOT):
            # Not plugin files: caches, and the metadata an editable install (pip install -e .) writes here.
            dirs[:] = [name for name in dirs if name != "__pycache__" and not name.endswith(".egg-info") and os.path.join(root, name) != os.path.join(PYTHON_ROOT, "ucli")]
            expected.extend(os.path.relpath(os.path.join(root, name), PLUGIN_ROOT) for name in names if not name.endswith((".pyc", ".pyo")) and not name.startswith("."))
        self.assertEqual(wheel_plugin_files(), sorted(expected))
        for needed in ("UnrealCLI.uplugin", "Content/Python/unrealcli.py", "Content/Python/init_unreal.py", "Content/Python/unrealcli_editor/export.py"):
            self.assertIn(os.path.join(*needed.split("/")), expected)
        self.assertTrue(any(name.startswith("Skills" + os.sep) for name in expected))

    def test_pyproject_lists_every_subpackage_and_the_packaging_metadata(self):
        config = pyproject()
        setuptools = config["tool"]["setuptools"]
        listed = set(setuptools["packages"])
        on_disk = {"ucli"}
        for root, dirs, names in os.walk(os.path.join(PYTHON_ROOT, "ucli")):
            dirs[:] = [name for name in dirs if name != "__pycache__"]
            if "__init__.py" in names:
                on_disk.add(os.path.relpath(root, PYTHON_ROOT).replace(os.sep, "."))
        self.assertLessEqual(on_disk, listed)
        self.assertIn("ucli.data", listed)
        self.assertEqual(setuptools["package-dir"]["ucli._plugin"], "plugin/UnrealCLI")
        self.assertIn("*.json", setuptools["package-data"]["ucli.data"])
        project = config["project"]
        self.assertEqual(project["license"], "MIT")
        self.assertEqual(sorted(project["license-files"]), ["LICENSE", "NOTICE"])
        self.assertFalse([item for item in project["classifiers"] if item.startswith("License ::")])
        for version in ("3.11", "3.12", "3.13", "3.14"):
            self.assertIn(f"Programming Language :: Python :: {version}", project["classifiers"])
        self.assertIn("Development Status :: 3 - Alpha", project["classifiers"])
        self.assertTrue(all(url.startswith("https://github.com/") for url in project["urls"].values()))
        self.assertIn("setuptools>=77", config["build-system"]["requires"])
        self.assertEqual(project["scripts"]["ucli"], "ucli.cli:main")

    def test_a_regular_install_puts_the_plugin_together_once(self):
        site = installed_copy(self.path("installed"))
        with mock.patch.object(paths, "_PACKAGE_DIR", os.path.join(site, "ucli")):
            self.assertEqual(paths.plugin_status()["ready"], False)
            folder = paths.plugin_dir()
            self.assertEqual(folder, os.path.join(self.path("cache"), "plugin", "UnrealCLI"))
            needed = (
                "UnrealCLI.uplugin", "Content/Python/unrealcli.py", "Content/Python/init_unreal.py", "Content/Python/unrealcli_editor/export.py",
                "Content/Python/ucli/__init__.py", "Content/Python/ucli/data/lexicon.json", "Content/Python/ucli/ue/export_entry.py",
            )
            for relative in needed:
                self.assertTrue(os.path.isfile(os.path.join(folder, *relative.split("/"))), relative)
            self.assertFalse(os.path.exists(os.path.join(folder, "Content", "Python", "ucli", paths.INSTALLED_PLUGIN)))
            self.assertEqual(os.listdir(self.path("cache")), ["plugin"])  # no staging folder left behind
            self.assertTrue(paths.plugin_status()["ready"])
            stamp = os.path.join(folder, ".ucli-install.json")
            first = os.stat(stamp).st_mtime_ns
            self.assertEqual(paths.plugin_dir(), folder)
            self.assertEqual(os.stat(stamp).st_mtime_ns, first)  # current: not copied again
            # An upgrade changes the installed files: the same folder gets the new ones.
            write(os.path.join(site, "ucli", "data", "extra.json"), "{}")
            self.assertEqual(paths.plugin_dir(), folder)
            self.assertTrue(os.path.isfile(os.path.join(folder, "Content", "Python", "ucli", "data", "extra.json")))

    def test_a_checkout_uses_its_own_plugin_and_no_cache(self):
        self.assertEqual(paths.plugin_dir(), PLUGIN_ROOT)
        self.assertEqual(paths.plugin_status(), {"kind": "checkout", "path": PLUGIN_ROOT})
        self.assertFalse(os.path.exists(self.path("cache")))

    def test_sandbox_works_from_a_regular_install(self):
        site = installed_copy(self.path("installed"))
        root = self.path("UE")
        write(engine.editor_cmd(root), "")
        for part in ("Config", "Content"):
            os.makedirs(os.path.join(root, "Templates", "TP_ThirdPersonBP", part))
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
        env.update(PYTHONPATH=site, PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run(
            [sys.executable, "-B", "-s", "-m", "ucli", "sandbox", "--engine", root, "--out", self.path("Sandbox")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=self.dir, timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(self.path("Sandbox", "Sandbox.uproject"), encoding="utf-8") as handle:
            project = json.load(handle)
        self.assertEqual(project["AdditionalPluginDirectories"], [os.path.join(self.path("cache"), "plugin").replace("\\", "/")])
        self.assertTrue(os.path.isfile(self.path("cache", "plugin", "UnrealCLI", "Content", "Python", "ucli", "cli.py")))
        # Listed as loading the shared copy, so ucli uninstall of another project keeps it.
        self.assertEqual(paths.plugin_users(), [self.path("Sandbox", "Sandbox.uproject")])


# -- the graph folder outside a project --------------------------------------------------------------


class GraphFolderTests(Case):
    def test_a_ucli_folder_gets_a_gitignore_and_other_folders_do_not(self):
        paths.prepare_graph_folder(self.path("work", ".ucli", "graph.db"))
        with open(self.path("work", ".ucli", ".gitignore"), encoding="utf-8") as handle:
            self.assertIn("*", handle.read().splitlines())
        write(self.path("mine", ".ucli", ".gitignore"), "graph.db\n")
        paths.prepare_graph_folder(self.path("mine", ".ucli", "graph.db"))
        with open(self.path("mine", ".ucli", ".gitignore"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "graph.db\n")  # a user's own file is kept
        paths.prepare_graph_folder(self.path("Game", "Saved", "UnrealCLI", "graph.db"))
        self.assertEqual(os.listdir(self.path("Game", "Saved", "UnrealCLI")), [])

    def test_index_outside_a_project_keeps_the_graph_out_of_git(self):
        snapshot_path = write(self.path("snapshot.json"), json.dumps(fixtures.snapshot()))
        work = self.path("work")
        os.makedirs(work)
        with contextlib.chdir(work):
            code, out, err = run("index", "--snapshot", snapshot_path)
        self.assertEqual(code, 0, err)
        self.assertIn(os.path.join(work, ".ucli", "graph.db"), out)
        self.assertEqual(sorted(os.listdir(os.path.join(work, ".ucli"))), [".gitignore", "graph.db"])
        if shutil.which("git"):
            subprocess.run(["git", "init", "-q", work], check=True, capture_output=True, timeout=60)
            ignored = subprocess.run(["git", "-C", work, "check-ignore", "-q", os.path.join(".ucli", "graph.db")], capture_output=True, timeout=60)
            self.assertEqual(ignored.returncode, 0)


if __name__ == "__main__":
    unittest.main()
