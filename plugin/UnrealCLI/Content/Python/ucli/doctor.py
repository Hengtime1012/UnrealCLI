"""``ucli doctor``: is everything in place, and what to do about what is not.

Every check gives one line of result, and one line of fix when something is wrong. A
check that fails names something UnrealCLI cannot work without here; a warning names an
optional piece that is not set up (the prompt hook, a running editor, the route
instruction). Nothing is changed: the doctor reads files, and asks an editor's MCP
server, when one answers, to say who it is.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import socket
import sys
from dataclasses import dataclass, field
from typing import Any

from .paths import DOCS_URL

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
MIN_PYTHON = (3, 11)
MIN_ENGINE = (5, 9)
ROUTER_TOOLSET = "unrealcli.Router"
# The sentence `ucli setup` writes into a project's MCP instructions, and where it goes.
from .project_instructions import INSTRUCTIONS_SECTION as MCP_SETTINGS_SECTION  # noqa: E402
from .project_instructions import ROUTE_INSTRUCTIONS as ROUTE_INSTRUCTION  # noqa: E402
_HOOK_COMMAND = re.compile(r"(?:^|[\s\"'/\\])ucli(?:\.exe)?[\"']?\s+hook(?:\s|$)|-m\s+ucli\s+hook(?:\s|$)", re.IGNORECASE)
_OPTIONAL_EDITOR = "only ucli index --mcp, ucli call, ucli py and the in-editor router need it"


@dataclass
class Check:
    id: str
    label: str
    status: str
    result: str
    fix: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "status": self.status, "result": self.result, "fix": self.fix or None}
        if self.data:
            out["data"] = self.data
        return out


# -- helpers --------------------------------------------------------------------------------


def engine_version(engine_root: str) -> dict[str, Any] | None:
    """The version an engine install reports in ``Engine/Build/Build.version``, or None."""
    try:
        with open(os.path.join(engine_root, "Engine", "Build", "Build.version"), encoding="utf-8-sig") as handle:
            data = json.load(handle)
        parts = (int(data["MajorVersion"]), int(data["MinorVersion"]), int(data.get("PatchVersion") or 0))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return {"version": list(parts), "text": ".".join(str(part) for part in parts), "changelist": data.get("Changelist"), "branch": str(data.get("BranchName") or "")}


def _leading_version(text: str) -> tuple[int, int] | None:
    match = re.match(r"\s*(\d+)\.(\d+)", str(text or ""))
    return (int(match.group(1)), int(match.group(2))) if match else None


def _age(stamp: str) -> str:
    """``built 3 days ago`` from an ISO time, or the raw text when it cannot be read."""
    try:
        when = datetime.datetime.fromisoformat(str(stamp))
    except ValueError:
        return f"built {stamp}" if stamp else "build time unknown"
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    seconds = (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"built {count} {unit}{'' if count == 1 else 's'} ago"
    return "built just now"


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """Does anything accept a connection there? A closed port on this machine answers at once."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def graph_summary(path: str) -> dict[str, Any]:
    """What a graph file says about itself. Raises ``sqlite3.Error`` for a file that is not one."""
    from .graph.store import Graph

    graph = Graph(path, readonly=True)
    try:
        return {
            "schema": graph.get_meta("schema_version"),
            "built": str(graph.get_meta("generated_at") or ""),
            "engine": str(graph.get_meta("engine_version") or ""),
            "source": str(graph.get_meta("source") or ""),
            "toolsets": graph.count("toolset"),
            "tools": graph.count("tool"),
            "assets": graph.count("asset"),
            "level_actors": graph.count("actor"),
            "skills": graph.count("skill"),
        }
    finally:
        graph.close()


def _shown(tokens: list[str]) -> str:
    """An exec-form hook as one line: words with spaces quoted, a ``-c`` bootstrap shortened."""
    words = []
    for index, token in enumerate(tokens):
        if index and tokens[index - 1] == "-c" and len(token) > 40:
            token = token[:37] + "..."
        words.append(f'"{token}"' if not token or any(char.isspace() for char in token) else token)
    return " ".join(words)


