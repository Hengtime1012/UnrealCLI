"""``ucli setup`` and ``ucli uninstall``: connect a project to MCP clients in one command, and undo it exactly.

For Claude Code (the default), setup writes four things, each only if it is not there yet:

* the gateway (``ucli mcp``) as an MCP server in the project's ``.mcp.json``;
* the prompt hook (``ucli hook``) in ``.claude/settings.local.json``, and with ``--guard``
  the ``call_tool`` guard (``ucli guard``) next to it;
* the UnrealCLI plugin, enabled in the ``.uproject`` (plus ``AdditionalPluginDirectories``
  when the plugin is not inside the project);
* the route instruction in ``Config/DefaultGame.ini``, which the editor's MCP server sends
  to every client that connects to it directly.

Codex CLI, Cursor and Gemini CLI get the gateway in their project-level config when that
file already exists, Claude Desktop only in its user-level file; otherwise the exact entry is
printed. Client configs outside the project folder are written only with ``--user``. The one
other thing outside it: after a regular install (pipx, uv tool, pip), the project loads the
plugin from a per-user copy (``ucli.paths.assembled_plugin_dir``) that every project set up
from that install shares. Setup puts that copy together when it is missing or out of date
and lists the project in ``<cache>/plugin-projects.json``; it says so when it does.

Every change is shown as a diff before anything is written, and ``--dry-run`` stops there,
having written nothing anywhere. What was written, with each file's bytes from before, is
recorded in ``<Project>/Saved/UnrealCLI/setup.json``. ``ucli uninstall`` reads that record: a
file that nobody has touched since gets its old bytes back (or is deleted, if setup created
it); a file that was edited since loses UnrealCLI's entries and keeps everything else. The
record is data, not instructions: uninstall acts only on the files setup itself writes, and
only on a record written for the same project. It removes the shared plugin copy when no
listed project loads it any more.

Commands are written as an absolute Python with ``-m ucli``. When that Python cannot import
this copy of ``ucli`` by itself (a checkout that was never ``pip install -e``-ed), MCP
entries get ``PYTHONPATH`` and hooks a two-line bootstrap, so the setup works either way.
"""

from __future__ import annotations

import base64
import codecs
import copy
import difflib
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any, TextIO

from . import __version__
from .paths import DOCS_URL, default_db_path, find_project_file, project_data_dir, same_path

STATE_FILE = "setup.json"
STATE_VERSION = 1
DEFAULT_NAME = "unrealcli"
CLIENTS = ("claude", "codex", "cursor", "gemini", "desktop")
CLIENT_LABELS = {"claude": "Claude Code", "codex": "Codex CLI", "cursor": "Cursor", "gemini": "Gemini CLI", "desktop": "Claude Desktop"}
PLUGIN_NAME = "UnrealCLI"
PLUGIN_FILE = "UnrealCLI.uplugin"
GUARD_MATCHER = "^mcp__.+__call_tool$"  # Unreal's call_tool, through the gateway or connected directly
GUARD_TIMEOUT = 15
CODEX_TOOL_TIMEOUT = 600  # Codex stops a tool call after 60 s by default; editor work can take longer
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_INI_KEY_RE = re.compile(r"^\s*[+\-.!]?\s*Instructions\s*=", re.IGNORECASE)


class SetupError(RuntimeError):
    """Setup cannot go on (a bad option, a file it cannot read)."""


class _Skip(Exception):
    """One step cannot be done automatically; the message says what to do by hand."""


# -- how clients start ucli ----------------------------------------------------------------


@dataclass
class Launcher:
    """How a client starts this copy of ucli: an absolute Python, and whether it finds the package alone."""

    python: str
    package_root: str  # the folder that holds ucli/
    importable: bool

    # A client starts these commands with the project as the working folder, and Python would
    # put that folder first on its path: a ucli.py or a json.py in a project would then run on
    # every prompt. -P (Python 3.11 and newer, which setup requires) leaves the folder out.
    SAFE_PATH = "-P"

    def server(self, *args: str) -> tuple[str, list[str], dict[str, str]]:
        """``(command, args, env)`` for an MCP server entry."""
        env = {} if self.importable else {"PYTHONPATH": self.package_root}
        return self.python, [self.SAFE_PATH, "-m", "ucli", *args], env

    def hook(self, *args: str) -> tuple[str, list[str]]:
        """``(command, args)`` for a Claude Code command hook. Hooks have no ``env`` field, so a
        Python that cannot import ucli alone is handed the package's folder in a bootstrap."""
        if self.importable:
            return self.python, [self.SAFE_PATH, "-m", "ucli", *args]
        boot = f"import runpy, sys; sys.path.insert(0, {self.package_root!r}); runpy.run_module('ucli', run_name='__main__', alter_sys=True)"
        return self.python, [self.SAFE_PATH, "-c", boot, *args]


_PROBE = (
    "import os, sys\n"
    # The working folder is first on the path of `python -c`: drop it, so a ucli.py planted in
    # a shared temporary folder is never imported. Only what that Python has installed counts.
    "sys.path[:] = [p for p in sys.path if p]\n"
    "print('%d.%d' % sys.version_info[:2])\n"
    "try:\n"
    "    import ucli\n"
    "    print(os.path.dirname(os.path.dirname(os.path.abspath(ucli.__file__))))\n"
    "except Exception:\n"
    "    print('')\n"
)


def find_launcher(python: str | None = None) -> Launcher:
    """Check what ``python`` (default: this one) imports as ``ucli`` when a client starts it."""
    if python:
        import shutil

        python = os.path.abspath(shutil.which(python) or python)  # "py", "python3.12" or a path
    else:
        python = sys.executable
    if not python or not os.path.isfile(python):
        raise SetupError(f"cannot find the Python to run ucli with ({python or 'unknown'}); pass --python <path to python>")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
    try:
        # A neutral folder, and no PYTHON* settings: what a client's child process would see.
        # -B: the probe leaves no bytecode behind (a dry run writes nothing).
        done = subprocess.run([python, "-E", "-B", "-c", _PROBE], capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir(), env=env)
        lines = done.stdout.strip().splitlines() if done.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        lines = []
    if not lines:
        raise SetupError(f"{python} did not run; pass --python <path to a Python 3.11 or newer>")
    try:
        major, minor = (int(part) for part in lines[0].split("."))
    except ValueError:
        major, minor = 0, 0
    if (major, minor) < (3, 11):
        raise SetupError(f"{python} is Python {lines[0]}; UnrealCLI needs 3.11 or newer (pass --python)")
    found = lines[1] if len(lines) > 1 else ""
    same = bool(found) and os.path.normcase(os.path.abspath(found)) == os.path.normcase(root)
    return Launcher(python, root, same)


