"""End-to-end pilot: real agents do editor tasks in fresh headless editors.

Everything else in ``ucli.bench`` scores retrieval against labels or models cost from
payload sizes. This runs the thing itself. An agent gets a request and a fresh Unreal
editor, works through the editor's MCP server, and a check script inside the editor says
whether the task was done. The same tasks run under several arms, so token use, tool
calls and success can be compared task by task:

* ``stock``  the engine's own tool search (four meta-tools) and nothing else;
* ``route``  the UnrealCLI plugin enabled and the project instruction that says to call
  ``unrealcli.Router.route`` first, exactly as ``docs/unreal-plugin.md`` describes;
* ``hook``   a stock editor, with the context the prompt hook would add to the request;
* ``map``    a stock editor, with the name-only tool map pinned in front of the request;
* ``gateway`` a stock editor reached through the UnrealCLI gateway (``ucli mcp``): route and
  find_tools as first-class tools next to the engine's four, and long results cut to a budget;
* ``route0`` the route arm on an earlier copy of the plugin, kept in a template named
  ``plugin0``: how a before-and-after comparison is run on the same tasks;
* ``python`` a stock editor whose project instructions point at the engine's own Python
  toolset (symbol search, then few scripts), the path the engine's guide for agents recommends.

Pieces:

* a task is a folder: ``task.json`` (the request, a reference solution, a deliberately
  wrong one), ``check.py`` and an optional ``setup.py``, both run inside the editor;
* a lane is one headless editor on its own port with its own disposable copy of a
  template project, and every trial starts from an identical copy;
* the lane server is a local HTTP service that agents reach through a thin command-line
  client. It boots editors, forwards tool calls, pages long results, logs every call
  and, when the agent says it is done, runs the check;
* ``validate_tasks`` proves a task's check before any agent sees it: doing nothing must
  fail, the reference must pass twice, the wrong solution must fail.

Scoring (``ucli.bench.pilot_score``) joins the lane server's log with the token counts in
the agents' transcripts. Run folders hold engine text (tool results, prompts): keep them
out of the repository.
"""

from __future__ import annotations

import json
import os
import random
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..mcp.client import McpClient, McpError, UnrealMcp, wait_for_tools
from ..project_instructions import INSTRUCTIONS_SECTION, ROUTE_INSTRUCTIONS  # noqa: F401 - used below and re-exported
from ..ue.engine import editor_cmd
from ..ue.headless import CRASH_REPORTER_OFF

ARMS = ("stock", "python", "map", "route", "hook", "gateway", "route0")
TEMPLATE_OF_ARM = {"stock": "stock", "python": "stock", "hook": "stock", "map": "stock", "route": "plugin", "gateway": "stock", "route0": "plugin0"}
# Project instructions an arm adds on a stock editor, worded as a project would set them.
# "python" is the path the engine's own guide for agents recommends: look tools up through
# the Python toolset's symbol search and do the work in few scripts.
ARM_INSTRUCTIONS = {
    "python": (
        "This project prefers the editor's Python path. First call call_tool with toolset_name "
        '"editor_toolset.toolsets.python_scripting.PythonScriptingTools" and tool_name "read_me". Find tools and APIs with '
        "that toolset's search_symbols and get_symbol tools instead of browsing toolsets, and do the work in as few "
        "execute_python scripts as you can."
    ),
}
META_TOOLS = ("list_toolsets", "describe_toolsets", "describe_tools", "call_tool")
PYTHON_TOOLSET = "editor_toolset.toolsets.python_scripting.PythonScriptingTools"
CONSOLE_TOOLSET = "ConsoleToolset.ConsoleToolset"
ROUTER_TOOLSET = "unrealcli.Router"
PROJECT_NAME = "Sandbox"
PAGE_CHARS = 28000  # the test client's own cap on one tool result is 30,000 characters
MAX_CALLS = 80
MAX_TRIAL_SECONDS = 30 * 60
CONTROLS = ("noop", "reference", "wrong", "replay")
CHECK_TAIL = (
    "\nimport json as _json\n"
    "_verdict = check(ANSWER)\n"
    "_json.dumps({'passed': bool(_verdict[0]), 'detail': str(_verdict[1])[:600]})\n"
)


class PilotError(RuntimeError):
    pass