def hook_entries(settings: Any) -> list[tuple[str, str]]:
    """``(command as shown, program)`` for each ``UserPromptSubmit`` hook in Claude Code settings that runs ``ucli hook``.

    A hook is a shell string in ``command``, or, in the exec form ``ucli setup`` writes, a
    program in ``command`` with its arguments in ``args``: ``<python> -m ucli hook``, or
    ``<python> -c <bootstrap that runs ucli> hook`` for a Python that cannot import ucli alone.
    """
    found = []
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    groups = hooks.get("UserPromptSubmit") if isinstance(hooks, dict) else None
    for group in groups if isinstance(groups, list) else []:
        entries = group.get("hooks") if isinstance(group, dict) else None
        for entry in entries if isinstance(entries, list) else []:
            command = entry.get("command") if isinstance(entry, dict) else None
            if not isinstance(command, str) or not command.strip():
                continue
            args = entry.get("args")
            if isinstance(args, list) and args:
                tokens = [command, *(str(arg) for arg in args if isinstance(arg, (str, int)))]
                # The rule setup uses to avoid adding a second hook: "hook" among the arguments, and ucli named.
                if _HOOK_COMMAND.search(" ".join(tokens)) or ("hook" in tokens[1:] and any("ucli" in token.lower() for token in tokens)):
                    found.append((_shown(tokens), command))
            elif _HOOK_COMMAND.search(command):
                found.append((command, _first_word(command)))
    return found


def hook_commands(settings: Any) -> list[str]:
    """The ``UserPromptSubmit`` hook commands in Claude Code settings that run ``ucli hook``, as shown."""
    return [shown for shown, _program in hook_entries(settings)]


def _first_word(command: str) -> str:
    text = command.strip()
    if text[:1] in ('"', "'"):
        end = text.find(text[0], 1)
        return text[1:end] if end > 0 else text[1:]
    return text.split()[0] if text else ""


def instruction_names_router(ini_text: str) -> bool:
    """Do the project's MCP settings carry an ``Instructions`` value that names the router toolset?"""
    section = ""
    for raw in ini_text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line
            continue
        if section.lower() != MCP_SETTINGS_SECTION.lower() or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lstrip("+-.!").lower() == "instructions" and ROUTER_TOOLSET.lower() in value.lower():
            return True
    return False