# -- options -------------------------------------------------------------------------------


@dataclass
class SetupOptions:
    project: str  # the .uproject, absolute
    clients: tuple[str, ...] = ("claude",)
    name: str = DEFAULT_NAME
    db: str | None = None
    mcp_url: str | None = None
    hook: bool = True
    plugin: bool = True
    instructions: bool = True
    guard: bool = False
    allow_reads: bool = False
    user: bool = False
    force: bool = False
    plugin_dir: str | None = None  # the folder that holds UnrealCLI.uplugin
    launcher: Launcher | None = None
    home: str | None = None  # user-level files live under this (default: the user's home)
    appdata: str | None = None  # Windows %APPDATA% (default: the environment's)

    @property
    def project_dir(self) -> str:
        return os.path.dirname(self.project)

    @property
    def db_path(self) -> str:
        return default_db_path(self.db, start=self.project_dir)


def resolve_project(project: str | None) -> str:
    """The ``.uproject`` named by ``--project`` (a file or its folder), or the one around the current folder."""
    if project:
        path = os.path.abspath(project)
        if os.path.isdir(path):
            found = find_project_file(path)
            if found is None or os.path.dirname(found) != path:
                raise SetupError(f"no .uproject in {path}")
            return found
        if not (os.path.isfile(path) and path.lower().endswith(".uproject")):
            raise SetupError(f"not a .uproject file: {path}")
        return path
    found = find_project_file()
    if found is None:
        raise SetupError("give --project <Game.uproject> (no .uproject in or above the current folder)")
    return found


def state_path(project: str) -> str:
    return os.path.join(project_data_dir(os.path.dirname(project)), STATE_FILE)