# -- tasks -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Task:
    """One editor task and the means to check it."""

    id: str
    category: str
    request: str
    check: str
    setup: str = ""
    reference: dict[str, Any] = field(default_factory=dict)
    wrong: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def solution(self, control: str) -> dict[str, Any]:
        return {"noop": {}, "reference": self.reference, "replay": self.reference, "wrong": self.wrong}[control]


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def load_task(folder: str) -> Task:
    """Read ``task.json`` and the scripts beside it."""
    spec = json.loads(_read(os.path.join(folder, "task.json")))
    for key in ("id", "category", "request"):
        if not spec.get(key):
            raise PilotError(f"{folder}: task.json has no {key!r}")
    if spec["id"] != os.path.basename(os.path.normpath(folder)):
        raise PilotError(f"{folder}: the task id {spec['id']!r} must be the folder name")
    check_path = os.path.join(folder, "check.py")
    if not os.path.isfile(check_path):
        raise PilotError(f"{folder}: no check.py")
    check = _read(check_path)
    if "def check(" not in check:
        raise PilotError(f"{folder}: check.py must define check(answer) and return (passed, detail)")
    solutions = {}
    for name in ("reference", "wrong"):
        solution = dict(spec.get(name) or {})
        script = os.path.join(folder, f"{name}.py")
        if os.path.isfile(script):
            solution["python"] = _read(script)
        if not (solution.get("calls") or solution.get("python") or solution.get("answer")):
            raise PilotError(f"{folder}: the {name} solution does nothing (give calls, {name}.py or an answer)")
        solutions[name] = solution
    setup_path = os.path.join(folder, "setup.py")
    return Task(
        id=str(spec["id"]),
        category=str(spec["category"]),
        request=str(spec["request"]).strip(),
        check=check,
        setup=_read(setup_path) if os.path.isfile(setup_path) else "",
        reference=solutions["reference"],
        wrong=solutions["wrong"],
        notes=str(spec.get("notes") or ""),
    )


def load_tasks(folder: str, only: list[str] | None = None) -> list[Task]:
    """Every task under ``folder`` (one subfolder each), by id."""
    if not os.path.isdir(folder):
        raise PilotError(f"no such task folder: {folder}")
    names = sorted(name for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name, "task.json")))
    if only:
        missing = sorted(set(only) - set(names))
        if missing:
            raise PilotError(f"no such task in {folder}: {', '.join(missing)}")
        names = [name for name in names if name in only]
    return [load_task(os.path.join(folder, name)) for name in names]


# -- one headless editor -----------------------------------------------------------------


def result_text(result: dict[str, Any]) -> str:
    content = result.get("content")
    blocks = content if isinstance(content, list) else []
    return "\n".join(str(block.get("text", "")) for block in blocks if isinstance(block, dict) and block.get("type") == "text")


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) != 0


class Editor:
    """One headless editor process serving MCP on its own port."""

    def __init__(self, engine_root: str, uproject: str, port: int, log_path: str) -> None:
        self.engine_root = engine_root
        self.uproject = uproject
        self.port = port
        self.log_path = log_path
        self.process: subprocess.Popen[bytes] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> None:
        if not port_is_free(self.port):
            raise PilotError(f"port {self.port} is already in use; another editor or service is listening there")
        command = [
            editor_cmd(self.engine_root),
            self.uproject,
            "-AgentMode",
            "-nullrhi",
            "-NoSound",
            "-unattended",
            "-nosplash",
            "-nopause",
            f"-ModelContextProtocolPort={self.port}",
            f"-abslog={self.log_path}",
            CRASH_REPORTER_OFF,
        ]
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)

    def wait_ready(self, seconds: float = 300.0) -> None:
        """Wait until the editor runs tools; fail early if the process died."""
        deadline = time.monotonic() + seconds
        last = "no answer"
        while time.monotonic() < deadline:
            if self.process is not None and self.process.poll() is not None:
                raise PilotError(f"the editor exited with code {self.process.returncode} while starting; see {self.log_path}")
            try:
                wait_for_tools(self.url, seconds=min(20.0, max(1.0, deadline - time.monotonic())))
                return
            except McpError as error:
                last = str(error)
        raise PilotError(f"the editor on port {self.port} was not ready within {seconds:g} s ({last[:200]})")

    def call(self, toolset: str, tool: str, arguments: dict[str, Any] | None = None, timeout: float = 180.0) -> dict[str, Any]:
        with McpClient(self.url, timeout=timeout) as client:
            return UnrealMcp(client).call(toolset, tool, arguments)

    def python(self, source: str, timeout: float = 180.0) -> str:
        """Run Python inside the editor and return the value of its last expression."""
        result = self.call(PYTHON_TOOLSET, "execute_python", {"script": {"content": source, "language": "Python"}}, timeout)
        text = result_text(result)
        if result.get("isError"):
            raise PilotError(f"Python in the editor failed: {text[:1500]}")
        try:
            value = json.loads(text)
        except ValueError:
            return text
        return str(value.get("returnValue", "")) if isinstance(value, dict) else text

    def stop(self, grace: float = 45.0) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        if process.poll() is None:
            try:
                self.call(CONSOLE_TOOLSET, "RunConsoleCommand", {"command": "QUIT_EDITOR"}, timeout=20)
            except McpError:
                pass  # the editor may exit before it answers
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                process.kill()  # an editor this harness started, on a disposable project copy
                process.wait(timeout=30)