def router_plugin_loaded(uproject: str) -> bool | None:
    """Does the project load the UnrealCLI plugin? None when the project file cannot be read."""
    try:
        with open(uproject, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for entry in data.get("Plugins") or []:
        if isinstance(entry, dict) and str(entry.get("Name", "")).lower() == "unrealcli":
            return bool(entry.get("Enabled", True))
    project_dir = os.path.dirname(uproject)
    folders = [os.path.join(project_dir, "Plugins")]
    folders += [os.path.join(project_dir, str(folder)) for folder in data.get("AdditionalPluginDirectories") or [] if isinstance(folder, str)]
    for folder in folders:
        # The plugin is enabled by default wherever the project finds it.
        for root, dirs, names in os.walk(folder):
            if "UnrealCLI.uplugin" in names:
                return True
            if root.count(os.sep) - folder.count(os.sep) >= 3:
                dirs[:] = []
    return False


# -- the checks ------------------------------------------------------------------------------


def check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info[:2] >= MIN_PYTHON:
        return Check("python", "Python", OK, f"Python {version} ({sys.executable})")
    return Check(
        "python", "Python", FAIL, f"Python {version}: UnrealCLI needs Python 3.11 or newer",
        "run ucli with Python 3.11+ (the editor's own works: <Engine>/Engine/Binaries/ThirdParty/Python3/Win64/python.exe -m ucli)",
    )


def check_plugin() -> Check:
    from .paths import plugin_status

    status = plugin_status()
    if status["kind"] == "checkout":
        return Check("plugin", "plugin", OK, f"{status['path']} (this checkout)", data=status)
    if status["kind"] == "installed":
        when = "" if status["ready"] else ", on first use"
        return Check("plugin", "plugin", OK, f"{status['path']} (put together from this install's copy of the plugin files{when})", data=status)
    return Check(
        "plugin", "plugin", FAIL, "this install carries no copy of the Unreal plugin, so ucli index --project and ucli sandbox cannot run",
        "reinstall UnrealCLI from a current release, run it from a checkout (pip install -e .), or pass --plugin-dir <checkout>/plugin/UnrealCLI",
        data=status,
    )


def check_project(explicit: str | None, cwd: str) -> tuple[str | None, Check]:
    from .paths import ProjectNotFound, find_project_file, project_argument
    from .ue.engine import project_engine_association

    if explicit:
        try:
            project = project_argument(explicit)
        except ProjectNotFound as error:
            return None, Check("project", "project", FAIL, str(error), "pass the path of the project's .uproject file")
    else:
        project = find_project_file(cwd)
        if project is None:
            return None, Check(
                "project", "project", WARN, f"no .uproject in {cwd} or the folders above it", "run ucli doctor in the project's folder, or pass --project <Game.uproject>"
            )
    try:
        association = project_engine_association(project)
    except (OSError, ValueError, AttributeError) as error:
        return project, Check("project", "project", FAIL, f"cannot read {project}: {error}", "a .uproject file must be valid JSON: fix it, or open the project in the editor once")
    return project, Check("project", "project", OK, f"{project} (EngineAssociation {association or 'not set'})", data={"path": project, "engine_association": association})


def check_engine(project: str | None) -> tuple[dict[str, Any] | None, Check]:
    from .ue.engine import EngineNotFound, find_engine_root

    if not project and not os.environ.get("UCLI_ENGINE"):
        return None, Check("engine", "engine", SKIP, "no project here, so no engine to look for")
    fix = "install Unreal Engine 5.9 or newer, or set UCLI_ENGINE to its root folder (ucli index also takes --engine)"
    try:
        root = find_engine_root(project, None)
    except EngineNotFound as error:
        # What was looked for and where, without the error's own advice: doctor takes no --engine.
        return None, Check("engine", "engine", FAIL, error.searched() if (error.association or error.tried) else str(error), fix)
    except (OSError, ValueError) as error:
        return None, Check("engine", "engine", FAIL, f"cannot read the project's engine association: {error}", fix)
    version = engine_version(root)
    if version is None:
        result = f"{root}: Engine/Build/Build.version is missing or unreadable, so the version is unknown"
        return {"root": root}, Check("engine", "engine", WARN, result, "check that this is an Unreal Engine 5.9 or newer install", data={"root": root})
    info = {"root": root, **version}
    if tuple(version["version"][:2]) < MIN_ENGINE:
        result = f"{root} is Unreal Engine {version['text']}: UnrealCLI needs 5.9 or newer (its MCP server and Toolset Registry)"
        return info, Check("engine", "engine", FAIL, result, "open the project with Unreal Engine 5.9 or newer, or set UCLI_ENGINE to such an engine", data=info)
    changelist = f", changelist {version['changelist']}" if version.get("changelist") else ""
    return info, Check("engine", "engine", OK, f"Unreal Engine {version['text']}{changelist} at {root}", data=info)


def check_graph(project: str | None, cwd: str, engine: dict[str, Any] | None) -> Check:
    import sqlite3

    from . import __version__
    from .graph.store import SCHEMA_VERSION
    from .paths import default_db_path, find_project_dir

    start = os.path.dirname(project) if project else cwd
    path = default_db_path(None, start=start)
    if os.environ.get("UCLI_DB"):
        chosen = "set by UCLI_DB"
    elif find_project_dir(start):
        chosen = "the project's graph"
    else:
        chosen = "no project here, so ./.ucli"
    build = f'ucli index --project "{project}"' if project else "ucli index --project <Game.uproject>  (or: ucli index --mcp)"
    if not os.path.isfile(path):
        result = f"no knowledge graph at {path}, the one the hook would read from here ({chosen})"
        return Check("graph", "graph", FAIL, result, f"build it: {build}  (to look around first: ucli demo)", data={"path": path})
    try:
        info = graph_summary(path)
    except sqlite3.Error as error:
        return Check("graph", "graph", FAIL, f"{path} is not a readable knowledge graph ({error})", f"rebuild it with {build}", data={"path": path})
    data = {"path": path, **info}
    if str(info["schema"]) != str(SCHEMA_VERSION):
        result = f"{path} has graph schema {info['schema']}, and ucli {__version__} reads schema {SCHEMA_VERSION}"
        return Check("graph", "graph", FAIL, result, f"rebuild it with {build}", data=data)
    if not info["tools"]:
        result = f"{path} holds no tools: the editor it was built from reported no toolsets"
        return Check("graph", "graph", FAIL, result, f"enable the Toolset Registry and All Toolsets plugins, then rebuild it with {build}", data=data)
    engine_text = info["engine"] or "an unknown engine"
    result = f"{path}: {info['toolsets']:,} toolsets, {info['tools']:,} tools, {info['assets']:,} assets; engine {engine_text}; {_age(info['built'])}; schema {info['schema']}"
    built_with = _leading_version(info["engine"])
    uses = tuple(engine["version"][:2]) if engine and engine.get("version") else None
    if built_with and uses and built_with != uses:
        return Check("graph", "graph", WARN, result + f" (the project now uses {uses[0]}.{uses[1]})", f"rebuild it so it matches the engine: {build}", data=data)
    return Check("graph", "graph", OK, result, data=data)


def check_hook(project: str | None, cwd: str, home: str) -> Check:
    folders: list[str] = []
    for folder in (os.path.dirname(project) if project else None, cwd):
        if folder and os.path.abspath(folder) not in folders:
            folders.append(os.path.abspath(folder))
    places = [os.path.join(folder, ".claude", name) for folder in folders for name in ("settings.json", "settings.local.json")]
    user_settings = os.path.join(home, ".claude", "settings.json")
    if user_settings not in places:
        places.append(user_settings)
    found: list[tuple[str, str, str]] = []  # (settings file, command as shown, program)
    unreadable: list[str] = []
    for path in places:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as handle:
                settings = json.load(handle)
        except (OSError, ValueError) as error:
            unreadable.append(f"{path} ({error})")
            continue
        found.extend((path, command, program) for command, program in hook_entries(settings))
    if os.environ.get("UCLI_HOOK", "").lower() in ("off", "0", "false"):
        return Check("hook", "Claude Code hook", WARN, "UCLI_HOOK=off is set in this environment, so the hook stays silent", "unset UCLI_HOOK to turn the hook back on")
    named = f'"{project}"' if project else "<Game.uproject>"
    setup_command = f"ucli setup --project {named}"
    # A session in the project reads its .claude settings and the user's: two hooks there send each pack twice.
    session = [item for item in found if os.path.dirname(os.path.dirname(item[0])) == folders[0] or item[0] == user_settings]
    if len(session) > 1:
        listed = "; ".join(f"`{command}` ({path})" for path, command, _program in session)
        return Check(
            "hook", "Claude Code hook", WARN, f"{len(session)} UserPromptSubmit hooks run ucli hook, so each pack can reach the model more than once: {listed}",
            "keep one: remove the others from those settings files", data={"hooks": [{"settings": path, "command": command} for path, command, _program in session]},
        )
    if found:
        path, command, program = found[0]
        name = os.path.basename(program).lower()
        if name in ("ucli", "ucli.exe") and not os.path.isabs(program) and shutil.which(program) is None:
            return Check(
                "hook", "Claude Code hook", WARN, f"{path} runs `{command}`, but `{program}` is not on PATH here, so the hook would do nothing",
                "install UnrealCLI so the ucli command exists (pipx install, uv tool install or pip install -e .), or put the full path to ucli in the command",
                data={"settings": path, "command": command},
            )
        if os.path.isabs(program) and not (os.path.isfile(program) or (os.name == "nt" and os.path.isfile(program + ".exe"))):
            return Check(
                "hook", "Claude Code hook", WARN, f"{path} runs `{command}`, but {program} does not exist any more, so the hook does nothing",
                f"point the entry at a Python that has UnrealCLI; if ucli setup wrote it, run ucli uninstall --project {named}, then {setup_command} with that Python",
                data={"settings": path, "command": command},
            )
        scope = " (user settings: it runs in every session)" if path == user_settings else ""
        return Check("hook", "Claude Code hook", OK, f"UserPromptSubmit runs `{command}` ({path}){scope}", data={"settings": path, "command": command})
    if unreadable:
        return Check("hook", "Claude Code hook", WARN, f"cannot read {unreadable[0]}", "Claude Code ignores a settings file it cannot parse: fix its JSON")
    return Check(
        "hook", "Claude Code hook", WARN, f"no UserPromptSubmit hook runs ucli hook (looked in {folders[0]}{os.sep}.claude and your user settings)",
        f"run: {setup_command}  (it adds the hook to .claude/settings.local.json; --dry-run shows the change first)", data={"looked_in": places},
    )


def check_editor(project: str | None, timeout: float = 5.0) -> Check:
    from .mcp.client import McpClient, McpError, check_url
    from .ue.engine import EditorNotRunning, default_mcp_url

    try:
        url = default_mcp_url(project)
    except EditorNotRunning as error:
        return Check("editor", "editor MCP server", WARN, str(error), f"open this project in the editor ({_OPTIONAL_EDITOR})")
    try:
        parts = check_url(url)
    except McpError as error:
        return Check("editor", "editor MCP server", WARN, str(error), "set UCLI_MCP_URL to the editor's MCP address on this machine")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if not port_open(parts.hostname or "127.0.0.1", port):
        return Check("editor", "editor MCP server", WARN, f"nothing answers at {url}", f"open the project in Unreal Editor 5.9 or newer ({_OPTIONAL_EDITOR})", data={"url": url})
    client = McpClient(url, timeout=timeout)
    try:
        client.initialize()
        info, instructions = dict(client.server_info), client.instructions
    except McpError as error:
        result = f"something listens at {url} but does not answer as an MCP server ({error})"
        return Check("editor", "editor MCP server", WARN, result, "check UCLI_MCP_URL, or the editor's MCP port", data={"url": url})
    finally:
        client.close()
    named = ROUTER_TOOLSET in (instructions or "")
    label = " ".join(part for part in (str(info.get("name") or "an MCP server"), str(info.get("version") or "")) if part)
    note = "; its project instructions name unrealcli.Router" if named else ""
    return Check("editor", "editor MCP server", OK, f"{label} answers at {url}{note}", data={"url": url, "server": info, "instructions_name_router": named})


def check_route_instruction(project: str | None) -> Check:
    if not project:
        return Check("instructions", "route instruction", SKIP, "no project here")
    ini = os.path.join(os.path.dirname(project), "Config", "DefaultGame.ini")
    try:
        with open(ini, encoding="utf-8-sig", errors="replace") as handle:
            text = handle.read()
    except OSError:
        text = ""
    loaded = router_plugin_loaded(project)
    if instruction_names_router(text):
        if loaded is False:
            return Check(
                "instructions", "route instruction", WARN, f"{ini} tells MCP clients to call unrealcli.Router first, but the project does not load the UnrealCLI plugin",
                f'enable the plugin: ucli setup --project "{project}" does it, or add {{"Name": "UnrealCLI", "Enabled": true}} to Plugins in the .uproject '
                f"(see {DOCS_URL}unreal-plugin.md)", data={"ini": ini, "plugin_loaded": loaded},
            )
        return Check("instructions", "route instruction", OK, f"{ini} tells MCP clients to call unrealcli.Router first", data={"ini": ini, "plugin_loaded": loaded})
    return Check(
        "instructions", "route instruction", WARN, f"{ini} does not tell MCP clients about unrealcli.Router (optional: only the in-editor router uses it)",
        f"add under {MCP_SETTINGS_SECTION} in {ini}: Instructions={ROUTE_INSTRUCTION}", data={"ini": ini, "plugin_loaded": loaded},
    )


def run_checks(project: str | None = None, cwd: str | None = None, home: str | None = None, mcp_timeout: float = 5.0) -> list[Check]:
    """Every check, in the order a new user meets the pieces."""
    cwd = os.path.abspath(cwd or os.getcwd())
    home = home or os.path.expanduser("~")
    checks = [check_python(), check_plugin()]
    found, project_check = check_project(project, cwd)
    checks.append(project_check)
    engine, engine_check = check_engine(found)
    checks.append(engine_check)
    checks.append(check_graph(found, cwd, engine))
    checks.append(check_hook(found, cwd, home))
    checks.append(check_editor(found, mcp_timeout))
    checks.append(check_route_instruction(found))
    return checks


# -- output ----------------------------------------------------------------------------------


def summary(checks: list[Check]) -> str:
    fails = sum(1 for check in checks if check.status == FAIL)
    warnings = sum(1 for check in checks if check.status == WARN)
    if not fails and not warnings:
        return "Everything is in place."
    parts = []
    if fails:
        parts.append(f"{fails} thing{'' if fails == 1 else 's'} to fix")
    if warnings:
        parts.append(f"{warnings} warning{'' if warnings == 1 else 's'} (optional pieces)")
    return ", ".join(parts) + "." + (" ucli demo works without any of it." if fails else "")


def render_text(checks: list[Check]) -> str:
    from . import __version__

    width = max(len(check.label) for check in checks)
    lines = [f"ucli doctor (ucli {__version__})", ""]
    for check in checks:
        mark = "FAIL" if check.status == FAIL else check.status
        lines.append(f"  {mark:4}  {check.label:{width}}  {check.result}")
        if check.fix and check.status in (FAIL, WARN):
            lines.append(f"  {'':4}  {'':{width}}  fix: {check.fix}")
    lines += ["", summary(checks)]
    return "\n".join(lines)


def as_json(checks: list[Check]) -> dict[str, Any]:
    from . import __version__

    return {
        "ucli": __version__,
        "ok": not any(check.status == FAIL for check in checks),
        "fails": sum(1 for check in checks if check.status == FAIL),
        "warnings": sum(1 for check in checks if check.status == WARN),
        "checks": [check.as_dict() for check in checks],
    }