def user_paths(home: str | None = None, appdata: str | None = None) -> dict[str, str]:
    """Each client's user-level config file."""
    home = home or os.path.expanduser("~")
    if os.name == "nt":
        desktop = os.path.join(appdata or os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"), "Claude", "claude_desktop_config.json")
    elif sys.platform == "darwin":
        desktop = os.path.join(home, "Library", "Application Support", "Claude", "claude_desktop_config.json")
    else:
        desktop = os.path.join(home, ".config", "Claude", "claude_desktop_config.json")
    return {
        "codex": os.path.join(home, ".codex", "config.toml"),
        "cursor": os.path.join(home, ".cursor", "mcp.json"),
        "gemini": os.path.join(home, ".gemini", "settings.json"),
        "desktop": desktop,
    }


def project_paths(project_dir: str) -> dict[str, str]:
    """Each client's project-level config file (Claude Desktop has none)."""
    return {
        "claude": os.path.join(project_dir, ".mcp.json"),
        "codex": os.path.join(project_dir, ".codex", "config.toml"),
        "cursor": os.path.join(project_dir, ".cursor", "mcp.json"),
        "gemini": os.path.join(project_dir, ".gemini", "settings.json"),
    }


# -- reading and writing files as they are -----------------------------------------------------


def _decode(raw: bytes) -> tuple[str, bytes, str]:
    """``(encoding, byte order mark, text)``. Unknown bytes decode as Latin-1, which round-trips."""
    for bom, encoding in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(bom):
            try:
                return encoding, bom, raw[len(bom):].decode(encoding)
            except UnicodeDecodeError as error:
                raise SetupError(f"cannot read a file that starts as {encoding}: {error}") from None
    try:
        return "utf-8", b"", raw.decode("utf-8")
    except UnicodeDecodeError:
        return "latin-1", b"", raw.decode("latin-1")


def _read(path: str) -> bytes | None:
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise SetupError(f"cannot read {path}: {error}") from None


def _mode_for(path: str) -> int:
    """The permission bits a rewritten file gets on POSIX: its own, or for a new file what ``open`` would give."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        umask = os.umask(0o022)  # read the umask: setting it is the only way, so put it straight back
        os.umask(umask)
        return 0o666 & ~umask


def _write(path: str, data: bytes, private: bool = False) -> None:
    """Replace a file in one step, so a reader never sees half of it.

    On POSIX the file keeps its permissions (a temporary file is created readable by its owner
    only); ``private`` keeps it that way, for the record, which holds copies of user files.
    """
    directory = os.path.dirname(path)
    handle, temporary = tempfile.mkstemp(prefix=".ucli-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if os.name != "nt" and not private:
            os.chmod(temporary, _mode_for(path))
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def _make_dirs(directory: str) -> list[str]:
    """Create a folder and its missing parents; returns the folders created, outermost first."""
    missing = []
    current = os.path.abspath(directory)
    while not os.path.isdir(current):
        missing.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    for folder in reversed(missing):
        os.mkdir(folder)
    return list(reversed(missing))


def _indent_of(text: str) -> str | int:
    """The indentation a JSON file uses: a tab, or a number of spaces (2 when it cannot tell)."""
    for line in text.splitlines()[1:]:
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            lead = line[: len(line) - len(stripped)]
            return "\t" if lead.startswith("\t") else len(lead)
    return 2


def _json_text(data: Any, like: str) -> str:
    """``data`` as JSON in the style of ``like``: its indentation, line ends and final newline."""
    text = json.dumps(data, indent=_indent_of(like), ensure_ascii=False)
    newline = "\r\n" if "\r\n" in like else "\n"
    if newline != "\n":
        text = text.replace("\n", newline)
    return text + (newline if (not like or like.endswith(("\n", "\r"))) else "")


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _File:
    """One file a plan changes: its bytes before, its edits, and its bytes after."""

    def __init__(self, path: str, label: str) -> None:
        self.path = path
        self.label = label
        self.before = _read(path)
        self.encoding, self.bom, self.original = _decode(self.before) if self.before is not None else ("utf-8", b"", "")
        self.text = self.original
        self.data: Any = None
        self.edits: list[dict[str, Any]] = []

    @property
    def created(self) -> bool:
        return self.before is None

    def json(self) -> dict[str, Any]:
        """The file's JSON object, parsed once and then edited in place."""
        if self.data is None:
            if not self.original.strip():
                self.data = {}
            else:
                try:
                    self.data = json.loads(self.original)
                except ValueError as error:
                    raise _Skip(f"{self.label} is not plain JSON ({error}), so it was not edited") from None
                if not isinstance(self.data, dict):
                    raise _Skip(f"{self.label} does not hold a JSON object, so it was not edited")
        return self.data

    def after(self) -> bytes:
        if self.data is not None and self.edits:
            return self.bom + _json_text(self.data, self.original).encode(self.encoding)
        return self.bom + self.text.encode(self.encoding) if self.edits else (self.before or b"")


# -- JSON edits (recorded, so uninstall can undo them one by one) --------------------------


def _container(data: dict[str, Any], path: list[str], created: list[list[str]]) -> dict[str, Any]:
    """The object at ``path``, creating missing levels (and noting which)."""
    node: Any = data
    for depth, key in enumerate(path):
        if key not in node:
            node[key] = {}
            created.append(path[: depth + 1])
        node = node[key]
        if not isinstance(node, dict):
            raise _Skip(f"the {'.'.join(path[: depth + 1])} entry is not a JSON object")
    return node


def _set(file: _File, path: list[str], value: Any, force: bool, what: str) -> str:
    """Set ``path`` to ``value``: ``"added"``, ``"present"``, ``"replaced"``, or raise ``_Skip`` on a conflict."""
    data = file.json()
    created: list[list[str]] = []
    parent = _container(data, path[:-1], created)
    key = path[-1]
    previous = None
    if key in parent:
        if parent[key] == value:
            return "present"
        if not force:
            raise _Skip(f"{file.label} already has {what} named {key!r} with other settings; left as it is. "
                        "Pass --name to add UnrealCLI's under another name, or --force to replace it")
        previous = {"value": copy.deepcopy(parent[key])}
    parent[key] = copy.deepcopy(value)
    file.edits.append({"op": "set", "path": path, "value": value, "previous": previous, "created": created})
    return "replaced" if previous else "added"


def _append(file: _File, path: list[str], value: Any) -> None:
    """Add ``value`` to the list at ``path`` (created if missing)."""
    data = file.json()
    created: list[list[str]] = []
    parent = _container(data, path[:-1], created)
    key = path[-1]
    if key not in parent:
        parent[key] = []
        created.append(list(path))
    if not isinstance(parent[key], list):
        raise _Skip(f"the {'.'.join(path)} entry of {file.label} is not a list")
    parent[key].append(copy.deepcopy(value))
    file.edits.append({"op": "append", "path": path, "value": value, "created": created})


def _walk(data: Any, path: list[str]) -> Any:
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def _undo_json(data: dict[str, Any], edits: list[dict[str, Any]]) -> None:
    """Take UnrealCLI's entries back out, leaving whatever else was changed since."""
    for edit in reversed(edits):
        path = list(edit.get("path") or [])
        if edit["op"] == "set":
            parent = _walk(data, path[:-1])
            if isinstance(parent, dict) and path and parent.get(path[-1], object()) == edit["value"]:
                if edit.get("previous"):
                    parent[path[-1]] = edit["previous"]["value"]
                else:
                    del parent[path[-1]]
        elif edit["op"] == "append":
            items = _walk(data, path)
            if isinstance(items, list) and edit["value"] in items:
                items.remove(edit["value"])
        elif edit["op"] == "plugin_enabled":
            for plugin in data.get("Plugins") or []:
                if isinstance(plugin, dict) and str(plugin.get("Name", "")).lower() == PLUGIN_NAME.lower() and plugin.get("Enabled") is True:
                    if edit.get("previous"):
                        plugin["Enabled"] = edit["previous"]["value"]
                    else:
                        plugin.pop("Enabled", None)
        for created in sorted(edit.get("created") or [], key=len, reverse=True):
            parent = _walk(data, created[:-1])
            if isinstance(parent, dict) and parent.get(created[-1]) in ({}, []):
                del parent[created[-1]]


def _undo_text(text: str, edits: list[dict[str, Any]]) -> str:
    for edit in reversed(edits):
        if edit["op"] == "append_text":
            at = text.rfind(edit["text"])
            if at >= 0:
                text = text[:at] + text[at + len(edit["text"]):]
        elif edit["op"] == "insert_line":
            lines = text.splitlines(keepends=True)
            for index, line in enumerate(lines):
                if line == edit["line"]:
                    del lines[index]
                    break
            text = "".join(lines)
    return text


# -- the plan --------------------------------------------------------------------------------


@dataclass
class Plan:
    options: SetupOptions
    files: dict[str, _File] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)  # steps left to the user, with what to do
    done: list[str] = field(default_factory=list)  # steps already in place
    # The per-user plugin copy a regular install puts together, when the project is pointed at
    # it; whether it must be put together ("create": it is missing, "update": it is out of
    # date) and the project listed as one that loads it. Planning only reads: apply_plan does
    # both, and a dry run neither.
    plugin_copy: str | None = None
    assemble: str = ""
    register: bool = False
    # (file, what) for each entry that holds paths of this machine, for the note after the diffs,
    # and the plugin folder the .uproject is to list in AdditionalPluginDirectories.
    machine_paths: list[tuple[str, str]] = field(default_factory=list)
    listed_plugin: str | None = None

    def file(self, path: str, label: str | None = None) -> _File:
        key = os.path.normcase(os.path.abspath(path))
        if key not in self.files:
            self.files[key] = _File(os.path.abspath(path), label or self.label(path))
        return self.files[key]

    def label(self, path: str) -> str:
        """A path as shown: relative to the project (with forward slashes) when it is inside it."""
        if _inside(path, self.options.project_dir):
            return os.path.relpath(path, self.options.project_dir).replace(os.sep, "/")
        return os.path.abspath(path)

    def changes(self) -> list[_File]:
        return [file for file in self.files.values() if file.edits and file.after() != (file.before or b"")]