def mirror(source: str, target: str) -> None:
    """Make ``target`` an exact copy of ``source`` (a small template project)."""
    for attempt in range(20):
        try:
            if os.path.isdir(target):
                shutil.rmtree(target)
            break
        except OSError:
            if attempt == 19:
                raise
            time.sleep(1.0)  # an editor that just exited can hold files for a moment
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("Logs", "Crashes", "Autosaves", "*.log"))


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# -- templates ---------------------------------------------------------------------------


def template_dir(root: str, name: str) -> str:
    return os.path.join(root, "templates", name)


def template_info(root: str, name: str) -> dict[str, Any]:
    return json.loads(_read(os.path.join(root, "templates", f"{name}.client.json")))


# The project instruction the route call setup had before the fixes: it names route only.
# A "plugin0" template pairs it with an earlier copy of the plugin, for the route0 setup.
ROUTE_INSTRUCTIONS_BEFORE = (
    'For any Unreal editor task, first call call_tool with toolset_name "unrealcli.Router", tool_name "route" and the '
    "user's request. It returns the tools to use with their signatures."
)


def build_templates(root: str, engine_root: str, plugin_parent: str, port: int, earlier_plugin_parent: str = "") -> dict[str, dict[str, Any]]:
    """Create the template projects and record what an MCP client sees on each.

    ``stock`` is the sandbox without the plugin. ``plugin`` has UnrealCLI enabled, its
    index built, and the project instruction that tells clients to route first. With
    ``earlier_plugin_parent`` (the folder that holds an earlier copy of the plugin), a
    ``plugin0`` template is built from that copy with the instruction of that time: the
    route0 setup runs on it. Each is booted once so every later copy starts warm and identical.
    """
    from ..ue.sandbox import create_sandbox

    found: dict[str, dict[str, Any]] = {}
    os.makedirs(os.path.join(root, "templates"), exist_ok=True)
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    plugins = {"plugin": (plugin_parent, ROUTE_INSTRUCTIONS)}
    if earlier_plugin_parent:
        plugins["plugin0"] = (earlier_plugin_parent, ROUTE_INSTRUCTIONS_BEFORE)
    for name in ("stock", *plugins):
        folder = template_dir(root, name)
        if os.path.isdir(folder):
            shutil.rmtree(folder)
        create_sandbox(engine_root, folder, name=PROJECT_NAME, plugin_dir=plugins[name][0] if name in plugins else None)
        if name in plugins:
            with open(os.path.join(folder, "Config", "DefaultGame.ini"), "a", encoding="utf-8") as handle:
                handle.write(f"\n\n{INSTRUCTIONS_SECTION}\nInstructions={plugins[name][1]}\n")
        editor = Editor(engine_root, os.path.join(folder, f"{PROJECT_NAME}.uproject"), port, os.path.join(root, "logs", f"template_{name}.log"))
        editor.start()
        try:
            editor.wait_ready()
            with McpClient(editor.url, timeout=180) as client:
                info: dict[str, Any] = {
                    "template": name,
                    "server": client.server_info,
                    "instructions": client.instructions,
                    "tools": [
                        {"name": tool.get("name"), "description": tool.get("description"), "inputSchema": tool.get("inputSchema")}
                        for tool in client.list_tools()
                    ],
                    "list_toolsets_chars": len(UnrealMcp(client).list_toolsets_text()),
                }
            if name in plugins:
                info["router"] = result_text(editor.call(ROUTER_TOOLSET, "refresh", {}, timeout=600))
        finally:
            editor.stop()
        with open(os.path.join(root, "templates", f"{name}.client.json"), "w", encoding="utf-8") as handle:
            json.dump(info, handle, indent=1)
        found[name] = info
    return found


# -- running a solution and a check -------------------------------------------------------


