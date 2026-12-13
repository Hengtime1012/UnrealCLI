"""Runs the editor without a window to export a snapshot of a project.

The run is read-only for the project's content. It follows the engine's own rules for
unattended runs: ``-AgentMode`` (no dialogs, crashes become exit codes), a hard
``-ExitTimeout``, no rendering (``-nullrhi``), no splash screen and the crash reporter
kept from launching.

One side effect is undone here: a headless editor rewrites the project's per-user editor
settings file when it exits, so that file is copied before the run and put back after,
and a settings file the run created is removed. Because that restore would overwrite
whatever an open editor saved meanwhile, the export refuses to run next to an editor that
has the same project open, unless told to.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import time
from typing import Callable, Iterable, Iterator

from ..paths import PluginNotFound, plugin_dir, plugin_python_dir
from .engine import editor_cmd, find_engine_root, instances_of

CRASH_REPORTER_OFF = "-ini:EditorSettings:[/Script/UnrealEd.CrashReportsPrivacySettings]:bSendUnattendedBugReports=False"
SETTINGS_FILE = "EditorPerProjectUserSettings.ini"


class HeadlessRunError(RuntimeError):
    pass


class SettingsRestoreError(HeadlessRunError):
    """The export finished, but the project's editor settings could not all be put back."""

    def __init__(self, message: str, snapshot_path: str | None = None) -> None:
        super().__init__(message)
        self.snapshot_path = snapshot_path


def headless_command(editor: str, uproject: str, entry: str, timeout: int, log_path: str) -> list[str]:
    """The editor command line for one export run."""
    return [
        editor,
        uproject,
        "-AgentMode",
        "-nullrhi",
        "-NoSound",
        "-unattended",
        "-nosplash",  # the splash is a window of its own, with or without a renderer
        "-nopause",
        f"-ExecutePythonScript={entry}",
        f"-ExitTimeout={int(timeout)}",
        f"-abslog={log_path}",
        CRASH_REPORTER_OFF,
    ]


# -- a script path the editor can take ---------------------------------------------------