def _inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))]) == os.path.normcase(os.path.abspath(folder))
    except ValueError:  # another drive
        return False


def _server_command(options: SetupOptions) -> tuple[str, list[str], dict[str, str]]:
    assert options.launcher is not None
    args = ["mcp", "--project", options.project, "--db", options.db_path]
    if options.mcp_url:
        args += ["--mcp", options.mcp_url]
    return options.launcher.server(*args)


def _server_entry(options: SetupOptions, client: str) -> dict[str, Any]:
    command, args, env = _server_command(options)
    entry: dict[str, Any] = {"type": "stdio"} if client in ("claude", "cursor") else {}
    entry.update(command=command, args=args)
    if env:
        entry["env"] = env
    return entry


def _codex_block(options: SetupOptions) -> str:
    command, args, env = _server_command(options)
    # JSON string escapes are valid TOML basic strings.
    lines = [
        f"[mcp_servers.{options.name}]",
        f"command = {json.dumps(command, ensure_ascii=False)}",
        "args = [" + ", ".join(json.dumps(arg, ensure_ascii=False) for arg in args) + "]",
    ]
    if env:
        lines.append("env = { " + ", ".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in env.items()) + " }")
    lines.append(f"tool_timeout_sec = {CODEX_TOOL_TIMEOUT}")
    return "\n".join(lines) + "\n"


def _snippet(client: str, options: SetupOptions) -> str:
    if client == "codex":
        return _codex_block(options)
    return json.dumps({"mcpServers": {options.name: _server_entry(options, client)}}, indent=2, ensure_ascii=False) + "\n"


def _ucli_hooks(data: Any, event: str, sub: str) -> list[dict[str, Any]]:
    """The command hooks under ``event`` that run ``ucli <sub>`` in any form."""
    found = []
    groups = _walk(data, ["hooks", event]) if isinstance(data, dict) else None
    for group in groups if isinstance(groups, list) else []:
        for hook in (group.get("hooks") if isinstance(group, dict) else None) or []:
            if not isinstance(hook, dict):
                continue
            tokens = str(hook.get("command") or "").split() + [str(arg) for arg in hook.get("args") or [] if isinstance(arg, (str, int))]
            if sub in tokens and any("ucli" in token for token in tokens):
                found.append(hook)
    return found


def _other_settings(path: str) -> Any:
    """Claude Code settings setup never writes (the project's shared ``.claude/settings.json``, the
    user's own), read only to avoid a second copy of a hook. One that cannot be read counts as empty."""
    try:
        raw = _read(path)
        return json.loads(_decode(raw)[2]) if raw else {}
    except (ValueError, SetupError):
        return {}


def _claude(plan: Plan) -> None:
    options = plan.options
    servers = plan.file(project_paths(options.project_dir)["claude"])
    try:
        if _set(servers, ["mcpServers", options.name], _server_entry(options, "claude"), options.force, "an MCP server") == "present":
            plan.done.append(f"Claude Code: the {options.name!r} server is already in .mcp.json")
        else:
            plan.machine_paths.append((servers.path, f"{servers.label}: the {options.name!r} server (the Python it runs, --project and --db)"))
        direct = [
            name for name, entry in (servers.json().get("mcpServers") or {}).items()
            if name != options.name and isinstance(entry, dict) and re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?/mcp/?$", str(entry.get("url") or ""))
        ]
        if direct:
            plan.notes.append(f"Claude Code: .mcp.json also connects to the editor directly as {', '.join(repr(name) for name in direct)}. The gateway forwards "
                              "the same four tools, so you can remove that entry to avoid listing them twice.")
    except _Skip as skip:
        plan.notes.append(f"Claude Code: {skip}.")
    if not (options.hook or options.guard):
        return
    settings = plan.file(os.path.join(options.project_dir, ".claude", "settings.local.json"))
    shared = _other_settings(os.path.join(options.project_dir, ".claude", "settings.json"))
    # The user's own settings run in every session, this project's included: a hook there and one
    # here would both run, and the model would get each pack twice.
    user_settings = os.path.join(options.home or os.path.expanduser("~"), ".claude", "settings.json")
    personal = _other_settings(user_settings)
    # A graph is named only when the user chose one. Left to itself the hook finds the
    # project's graph from the session's folder, and falls back to the index the editor
    # plugin keeps when no snapshot has been built; naming a file would switch that off.
    chosen = ["--db", options.db_path] if options.db else []
    wanted = []
    if options.hook:
        command, args = options.launcher.hook("hook", *chosen)  # type: ignore[union-attr]
        wanted.append(("UserPromptSubmit", "hook", None, {"type": "command", "command": command, "args": args}, "the prompt hook"))
    if options.guard:
        command, args = options.launcher.hook("guard", *chosen, *(["--allow-reads"] if options.allow_reads else []))  # type: ignore[union-attr]
        wanted.append(("PreToolUse", "guard", GUARD_MATCHER, {"type": "command", "command": command, "args": args, "timeout": GUARD_TIMEOUT}, "the call_tool guard"))
    for event, sub, matcher, hook, label in wanted:
        try:
            mine = _ucli_hooks(settings.json(), event, sub)
            theirs = _ucli_hooks(shared, event, sub)
            if hook in mine:
                plan.done.append(f"Claude Code: {label} is already in .claude/settings.local.json")
            elif mine or theirs:
                where = ".claude/settings.local.json" if mine else ".claude/settings.json"
                plan.notes.append(f"Claude Code: {where} already runs ucli {sub} as a {event} hook, so no second one was added.")
            elif _ucli_hooks(personal, event, sub):
                plan.notes.append(f"Claude Code: your user settings ({user_settings}) already run ucli {sub} as a {event} hook in every session, "
                                  "so none was added to the project.")
            else:
                group: dict[str, Any] = {"matcher": matcher} if matcher else {}
                group["hooks"] = [hook]
                _append(settings, ["hooks", event], group)
                plan.machine_paths.append((settings.path, f"{settings.label}: {label} (the Python it runs; personal settings, not for a shared repository)"))
        except _Skip as skip:
            plan.notes.append(f"Claude Code: {skip}; add {label} by hand (see {DOCS_URL}clients.md).")