def run_solution(editor: Editor, solution: dict[str, Any]) -> str:
    """Apply a reference or wrong solution; returns the answer it gives, if any."""
    for call in solution.get("calls") or []:
        result = editor.call(str(call["toolset"]), str(call["tool"]), call.get("arguments") or {})
        if result.get("isError"):
            raise PilotError(f"{call['toolset']}.{call['tool']} failed: {result_text(result)[:800]}")
    if solution.get("python"):
        editor.python(str(solution["python"]))
    return str(solution.get("answer") or "")


def run_check(editor: Editor, task: Task, answer: str) -> dict[str, Any]:
    """Run the task's check inside the editor: ``{"passed", "detail"}``, plus ``error`` if the check itself broke."""
    source = f"ANSWER = {json.dumps(answer)}\n{task.check}\n{CHECK_TAIL}"
    try:
        raw = editor.python(source)
        verdict = json.loads(raw)
        return {"passed": bool(verdict.get("passed")), "detail": str(verdict.get("detail") or "")}
    except (PilotError, McpError, ValueError) as error:
        return {"passed": False, "detail": f"the check did not run: {str(error)[:600]}", "error": True}


def validate_tasks(tasks: list[Task], root: str, engine_root: str, base_port: int, workers: int = 4) -> list[dict[str, Any]]:
    """Run the four controls of every task, each on a fresh editor.

    Doing nothing must fail, the reference must pass, the wrong solution must fail, and
    the reference must pass again on another fresh editor.
    """
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    jobs = [(task, control) for task in tasks for control in CONTROLS]
    results: list[dict[str, Any]] = []
    guard = threading.Lock()
    cursor = iter(jobs)

    def work(slot: int) -> None:
        folder = os.path.join(root, "validate", f"p{os.getpid()}", f"w{slot}")
        while True:
            with guard:
                job = next(cursor, None)
            if job is None:
                return
            task, control = job
            row: dict[str, Any] = {"task": task.id, "control": control, "expected": control in ("reference", "replay")}
            log_path = os.path.join(root, "logs", f"validate_{task.id}_{control}_p{os.getpid()}.log")
            editor = Editor(engine_root, os.path.join(folder, f"{PROJECT_NAME}.uproject"), base_port + slot, log_path)
            try:
                mirror(template_dir(root, "stock"), folder)
                editor.start()
                editor.wait_ready()
                if task.setup:
                    editor.python(task.setup)
                answer = run_solution(editor, task.solution(control))
                verdict = run_check(editor, task, answer)
                row.update(passed=verdict["passed"], detail=verdict["detail"], check_error=bool(verdict.get("error")))
            except (PilotError, McpError, OSError) as error:
                row.update(passed=False, detail=f"control did not run: {str(error)[:600]}", check_error=True)
            finally:
                editor.stop()
            row["ok"] = (not row["check_error"]) and row["passed"] == row["expected"]
            if row["ok"]:
                _remove_quietly(log_path)  # a log is kept only for a control that needs looking at
            else:
                row["log"] = log_path
            with guard:
                results.append(row)

    threads = [threading.Thread(target=work, args=(slot,), daemon=True) for slot in range(max(1, workers))]
    for thread in threads:
        thread.start()
        time.sleep(2.0)  # do not start every editor in the same second
    for thread in threads:
        thread.join()
    shutil.rmtree(os.path.join(root, "validate", f"p{os.getpid()}"), ignore_errors=True)
    order = {(task.id, control): index for index, (task, control) in enumerate(jobs)}
    return sorted(results, key=lambda row: order[(row["task"], row["control"])])


# -- the plan ----------------------------------------------------------------------------


# The closing line the gateway puts on a result it cut to its budget: "... of N characters; ...".
GATEWAY_CUT = re.compile(r"\[unrealcli: cut at [\d,]+ of ([\d,]+) characters;")


def make_plan(tasks: list[Task], arms: list[str], reps: int, lanes: int, seed: int = 7) -> list[dict[str, Any]]:
    """Every (task, arm, repeat) once, in an order the seed fixes, dealt to lanes; ids say nothing."""
    for arm in arms:
        if arm not in ARMS:
            raise PilotError(f"unknown arm {arm!r}; known: {', '.join(ARMS)}")
    rng = random.Random(seed)
    trials = [{"task": task.id, "arm": arm, "rep": rep} for task in tasks for arm in arms for rep in range(1, reps + 1)]
    rng.shuffle(trials)
    used: set[str] = set()
    for index, trial in enumerate(trials):
        while True:
            # Not from the seeded generator: an id is also the session key the lane server
            # accepts calls under, so it must not be computable from the public task list.
            name = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
            if name not in used:
                break
        used.add(name)
        trial["id"] = name
        trial["lane"] = index % max(1, lanes)
    return trials