def short_path_name(path: str) -> str | None:
    """The Windows 8.3 form of an existing path, or None (other systems, or no 8.3 names)."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    function = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    function.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    function.restype = wintypes.DWORD
    size = function(path, None, 0)
    if not size:
        return None
    buffer = ctypes.create_unicode_buffer(size)
    written = function(path, buffer, size)
    return buffer.value if 0 < written < size else None


def _space_free_folders() -> list[str]:
    """Writable places for a temporary copy, best first."""
    temp = tempfile.gettempdir()
    return [folder for folder in (temp, short_path_name(temp), os.environ.get("PUBLIC"), os.environ.get("ProgramData")) if folder]


@contextlib.contextmanager
def space_free_path(
    path: str,
    short_name: Callable[[str], str | None] = short_path_name,
    folders: Iterable[str] | None = None,
) -> Iterator[str]:
    """Yield a path to the same file with no space in it.

    The Python plugin reads the value of ``-ExecutePythonScript=`` as a command line whose
    first token is the file, so a space cuts the path short. The file's own path is used
    when it has no space, then the Windows short name of its folder, then a copy in a
    space-free temporary folder, removed afterward. The copy must not depend on where it
    lives: the export entry script finds the plugin through ``UCLI_PYTHON_ROOT``.

    Only the folder is shortened, never the file name. The editor takes the value for a
    script file only if it ends in ``.py`` as written; the short name of a file ends in
    ``.PY``, and the editor (seen on UE 5.9) then runs the path itself as Python code.
    """
    if " " not in path:
        yield path
        return
    folder, name = os.path.split(path)
    short_folder = short_name(folder) if " " not in name else None
    short = os.path.join(short_folder, name) if short_folder else None
    if short and " " not in short and os.path.isfile(short):
        yield short
        return
    for folder in folders if folders is not None else _space_free_folders():
        if " " in folder or not os.path.isdir(folder):
            continue
        try:
            copy_dir = tempfile.mkdtemp(prefix="ucli_entry_", dir=folder)
        except OSError:
            continue
        try:
            # The copy's own name must not have a space either, and must still end in ".py".
            copy = os.path.join(copy_dir, os.path.basename(path).replace(" ", "_"))
            shutil.copyfile(path, copy)
            yield copy
        finally:
            shutil.rmtree(copy_dir, ignore_errors=True)
        return
    raise HeadlessRunError(f"the export script's path has a space ({path}) and no folder without one was found for a copy; set TMP to a folder without spaces")


# -- the project's per-user settings -------------------------------------------------------


def _user_settings_files(project_dir: str) -> list[str]:
    config = os.path.join(project_dir, "Saved", "Config")
    if not os.path.isdir(config):
        return []
    return [os.path.join(root, name) for root, _dirs, names in os.walk(config) for name in names if name == SETTINGS_FILE]


def _keep_copy(path: str, content: bytes) -> str | None:
    """Save settings that could not be put back, next to the file or in the temp folder."""
    for target in (path + ".before-ucli", None):
        try:
            if target is None:
                handle, target = tempfile.mkstemp(prefix="EditorPerProjectUserSettings-", suffix=".ini")
                os.close(handle)
            with open(target, "wb") as stream:
                stream.write(content)
            return target
        except OSError:
            continue
    return None


def _restore_settings(project_dir: str, saved: dict[str, bytes]) -> list[str]:
    """Put the per-user settings back as they were. Returns what could not be done."""
    problems = []
    for path, content in saved.items():
        try:
            with open(path, "wb") as handle:
                handle.write(content)
        except OSError as error:
            backup = _keep_copy(path, content)
            kept = f"its previous content is in {backup}" if backup else "its previous content could not be saved anywhere"
            problems.append(f"could not restore {path} ({error}); {kept}")
    for path in _user_settings_files(project_dir):
        if path not in saved:
            try:
                os.remove(path)  # the project had none before the run
            except OSError as error:
                problems.append(f"could not remove {path}, which the headless run created ({error})")
    return problems


# -- the run -------------------------------------------------------------------------------


def export_snapshot(
    uproject: str,
    out_path: str | None = None,
    engine_root: str | None = None,
    include_assets: bool = True,
    timeout: int = 900,
    log_path: str | None = None,
    plugin: str | None = None,
    force: bool = False,
) -> str:
    """Start a headless editor on ``uproject``, export a snapshot and return its path.

    ``plugin`` is the UnrealCLI plugin folder whose Python the editor runs (default: the
    one this package belongs to). ``force`` runs even when an editor has the project open.
    Raises ``SettingsRestoreError`` (with ``snapshot_path``) when the export worked but
    the settings could not all be restored.
    """
    uproject = os.path.abspath(uproject)
    if not os.path.isfile(uproject):
        raise HeadlessRunError(f"no such project file: {uproject}")
    try:
        python_root = plugin_python_dir(plugin_dir(plugin))
    except PluginNotFound as error:
        raise HeadlessRunError(str(error)) from None
    entry = os.path.join(python_root, "ucli", "ue", "export_entry.py")
    if not os.path.isfile(entry):
        raise HeadlessRunError(f"the plugin has no export script at {entry}")
    if not force:
        running = instances_of(uproject)
        if running:
            where = running[0]["url"] or "no MCP address recorded"
            raise HeadlessRunError(
                f"an editor already has {uproject} open ({where}). A headless export next to it writes the project's "
                "Saved folder at the same time, and putting the settings file back would overwrite what that editor "
                "saves. Close the editor, or pass --force to export anyway."
            )
    project_dir = os.path.dirname(uproject)
    engine_root = find_engine_root(uproject, engine_root)
    out_path = os.path.abspath(out_path or os.path.join(project_dir, "Saved", "UnrealCLI", "snapshot.json"))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    status_path = out_path + ".status"
    if os.path.exists(status_path):
        os.remove(status_path)
    log_path = log_path or os.path.join(tempfile.gettempdir(), f"ucli_export_{os.getpid()}.log")

    environment = dict(os.environ, UCLI_SNAPSHOT=out_path, UCLI_PYTHON_ROOT=python_root)
    if not include_assets:
        environment["UCLI_SKIP_ASSETS"] = "1"

    saved_settings = {}
    for path in _user_settings_files(project_dir):
        with open(path, "rb") as handle:
            saved_settings[path] = handle.read()
    started = time.monotonic()
    completed = None
    try:
        with space_free_path(entry) as script:
            command = headless_command(editor_cmd(engine_root), uproject, script, timeout, log_path)
            completed = subprocess.run(
                command,
                env=environment,
                stdin=subprocess.DEVNULL,  # nothing on the caller's console is for the editor
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout + 60,
                check=False,
            )
    except subprocess.TimeoutExpired:
        pass  # reported below, once the settings are back
    finally:
        problems = _restore_settings(project_dir, saved_settings)
    restore_note = ("\nsettings not restored:\n  " + "\n  ".join(problems)) if problems else ""
    if completed is None:
        raise HeadlessRunError(f"the editor did not finish within {timeout + 60} s; see {log_path}{restore_note}")

    status = ""
    if os.path.exists(status_path):
        with open(status_path, encoding="utf-8") as handle:
            status = handle.read()
        os.remove(status_path)
    if not status.startswith("ok ") or not os.path.isfile(out_path):
        detail = status or f"no status file (editor exit code {completed.returncode})"
        raise HeadlessRunError(f"snapshot export failed after {time.monotonic() - started:.0f} s: {detail.strip()[:800]}\nlog: {log_path}{restore_note}")
    try:
        os.remove(log_path)
    except OSError:
        pass
    if problems:
        message = f"the snapshot was exported to {out_path}, but the editor settings were not all restored:\n  " + "\n  ".join(problems)
        raise SettingsRestoreError(message, snapshot_path=out_path)
    return out_path