def _plugin_in_project(project_dir: str) -> str | None:
    """A copy of the UnrealCLI plugin inside the project's Plugins folder, if there is one."""
    root = os.path.join(project_dir, "Plugins")
    for folder, names, files in os.walk(root):
        if PLUGIN_FILE in files:
            return folder
        if os.path.relpath(folder, root).count(os.sep) >= 3:
            names[:] = []  # plugins sit a level or two down; do not crawl the whole tree
    return None


def _unreal(plan: Plan) -> bool:
    """Enable the plugin in the .uproject. Returns whether the plugin will be there for the instruction.

    Nothing is written here, the per-user plugin copy of a regular install included: its folder
    is known before it exists, and ``apply_plan`` puts it together when it writes the rest.
    """
    from .paths import PluginNotFound, plugin_dir, plugin_status, plugin_users

    options = plan.options
    inside = _plugin_in_project(options.project_dir)
    outside = None
    assembled = None  # plugin_status() of the per-user copy of a regular install, when the project is to load it
    if inside is None:
        if options.plugin_dir:
            try:
                outside = plugin_dir(options.plugin_dir)  # an explicit folder is only checked
            except PluginNotFound as error:
                plan.notes.append(f"Unreal: {error}. The plugin was not enabled; the gateway works without it.")
                return False
        else:
            status = plugin_status()
            if status["kind"] == "missing":
                plan.notes.append("Unreal: UnrealCLI's editor plugin was not found, so it was not enabled. "
                                  "Pass --plugin-dir <checkout>/plugin/UnrealCLI, or --no-plugin. The gateway works without it.")
                return False
            outside = status["path"]
            if status["kind"] == "installed":
                assembled = status
        if _inside(outside, os.path.join(options.project_dir, "Plugins")):
            outside = assembled = None  # the editor finds it there by itself
    project = plan.file(options.project)
    try:
        data = project.json()
        plugins = data.get("Plugins")
        entry = next((item for item in plugins or [] if isinstance(item, dict) and str(item.get("Name", "")).lower() == PLUGIN_NAME.lower()), None) if isinstance(plugins, list) else None
        if entry is None:
            _append(project, ["Plugins"], {"Name": PLUGIN_NAME, "Enabled": True})
        elif entry.get("Enabled") is not True:
            previous = {"value": entry["Enabled"]} if "Enabled" in entry else None
            entry["Enabled"] = True
            project.edits.append({"op": "plugin_enabled", "previous": previous})
        else:
            plan.done.append(f"Unreal: the {PLUGIN_NAME} plugin is already enabled in {project.label}")
        if outside is not None:
            # The project lists the folder that holds UnrealCLI/, as AdditionalPluginDirectories expects.
            parent = os.path.dirname(outside).replace("\\", "/")
            listed = data.get("AdditionalPluginDirectories")
            known = [os.path.normcase(os.path.normpath(os.path.join(options.project_dir, str(item)))) for item in listed or [] if isinstance(item, str)]
            if os.path.normcase(os.path.normpath(parent)) not in known:
                _append(project, ["AdditionalPluginDirectories"], parent)
                plan.machine_paths.append((project.path, f'{project.label}: "AdditionalPluginDirectories": ["{parent}"]'))
                plan.listed_plugin = outside
    except _Skip as skip:
        plan.notes.append(f"Unreal: {skip}; enable the {PLUGIN_NAME} plugin by hand (see {DOCS_URL}unreal-plugin.md).")
        return False
    if assembled is not None:
        plan.plugin_copy = assembled["path"]
        plan.assemble = "" if assembled["ready"] else ("update" if os.path.isdir(assembled["path"]) else "create")
        plan.register = not any(same_path(item, options.project) for item in plugin_users())
    return True


def _instruction(plan: Plan) -> None:
    from .project_instructions import INSTRUCTIONS_SECTION, ROUTE_INSTRUCTIONS

    ini = plan.file(os.path.join(plan.options.project_dir, "Config", "DefaultGame.ini"))
    text = ini.text
    newline = _newline(text) if text else "\n"
    wanted = f"Instructions={ROUTE_INSTRUCTIONS}"
    lines = text.splitlines(keepends=True)
    header = next((index for index, line in enumerate(lines) if line.strip().lower() == INSTRUCTIONS_SECTION.lower()), None)
    if header is None:
        block = ("" if not text or text.endswith(("\n", "\r")) else newline) + (newline if text else "") + f"{INSTRUCTIONS_SECTION}{newline}{wanted}{newline}"
        ini.text = text + block
        ini.edits.append({"op": "append_text", "text": block})
        return
    end = next((index for index in range(header + 1, len(lines)) if lines[index].lstrip().startswith("[")), len(lines))
    existing = [line for line in lines[header + 1:end] if _INI_KEY_RE.match(line)]
    if any(line.strip() == wanted for line in existing):
        plan.done.append("Unreal: the route instruction is already in Config/DefaultGame.ini")
        return
    if existing:
        plan.notes.append("Unreal: Config/DefaultGame.ini already has MCP project instructions, so they were left as they are. "
                          f"To have direct clients call the router first, add this sentence to them: {ROUTE_INSTRUCTIONS}")
        return
    at = end
    while at > header + 1 and not lines[at - 1].strip():
        at -= 1  # after the section's last setting, before the blank lines that end it
    if not lines[at - 1].endswith(("\n", "\r")):
        # Only the file's last line has no line end: the section ends the file, so the line
        # is appended, in the file's own style of no final newline.
        added = newline + wanted
        ini.text = text + added
        ini.edits.append({"op": "append_text", "text": added})
        return
    line = wanted + newline
    lines.insert(at, line)
    ini.text = "".join(lines)
    ini.edits.append({"op": "insert_line", "line": line})