# -- the lane server -----------------------------------------------------------------------


@dataclass
class Trial:
    id: str
    task: str
    arm: str
    rep: int
    lane: int
    state: str = "planned"  # planned, ready, active, checked, failed
    provision_seconds: float = 0.0
    first_call: float = 0.0
    finished: float = 0.0
    calls: int = 0
    errors: int = 0
    result_chars: int = 0
    delivered_chars: int = 0
    pending: list[str] = field(default_factory=list)
    page_total: int = 0
    answer: str = ""
    done_called: bool = False
    check: dict[str, Any] = field(default_factory=dict)
    error: str = ""


class Lane:
    def __init__(self, index: int, port: int, folder: str) -> None:
        self.index = index
        self.port = port
        self.folder = folder
        self.lock = threading.RLock()
        self.queue: list[str] = []
        self.position = -1
        self.editor: Editor | None = None
        self.client: McpClient | None = None
        self.gateway: Any = None  # the trial's Gateway, for the gateway arm


class LaneServer:
    """Hands each trial a fresh editor, forwards its tool calls and checks the result."""

    def __init__(self, root: str, run_dir: str, tasks: list[Task], plan: list[dict[str, Any]], engine_root: str, base_port: int, client_command: str = "", graph_db: str = "") -> None:
        self.root = root
        self.graph_db = graph_db  # the index the gateway arm's route and find_tools read
        self.run_dir = run_dir
        self.engine_root = engine_root
        self.client_command = client_command  # how an agent invokes the client, with {id} for the trial
        self.tasks = {task.id: task for task in tasks}
        self.trials = {str(row["id"]): Trial(id=str(row["id"]), task=str(row["task"]), arm=str(row["arm"]), rep=int(row["rep"]), lane=int(row["lane"])) for row in plan}
        for trial in self.trials.values():
            if trial.task not in self.tasks:
                raise PilotError(f"the plan names an unknown task: {trial.task}")
        lanes = 1 + max((trial.lane for trial in self.trials.values()), default=0)
        self.lanes = [Lane(index, base_port + index, os.path.join(root, "lanes", f"lane{index}")) for index in range(lanes)]
        for row in plan:
            self.lanes[int(row["lane"])].queue.append(str(row["id"]))
        os.makedirs(os.path.join(run_dir, "payloads"), exist_ok=True)
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)
        self._write = threading.Lock()
        self.stopped = False

    # -- log ---------------------------------------------------------------------------

    def _append(self, name: str, row: dict[str, Any]) -> None:
        with self._write, open(os.path.join(self.run_dir, name), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    def _note(self, message: str) -> None:
        self._append("server.log.jsonl", {"t": round(time.time(), 1), "message": message})

    # -- lane life cycle (lane.lock held) ------------------------------------------------

    def _current(self, lane: Lane) -> Trial | None:
        return self.trials[lane.queue[lane.position]] if 0 <= lane.position < len(lane.queue) else None

    def _stop_editor(self, lane: Lane) -> None:
        if lane.gateway is not None:
            lane.gateway.close()
            lane.gateway = None
        if lane.client is not None:
            lane.client.close()
            lane.client = None
        if lane.editor is not None:
            lane.editor.stop()
            lane.editor = None

    def _provision(self, lane: Lane, trial: Trial) -> None:
        started = time.monotonic()
        task = self.tasks[trial.task]
        last = ""
        for _attempt in range(2):
            try:
                self._stop_editor(lane)
                mirror(template_dir(self.root, TEMPLATE_OF_ARM[trial.arm]), lane.folder)
                lane.editor = Editor(self.engine_root, os.path.join(lane.folder, f"{PROJECT_NAME}.uproject"), lane.port, os.path.join(self.root, "logs", f"lane{lane.index}.log"))
                lane.editor.start()
                lane.editor.wait_ready()
                if task.setup:
                    lane.editor.python(task.setup)
                trial.state = "ready"
                trial.provision_seconds = round(time.monotonic() - started, 1)
                self._note(f"lane {lane.index}: {trial.id} ready in {trial.provision_seconds} s")
                return
            except (PilotError, McpError, OSError) as error:
                last = str(error)
                self._note(f"lane {lane.index}: provisioning {trial.id} failed: {last[:300]}")
        trial.state = "failed"
        trial.error = f"the editor could not be prepared: {last[:400]}"
        self._record(trial)

    def _record(self, trial: Trial) -> None:
        row = {key: value for key, value in trial.__dict__.items() if key != "pending"}
        self._append("trials.jsonl", row)

    def _finalize(self, lane: Lane, trial: Trial) -> None:
        if trial.state not in ("ready", "active"):
            return
        if lane.editor is None:
            trial.check = {"passed": False, "detail": "no editor to check", "error": True}
        else:
            trial.check = run_check(lane.editor, self.tasks[trial.task], trial.answer)
        trial.finished = round(time.time(), 1)
        trial.state = "checked"
        self._record(trial)
        self._note(f"lane {lane.index}: {trial.id} checked, passed={trial.check.get('passed')}")

    def _advance(self, lane: Lane) -> None:
        lane.position += 1
        nxt = self._current(lane)
        if nxt is None:
            self._stop_editor(lane)
        else:
            self._provision(lane, nxt)

    def _after(self, lane: Lane, position: int) -> None:
        with lane.lock:
            if lane.position == position and not self.stopped:
                self._advance(lane)

    def _make_current(self, lane: Lane, trial: Trial) -> str:
        """Bring the lane to ``trial``. A lane's trials run in plan order, so a call for a
        later trial means the agent of the earlier one has returned without saying done."""
        index = lane.queue.index(trial.id)
        if index < lane.position:
            return "This session has ended."
        while lane.position < index:
            current = self._current(lane)
            if current is not None:
                self._finalize(lane, current)
            self._advance(lane)
        return ""

    # -- what agents call ------------------------------------------------------------------

    def start(self) -> None:
        for lane in self.lanes:
            if lane.queue:
                threading.Thread(target=self._after, args=(lane, -1), daemon=True).start()
                time.sleep(2.0)

    def _client(self, lane: Lane) -> McpClient:
        if lane.client is None:
            assert lane.editor is not None
            client = McpClient(lane.editor.url, timeout=180)
            client.initialize()
            lane.client = client
        return lane.client

    def _gateway(self, lane: Lane) -> Any:
        if lane.gateway is None:
            from ..gateway import Gateway

            assert lane.editor is not None
            lane.gateway = Gateway(lane.editor.url, self.graph_db or None, timeout=180)
        return lane.gateway

    def _page(self, trial: Trial, text: str) -> str:
        trial.pending = []
        trial.page_total = 0
        if len(text) <= PAGE_CHARS:
            return text
        pages = []
        rest = text
        while len(rest) > PAGE_CHARS:
            cut = rest.rfind("\n", 0, PAGE_CHARS)
            cut = cut + 1 if cut > PAGE_CHARS // 2 else PAGE_CHARS
            pages.append(rest[:cut])
            rest = rest[cut:]
        pages.append(rest)
        trial.pending = pages[1:]
        trial.page_total = len(pages)
        return pages[0] + self._footer(trial, 1, len(text))

    def _footer(self, trial: Trial, page: int, total_chars: int = 0) -> str:
        size = f" of a {total_chars:,}-character result" if total_chars else ""
        return f"\n[page {page} of {trial.page_total}{size}. Next page: {self.client_command.format(id=trial.id)} more]"

    def call(self, trial_id: str, tool: str, arguments: Any) -> tuple[str, bool]:
        trial = self.trials.get(trial_id)
        if trial is None:
            return "Unknown session.", True
        through_gateway = trial.arm == "gateway"
        if tool not in META_TOOLS and not through_gateway:
            return f"Unknown tool {tool!r}. The tools are: {', '.join(META_TOOLS)}.", True
        if not isinstance(arguments, dict):
            return "The arguments must be one JSON object.", True
        lane = self.lanes[trial.lane]
        with lane.lock:
            problem = self._make_current(lane, trial)
            if problem:
                return problem, True
            if trial.state == "failed":
                return trial.error, True
            if trial.state == "checked":
                return "This session has ended.", True
            now = time.time()
            if trial.calls >= MAX_CALLS or (trial.first_call and now - trial.first_call > MAX_TRIAL_SECONDS):
                return "The call budget for this session is used up.", True
            trial.state = "active"
            trial.first_call = trial.first_call or round(now, 1)
            started = time.monotonic()
            try:
                if through_gateway:
                    result = self._gateway(lane).call(tool, arguments)
                else:
                    result = self._client(lane).call_tool(tool, arguments)
                text, is_error = result_text(result), bool(result.get("isError"))
            except KeyError:
                text, is_error = f"Unknown tool {tool!r}.", True
            except McpError as error:
                text, is_error = str(error), True
                if lane.client is not None:
                    lane.client.close()
                    lane.client = None
            delivered = self._page(trial, text)
            # What the tool returned in full: for a result the gateway cut to its budget, the size
            # its closing line states, so that "returned" means the same under every setup.
            cut = GATEWAY_CUT.search(text[-400:]) if through_gateway and tool != "more" else None
            returned = max(len(text), int(cut.group(1).replace(",", ""))) if cut else (0 if through_gateway and tool == "more" else len(text))
            trial.calls += 1
            trial.errors += int(is_error)
            trial.result_chars += returned
            trial.delivered_chars += len(delivered)
            row = {
                "trial": trial.id,
                "n": trial.calls,
                "t": round(now, 1),
                "tool": tool,
                "toolset_name": str(arguments.get("toolset_name") or ""),
                "tool_name": str(arguments.get("tool_name") or ""),
                "names": [str(name) for name in (arguments.get("toolset_names") or arguments.get("tool_names") or [])][:40],
                "arg_chars": len(json.dumps(arguments)),
                "result_chars": returned,
                "delivered_chars": len(delivered),
                "is_error": is_error,
                "ms": round((time.monotonic() - started) * 1000),
            }
            self._append("calls.jsonl", row)
            with self._write, open(os.path.join(self.run_dir, "payloads", f"{trial.id}.jsonl"), "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"n": trial.calls, "tool": tool, "arguments": arguments, "is_error": is_error, "result": text}) + "\n")
            return delivered, is_error

    def more(self, trial_id: str) -> tuple[str, bool]:
        trial = self.trials.get(trial_id)
        if trial is None:
            return "Unknown session.", True
        lane = self.lanes[trial.lane]
        with lane.lock:
            if not trial.pending:
                return "There is no further page.", True
            page = trial.pending.pop(0)
            number = trial.page_total - len(trial.pending)
            delivered = page + (self._footer(trial, number) if trial.pending else f"\n[page {number} of {trial.page_total}: end of the result]")
            trial.delivered_chars += len(delivered)
            self._append("calls.jsonl", {"trial": trial.id, "n": trial.calls, "t": round(time.time(), 1), "tool": "more", "delivered_chars": len(delivered)})
            return delivered, False

    def done(self, trial_id: str, answer: str) -> tuple[str, bool]:
        trial = self.trials.get(trial_id)
        if trial is None:
            return "Unknown session.", True
        lane = self.lanes[trial.lane]
        with lane.lock:
            problem = self._make_current(lane, trial)
            if problem or trial.state in ("checked", "failed"):
                return "This session has already ended.", False
            trial.answer = str(answer)[:4000]
            trial.done_called = True
            self._finalize(lane, trial)
            position = lane.position
        threading.Thread(target=self._after, args=(lane, position), daemon=True).start()
        return "Recorded. You are finished: stop here.", False

    def status(self) -> dict[str, Any]:
        states: dict[str, int] = {}
        for trial in self.trials.values():
            states[trial.state] = states.get(trial.state, 0) + 1
        lanes = []
        for lane in self.lanes:
            current = self._current(lane)
            lanes.append({
                "lane": lane.index,
                "port": lane.port,
                "position": lane.position,
                "of": len(lane.queue),
                "trial": current.id if current else "",
                "state": current.state if current else "",
                "calls": current.calls if current else 0,
            })
        passed = sum(1 for trial in self.trials.values() if trial.check.get("passed"))
        return {"trials": len(self.trials), "states": states, "passed": passed, "lanes": lanes}

    def stop(self) -> None:
        """Check what is still open and shut every editor down."""
        self.stopped = True
        for lane in self.lanes:
            with lane.lock:
                current = self._current(lane)
                if current is not None:
                    self._finalize(lane, current)
                self._stop_editor(lane)
        shutil.rmtree(os.path.join(self.root, "lanes"), ignore_errors=True)


def serve(server: LaneServer, port: int) -> None:
    """Serve the lane server on 127.0.0.1 until ``/v1/stop`` is called."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            pass

        def _reply(self, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, post: bool) -> bool:
            """True, with the reply sent, for a request the pilot's own client would not make.
            The server forwards tool calls to editors, so a web page open in a browser on this
            machine must not be able to reach it: a browser sends an Origin header with such a
            request, cannot set Host, and cannot send a JSON content type without a preflight
            this server never answers."""
            host = (self.headers.get("Host") or "").strip().lower()
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            wrong_type = post and (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json"
            if host in allowed and not self.headers.get("Origin") and not wrong_type:
                return False
            # Read what was sent before answering: closing a socket with unread data resets the
            # connection on Windows, and the sender would see an abort instead of the refusal.
            try:
                self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20))
            except (ValueError, OSError):
                pass
            self.send_response(415 if host in allowed and not self.headers.get("Origin") else 403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True

        def do_GET(self) -> None:  # noqa: N802
            if self._refuse(post=False):
                return
            self._reply(server.status())

        def do_POST(self) -> None:  # noqa: N802
            if self._refuse(post=True):
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                message = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except ValueError:
                self._reply({"text": "The request was not JSON.", "is_error": True})
                return
            session = str(message.get("session") or "")
            if self.path == "/v1/call":
                text, is_error = server.call(session, str(message.get("tool") or ""), message.get("arguments"))
            elif self.path == "/v1/more":
                text, is_error = server.more(session)
            elif self.path == "/v1/done":
                text, is_error = server.done(session, str(message.get("answer") or ""))
            elif self.path == "/v1/stop":
                self._reply({"text": "stopping", "is_error": False})
                threading.Thread(target=httpd.shutdown, daemon=True).start()
                return
            else:
                text, is_error = "Unknown endpoint.", True
            self._reply({"text": text, "is_error": is_error})

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    server.start()
    try:
        httpd.serve_forever()
    finally:
        server.stop()
        httpd.server_close()


# -- the client agents run ------------------------------------------------------------------

# A copy of this goes into the run folder. It names nothing but the editor: an agent that
# reads it learns only that its commands go to a local service.
CLIENT_SOURCE = '''"""Command-line client for the Unreal editor's MCP server (one session per script)."""
import json
import sys
import urllib.request

SERVICE = "http://127.0.0.1:{port}"
USAGE = "usage: <tool> ['<json arguments>']   tools: list_toolsets, describe_toolsets, describe_tools, call_tool, more, done"


def main(session):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    args = sys.argv[1:]
    if not args:
        print(USAGE)
        return 2
    command = args[0]
    payload = {{"session": session}}
    if command == "done":
        path = "/v1/done"
        # The answer comes as arguments or, like a tool's arguments, on standard input. (Until
        # version 0.3.0's held-out run it was read from the arguments only, and two agents that
        # piped their answers in were graded on empty ones.)
        payload["answer"] = " ".join(args[1:]) if len(args) > 1 else ("" if sys.stdin.isatty() else sys.stdin.read().strip())
    else:
        path = "/v1/call"
        raw = args[1] if len(args) > 1 else ("" if sys.stdin.isatty() else sys.stdin.read())
        try:
            arguments = json.loads(raw) if raw.strip() else {{}}
        except ValueError as error:
            print("The arguments must be one JSON object: " + str(error))
            return 2
        if command == "more" and not arguments:
            path = "/v1/more"  # the next page of a long result (a "more" with a cursor is a tool call)
        else:
            payload["tool"] = command
            payload["arguments"] = arguments
    request = urllib.request.Request(SERVICE + path, data=json.dumps(payload).encode("utf-8"), headers={{"Content-Type": "application/json"}})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({{}}))
    try:
        with opener.open(request, timeout=900) as reply:
            answer = json.loads(reply.read().decode("utf-8"))
    except OSError as error:
        print("The editor service did not answer: " + str(error))
        return 3
    print(answer.get("text", ""))
    return 1 if answer.get("is_error") else 0
'''


def write_clients(run_dir: str, plan: list[dict[str, Any]], port: int) -> str:
    """Write the shared client and one tiny launcher per trial; returns the launcher folder."""
    folder = os.path.join(run_dir, "t")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "_client.py"), "w", encoding="utf-8") as handle:
        handle.write(CLIENT_SOURCE.format(port=port))
    for row in plan:
        with open(os.path.join(folder, f"{row['id']}.py"), "w", encoding="utf-8") as handle:
            handle.write(f'import sys\nfrom _client import main\n\nsys.exit(main("{row["id"]}"))\n')
    return folder


def client_command(run_dir: str) -> str:
    """How an agent invokes the client, with ``{id}`` for the trial (forward slashes for any shell)."""
    return "python " + os.path.join(run_dir, "t").replace("\\", "/") + "/{id}.py"
