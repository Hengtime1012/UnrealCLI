"""Finding the Unreal Engine install and running editors."""

from __future__ import annotations

import json
import os
import sys

from ..mcp.client import DEFAULT_URL


class EngineNotFound(RuntimeError):
    """No engine was found. The message says what to pass; ``association`` and ``tried`` say what was looked for, and where."""

    def __init__(self, message: str, association: str = "", tried: list[str] | None = None) -> None:
        super().__init__(message)
        self.association = association
        self.tried = list(tried or [])

    def searched(self) -> str:
        """The search alone, without the advice: for a caller whose own options differ (``ucli doctor``)."""
        return f"could not find Unreal Engine {self.association or '(unknown version)'} (tried: {', '.join(self.tried) or 'nothing'})"


class EditorNotRunning(RuntimeError):
    """Editors are running, but none of them has the wanted project open."""


def project_engine_association(uproject: str) -> str:
    with open(uproject, encoding="utf-8-sig") as handle:
        return str(json.load(handle).get("EngineAssociation") or "")


def _registry_builds() -> dict[str, str]:
    """Engine roots Windows knows about: installed versions and registered source builds."""
    found: dict[str, str] = {}
    if os.name != "nt":
        return found
    import winreg

    for hive, path in (
        (winreg.HKEY_CURRENT_USER, r"Software\Epic Games\Unreal Engine\Builds"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EpicGames\Unreal Engine"),
    ):
        try:
            with winreg.OpenKey(hive, path) as key:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(key, index)
                        found.setdefault(str(name), str(value))
                        index += 1
                    except OSError:
                        break
                index = 0
                while True:
                    try:
                        version = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(key, version) as sub:
                            found.setdefault(version, str(winreg.QueryValueEx(sub, "InstalledDirectory")[0]))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def find_engine_root(uproject: str | None = None, explicit: str | None = None) -> str:
    """The engine root for a project: an explicit path, ``UCLI_ENGINE``, or the project's association."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("UCLI_ENGINE"):
        candidates.append(os.environ["UCLI_ENGINE"])
    association = project_engine_association(uproject) if uproject else ""
    builds = _registry_builds()
    if association and association in builds:
        candidates.append(builds[association])
    if association and os.name == "nt":
        candidates.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Epic Games", f"UE_{association}"))
    for root in candidates:
        if root and os.path.isfile(editor_cmd(root)):
            return os.path.normpath(root)
    raise EngineNotFound(
        f"could not find Unreal Engine {association or '(unknown version)'}; pass --engine <root> or set UCLI_ENGINE "
        f"(tried: {', '.join(candidates) or 'nothing'})",
        association,
        candidates,
    )


def editor_cmd(engine_root: str) -> str:
    """Path of the console editor executable under an engine root."""
    if os.name == "nt":
        return os.path.join(engine_root, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe")
    platform = "Mac" if sys.platform == "darwin" else "Linux"
    return os.path.join(engine_root, "Engine", "Binaries", platform, "UnrealEditor-Cmd")


def _process_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


_PROJECT_KEYS = ("project", "project_name", "projectName")


def _plain(path: str) -> str:
    return str(path or "").strip().lower().replace("\\", "/").rstrip("/")


def _project_folder(path: str) -> str:
    """A project folder from a ``.uproject`` path or a folder path (normalized for comparison)."""
    path = _plain(path)
    return path.rsplit("/", 1)[0] if path.endswith(".uproject") else path


def _project_name(path: str) -> str:
    name = _plain(path).rsplit("/", 1)[-1]
    return name[: -len(".uproject")] if name.endswith(".uproject") else name


def same_project(recorded: str, wanted: str) -> bool:
    """Does a project named in an instance record (a path or a bare name) mean ``wanted``?

    Two paths must be the same project folder: two checkouts of one game are different
    projects. A bare name can only be compared by name.
    """
    if not _plain(recorded) or not _plain(wanted):
        return False
    if "/" in _plain(recorded) and "/" in _plain(wanted):
        return _project_folder(recorded) == _project_folder(wanted)
    return _project_name(recorded) == _project_name(wanted)


def running_instances() -> list[dict[str, str]]:
    """Running editors from the engine's own instance registry, newest first.

    Unreal Engine 5.9 keeps one JSON file per running instance under
    ``%LOCALAPPDATA%/UnrealEngine/Instances``. Files are only read here, never removed.
    Each entry has ``projects`` (what the record names), ``url`` (its MCP URL, or empty)
    and ``started``.
    """
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    directory = os.path.join(base, "UnrealEngine", "Instances")
    if not os.path.isdir(directory):
        return []
    found = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        pid = record.get("pid") or name[:-5]
        if not str(pid).isdigit() or not _process_alive(int(pid)):
            continue
        url = record.get("mcp_url") or record.get("mcpUrl")
        port = (record.get("ports") or {}).get("mcp") if isinstance(record.get("ports"), dict) else None
        if not url and port:
            url = f"http://127.0.0.1:{port}/mcp"
        found.append({
            "projects": [str(record.get(key)) for key in _PROJECT_KEYS if record.get(key)],
            "url": str(url or ""),
            "started": str(record.get("start_utc") or record.get("startTimeUtc") or ""),
        })
    return sorted(found, key=lambda item: item["started"], reverse=True)


def instances_of(project: str) -> list[dict[str, str]]:
    """The running editors that have ``project`` (a ``.uproject`` or its folder) open, newest first."""
    return [item for item in running_instances() if any(same_project(name, project) for name in item["projects"])]


def running_mcp_urls(project: str | None = None) -> list[str]:
    """MCP URLs of running editors (of ``project`` when given), newest first."""
    instances = instances_of(project) if project else running_instances()
    return [item["url"] for item in instances if item["url"]]


def default_mcp_url(project: str | None = None) -> str:
    """The MCP URL to read a catalog from.

    ``UCLI_MCP_URL`` wins: an address the user chose beats any discovery. Otherwise, with a
    project, the newest editor that has that project open; with none, the newest editor of
    any project; failing both, the engine's default address. With a project and only other
    projects' editors running, this raises ``EditorNotRunning`` rather than read another
    project's toolsets (they differ by enabled plugins).
    """
    explicit = os.environ.get("UCLI_MCP_URL")
    if explicit:
        return explicit
    if not project:
        urls = running_mcp_urls()
        return urls[0] if urls else DEFAULT_URL
    urls = running_mcp_urls(project)
    if urls:
        return urls[0]
    others = [item for item in running_instances() if item["url"]]
    if others:
        listed = ", ".join(f"{(item['projects'] or ['?'])[0]} at {item['url']}" for item in others[:3])
        raise EditorNotRunning(f"no running editor has {project} open (running: {listed}). Open the project in the editor, or pass the URL: --mcp <url>.")
    return DEFAULT_URL