def _toml_server(file: _File, options: SetupOptions) -> str:
    """Add the gateway to a Codex config.toml: ``"added"`` or ``"present"``, or raise ``_Skip``."""
    import tomllib

    try:
        data = tomllib.loads(file.text) if file.text.strip() else {}
    except tomllib.TOMLDecodeError as error:
        raise _Skip(f"{file.label} is not valid TOML ({error}), so it was not edited") from None
    existing = (data.get("mcp_servers") or {}).get(options.name) if isinstance(data.get("mcp_servers"), dict) else None
    block = _codex_block(options)
    if existing is not None:
        if existing == tomllib.loads(block)["mcp_servers"][options.name]:
            return "present"
        raise _Skip(f"{file.label} already has an MCP server named {options.name!r} with other settings; left as it is (pass --name to add UnrealCLI's under another name)")
    newline = _newline(file.text) if file.text else "\n"
    text = file.text
    lead = ("" if not text or text.endswith(("\n", "\r")) else newline) + (newline if text.strip() else "")
    added = lead + block.replace("\n", newline)
    file.text = text + added
    file.edits.append({"op": "append_text", "text": added})
    return "added"


def _other_client(plan: Plan, client: str) -> None:
    options = plan.options
    label = CLIENT_LABELS[client]
    project_file = project_paths(options.project_dir).get(client)
    user_file = user_paths(options.home, options.appdata)[client]
    if project_file and os.path.isfile(project_file):
        target = project_file
    elif options.user:
        target = user_file
    else:
        where = f"{plan.label(project_file)} (a project file, which does not exist yet)" if project_file else ""
        if client == "codex":
            where += " or " if where else ""
            where += f"{user_file}; the project file is read for trusted projects only"
        else:
            where = f"{where} or {user_file}" if where else user_file
        plan.notes.append(f"{label}: add this to {where}, or run setup again with --user to write the user-level file:\n{_snippet(client, options).rstrip()}")
        return
    file = plan.file(target)
    try:
        if client == "codex":
            state = _toml_server(file, options)
        else:
            state = _set(file, ["mcpServers", options.name], _server_entry(options, client), options.force, "an MCP server")
        if state == "present":
            plan.done.append(f"{label}: the {options.name!r} server is already in {file.label}")
        elif _inside(file.path, options.project_dir):
            plan.machine_paths.append((file.path, f"{file.label}: the {options.name!r} server (the Python it runs, --project and --db)"))
    except _Skip as skip:
        plan.notes.append(f"{label}: {skip}. The entry, to add by hand:\n{_snippet(client, options).rstrip()}")


def plan_setup(options: SetupOptions) -> Plan:
    """Work out every change in memory. Nothing is written here."""
    if not _NAME_RE.match(options.name):
        raise SetupError(f"--name must be letters, digits, '-' or '_' (got {options.name!r})")
    unknown = [client for client in options.clients if client not in CLIENTS]
    if unknown:
        raise SetupError(f"unknown client {unknown[0]!r}; choose from {', '.join(CLIENTS)}")
    if options.launcher is None:
        options.launcher = find_launcher()
    plan = Plan(options)
    for client in dict.fromkeys(options.clients):
        if client == "claude":
            _claude(plan)
        else:
            _other_client(plan, client)
    if options.plugin and _unreal(plan) and options.instructions:
        _instruction(plan)
    return plan


# -- previews, the record, and applying ----------------------------------------------------------


def _diff(label: str, before: bytes | None, after: bytes | None) -> str:
    def lines(raw: bytes | None) -> list[str]:
        if raw is None:
            return []
        text = _decode(raw)[2].replace("\r\n", "\n")
        return [line if line.endswith("\n") else line + "\n" for line in text.splitlines(keepends=True)]

    old = label if before is not None else f"{label} (new file)"
    new = label if after is not None else f"{label} (deleted)"
    return "".join(difflib.unified_diff(lines(before), lines(after), fromfile=old, tofile=new, n=2))


def _load_state(path: str) -> dict[str, Any] | None:
    raw = _read(path)
    if raw is None:
        return None
    try:
        state = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise SetupError(f"the setup record {path} is not readable JSON; remove UnrealCLI's entries by hand (see {DOCS_URL}clients.md)") from None
    changes = state.get("changes") if isinstance(state, dict) else None
    if not isinstance(changes, list) or not all(isinstance(change, dict) and isinstance(change.get("path"), str) for change in changes):
        raise SetupError(f"the setup record {path} is not one this version understands")
    return state


def _record_names(state: dict[str, Any], project: str) -> bool:
    """Was this record written for ``project``? One copied or moved here with the project was not."""
    named = state.get("project")
    return isinstance(named, str) and os.path.isabs(named) and same_path(named, project)


def _stored_path(path: str, project_dir: str) -> str:
    return os.path.relpath(path, project_dir).replace("\\", "/") if _inside(path, project_dir) else os.path.abspath(path)


def _real_path(stored: str, project_dir: str) -> str:
    return stored if os.path.isabs(stored) else os.path.normpath(os.path.join(project_dir, stored))


def _save_state(path: str, state: dict[str, Any]) -> None:
    _write(path, (json.dumps(state, indent=1) + "\n").encode("utf-8"), private=True)


def _plugin_copy_ready(plan: Plan) -> None:
    """Put the shared plugin copy together and list the project as one that loads it, as the plan says.

    Done before any project or client file is written, so a copy that cannot be made leaves them all as they were.
    """
    if not plan.plugin_copy:
        return
    from . import paths

    if plan.assemble:
        try:
            paths.plugin_dir()  # puts the copy together, or brings it up to date with this install
        except paths.PluginNotFound as error:
            raise SetupError(f"{error} No project or client file was changed.") from None
    if plan.register:
        try:
            paths.add_plugin_user(plan.options.project)
        except OSError as error:
            raise SetupError(f"cannot write {paths.plugin_users_path()} ({error}). Set UCLI_CACHE_DIR to a writable folder, or pass --plugin-dir. "
                             "No project or client file was changed.") from None


def apply_plan(plan: Plan, out: TextIO, dry_run: bool = False) -> int:
    """Show every change, then (unless ``dry_run``) write them and record each. Returns how many files changed.

    A real run first puts the shared plugin copy of a regular install together, when the plan
    says so (``_plugin_copy_ready``). A dry run writes nothing at all.
    """
    options = plan.options
    changes = plan.changes()
    for file in changes:
        out.write(_diff(file.label, file.before, file.after()) + "\n")
    record_path = state_path(options.project)
    state = _load_state(record_path) if changes else None
    if state is not None and not _record_names(state, options.project):
        replaced = "would be replaced" if dry_run else "is replaced"
        out.write(f"note: the setup record {record_path} was written for another project ({state.get('project') or 'not named'}). "
                  f"It {replaced} by a new one, so ucli uninstall undoes only what setup writes from now on.\n\n")
        state = None
    if dry_run:
        return len(changes)
    _plugin_copy_ready(plan)
    if not changes:
        return 0
    state = state or {"version": STATE_VERSION, "project": options.project, "changes": [], "created_dirs": []}
    state["written_by"] = f"ucli {__version__}"
    project_dir = options.project_dir
    for file in changes:
        created_dirs = _make_dirs(os.path.dirname(file.path))
        after = file.after()
        _write(file.path, after)
        state["changes"].append({
            "path": _stored_path(file.path, project_dir),
            "label": file.label,
            "created": file.created,
            "before": base64.b64encode(file.before).decode("ascii") if file.before is not None else None,
            "after_sha256": _sha(after),
            "kind": "json" if file.data is not None else "text",
            "edits": file.edits,
            "created_dirs": [_stored_path(folder, project_dir) for folder in created_dirs],
        })
        if not os.path.isdir(os.path.dirname(record_path)):
            state["created_dirs"] += [_stored_path(folder, project_dir) for folder in _make_dirs(os.path.dirname(record_path))]
        _save_state(record_path, state)
    return len(changes)


def _outside_lines(plan: Plan, dry_run: bool) -> list[str]:
    """What setup writes, or would write, outside the project folder for the shared plugin copy."""
    if not plan.plugin_copy:
        return []
    from .paths import plugin_users_path

    lines = []
    if plan.assemble == "create":
        lines.append(f"{'would put' if dry_run else 'put'} the UnrealCLI plugin together in {plan.plugin_copy}, "
                     "one copy for every project set up from this install")
    elif plan.assemble:
        lines.append(f"{'would bring' if dry_run else 'brought'} the UnrealCLI plugin copy in {plan.plugin_copy} up to date with this install; "
                     "every project set up from this install loads it")
    if plan.register:
        lines.append(f"{'would list' if dry_run else 'listed'} this project in {plugin_users_path()}, "
                     "so ucli uninstall can remove the copy once no project listed there loads it")
    return lines


def _machine_paths_note(plan: Plan, out: TextIO, dry_run: bool) -> None:
    """Say which of the entries written into the project hold paths of this machine, so nobody commits them for a team."""
    written = {os.path.normcase(file.path) for file in plan.changes()}
    entries = [(path, what) for path, what in plan.machine_paths if os.path.normcase(path) in written]
    if not entries:
        return
    held = "would hold" if dry_run else "hold"
    out.write(f"\nThese entries {held} paths that exist only on this machine. Keep them out of version control; "
              "each teammate runs ucli setup for their own:\n")
    out.write("".join(f"  - {what}\n" for _path, what in entries))
    if plan.listed_plugin and any(same_path(path, plan.options.project) for path, _what in entries):
        out.write(f"  To share the plugin through the repository instead, copy {plan.listed_plugin} into the project's Plugins folder "
                  "and run setup again (after ucli uninstall, if it already wrote these): it then only enables the plugin.\n")


def run_setup(options: SetupOptions, out: TextIO | None = None, dry_run: bool = False) -> int:
    """``ucli setup``: plan, show, write, and say what is left to do. Returns an exit status."""
    out = out or sys.stdout
    plan = plan_setup(options)
    clients = ", ".join(CLIENT_LABELS[client] for client in dict.fromkeys(options.clients)) or "no MCP client"
    out.write(f"UnrealCLI setup for {options.project} ({clients})\n\n")
    changed = apply_plan(plan, out, dry_run)
    for line in plan.done:
        out.write(f"Already in place: {line}.\n")
    for note in plan.notes:
        out.write(f"\nBy hand: {note}\n")
    outside = _outside_lines(plan, dry_run)
    if outside:
        out.write("\nOutside the project:\n" + "".join(f"  - {line}\n" for line in outside))
    _machine_paths_note(plan, out, dry_run)
    if dry_run:
        out.write(f"\nDry run: {changed} file(s) would change; nothing was written.\n")
        return 0
    if not changed:
        out.write("\nNothing to change.\n" if not (plan.notes or outside) else "\nNothing else to change.\n")
    else:
        out.write(f"\nWrote {changed} file(s). Undo it all with: ucli uninstall --project \"{options.project}\"\n")
    written = {os.path.normcase(file.path) for file in plan.changes()}
    steps = []
    if not os.path.isfile(options.db_path):
        steps.append(f"Build the project index once (a headless editor run, no window): ucli index --project \"{options.project}\"")
    if os.path.normcase(options.project) in written:
        steps.append("Restart the Unreal Editor so it loads the UnrealCLI plugin.")
    if os.path.normcase(project_paths(options.project_dir)["claude"]) in written:
        steps.append(f"Start Claude Code in {options.project_dir} and approve the {options.name!r} server when it asks.")
    if steps:
        out.write("Next:\n" + "".join(f"  - {step}\n" for step in steps))
    return 0


# -- uninstall -------------------------------------------------------------------------------


def _undone(record: dict[str, Any], current: bytes) -> bytes | None:
    """The file without UnrealCLI's entries, when it was edited since setup. None: delete it."""
    encoding, bom, text = _decode(current)
    edits = record.get("edits") or []
    if record.get("kind") == "json":
        try:
            data = json.loads(text) if text.strip() else {}
        except ValueError:
            raise _Skip(f"{record.get('label')} is no longer plain JSON; remove UnrealCLI's entries from it by hand") from None
        if isinstance(data, dict):
            _undo_json(data, edits)
        if record.get("created") and data == {}:
            return None
        return bom + _json_text(data, text).encode(encoding)
    text = _undo_text(text, edits)
    if record.get("created") and not text.strip():
        return None
    return bom + text.encode(encoding)


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _setup_files(project: str, home: str | None, appdata: str | None) -> tuple[set[str], list[str]]:
    """Every file setup itself can write for ``project`` (as ``_key`` keys), and the user-level ones among them."""
    project_dir = os.path.dirname(project)
    users = list(user_paths(home, appdata).values())
    files = [project, *project_paths(project_dir).values(), os.path.join(project_dir, ".claude", "settings.local.json"),
             os.path.join(project_dir, "Config", "DefaultGame.ini"), *users]
    return {_key(path) for path in files}, users


def _removable(folder: str, project_dir: str, user_files: list[str]) -> bool:
    """May uninstall remove this folder (when empty)? Only one inside the project, or one that holds a client's user-level file."""
    if _key(folder) == _key(project_dir):
        return False
    return _inside(folder, project_dir) or any(_inside(path, folder) for path in user_files)


def _folders(listed: Any, project_dir: str) -> list[str]:
    return [_real_path(folder, project_dir) for folder in listed if isinstance(folder, str)] if isinstance(listed, list) else []


def _release_plugin_copy(project: str, still_loads: bool, out: TextIO, dry_run: bool) -> None:
    """Take ``project`` off the list of projects that load the shared plugin copy, and remove the copy when none is left.

    Only a project that setup listed releases the copy, and every other listed project whose
    file still points at it keeps it (a project file that cannot be read keeps it too).
    ``still_loads``: whether this project's file, as uninstall leaves it, still points at it.
    """
    from . import paths

    folder = paths.assembled_plugin_dir()
    try:
        users = paths.plugin_users()
        if not any(same_path(item, project) for item in users):
            return  # setup never pointed this project at the copy
        others = [item for item in users if not same_path(item, project) and paths.uses_assembled_plugin(item)]
        keep = others + ([project] if still_loads else [])
        if keep:
            if not dry_run and keep != users:
                paths.save_plugin_users(keep)
            if others and not still_loads:
                loads = "project still loads" if len(others) == 1 else "projects still load"
                out.write(f"The shared plugin copy at {folder} stays: {len(others)} other {loads} it.\n")
            return
        if not paths.is_assembled_plugin(folder):
            if not dry_run:
                paths.save_plugin_users([])
            return
        if dry_run:
            out.write(f"Would also remove the shared plugin copy at {folder}: no other project set up from this install loads it.\n")
            return
        paths.save_plugin_users([])
        paths.remove_assembled_plugin()
    except OSError as error:
        out.write(f"By hand: the shared plugin copy at {folder} was left as it is ({error}). "
                  "Close any editor that loads it; delete the folder when no project uses it.\n")
        return
    out.write(f"Removed the shared plugin copy at {folder}: no other project set up from this install loads it "
              "(ucli index puts it back when it needs it).\n")


def run_uninstall(project: str, out: TextIO | None = None, dry_run: bool = False, home: str | None = None, appdata: str | None = None) -> int:
    """``ucli uninstall``: undo what the recorded setup runs wrote, newest first. Returns an exit status.

    The record is data, not instructions. One written for another project (copied or moved
    here with this one) is refused, and of the paths a record names only the files setup itself
    writes are touched: the project's own and the clients' user-level configs (``home`` and
    ``appdata`` locate those, as for setup). The shared plugin copy of a regular install goes
    when no project that setup pointed at it loads it any more.
    """
    from .paths import uses_assembled_plugin

    out = out or sys.stdout
    project = os.path.abspath(project)
    project_dir = os.path.dirname(project)
    record_path = state_path(project)
    state = _load_state(record_path)
    if state is None:
        out.write(f"No setup record at {record_path}, so there is nothing to undo. (Only what ucli setup recorded is removed.)\n")
        return 0
    if not _record_names(state, project):
        out.write(f"By hand: the setup record {record_path} was written for another project ({state.get('project') or 'not named'}), "
                  "so nothing was changed. If the project was moved or copied here, take UnrealCLI's entries out by hand "
                  f"({DOCS_URL}clients.md lists them), then delete the record.\n")
        return 1
    allowed, user_files = _setup_files(project, home, appdata)
    contents: dict[str, bytes | None] = {}
    where: dict[str, str] = {}
    folders: list[str] = []
    for record in reversed(state["changes"]):
        path = _real_path(record["path"], project_dir)
        key = _key(path)
        label = str(record.get("label") or path)
        if key not in allowed:
            out.write(f"By hand: the setup record names {path}, which ucli setup never writes, so it was left alone.\n")
            continue
        current = contents[key] if key in contents else _read(path)
        if current is None:
            if not record.get("created"):
                out.write(f"{label} is gone, so it was not restored.\n")
            continue
        edited = _sha(current) != record.get("after_sha256")
        try:
            if edited:
                new = _undone(record, current)
            else:
                new = None if record.get("created") else base64.b64decode(str(record.get("before") or ""), validate=True)
        except _Skip as skip:
            out.write(f"By hand: {skip}.\n")
            continue
        except (ValueError, TypeError, KeyError, AttributeError):  # an entry that is not one setup wrote
            out.write(f"By hand: the setup record's entry for {label} cannot be read, so the file was left alone.\n")
            continue
        if edited:
            out.write(f"{label} was edited after setup: only UnrealCLI's entries are taken out.\n")
        if new != current:
            out.write(_diff(label, current, new) + "\n")
        contents[key] = new
        where[key] = path
        folders += _folders(record.get("created_dirs"), project_dir)
    mine = _key(project)
    if mine in contents:
        still_loads = contents[mine] is not None and uses_assembled_plugin(project, contents[mine])
    else:
        still_loads = uses_assembled_plugin(project)
    if dry_run:
        _release_plugin_copy(project, still_loads, out, dry_run=True)
        out.write("Dry run: nothing was changed.\n")
        return 0
    for key, data in contents.items():
        path = where[key]
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        elif data != _read(path):
            _write(path, data)
    os.remove(record_path)
    folders += _folders(state.get("created_dirs"), project_dir)
    for folder in sorted({folder for folder in folders if _removable(folder, project_dir, user_files)}, key=len, reverse=True):
        try:
            os.rmdir(folder)  # only when empty: whatever else is in it stays
        except OSError:
            pass
    out.write(f"Undid {len(contents)} file(s) that ucli setup had changed.\n")
    _release_plugin_copy(project, still_loads, out, dry_run=False)
    return 0
