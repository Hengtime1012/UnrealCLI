"""Where the knowledge graph, the project, the UnrealCLI plugin and the guides live."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from typing import Any

# The guides, for messages and help: a regular install carries no README.md or docs folder.
REPO_URL = "https://github.com/Hengtime1012/UnrealCLI"
README_URL = f"{REPO_URL}#readme"
DOCS_URL = f"{REPO_URL}/blob/main/docs/"

PLUGIN_NAME = "UnrealCLI"
PLUGIN_FILE = "UnrealCLI.uplugin"
# The package lives at <plugin>/Content/Python/ucli. A regular install (pip, pipx, uv tool)
# copies only the package into site-packages, so the plugin is not around it. The wheel
# carries the plugin's other files inside the package, in INSTALLED_PLUGIN (pyproject.toml
# lists them), and plugin_dir() puts the two back together in a per-user cache folder.
_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTALLED_PLUGIN = "_plugin"
_STAMP = ".ucli-install.json"  # in an assembled plugin folder: which install it was made from
PLUGIN_USERS = "plugin-projects.json"  # in the cache folder: the projects pointed at the assembled plugin
_NOT_COPIED = ("__pycache__", "*.pyc", "*.pyo")
_CACHE_HINT = "Set UCLI_CACHE_DIR to a writable folder, or pass --plugin-dir."


class PluginNotFound(RuntimeError):
    """The UnrealCLI plugin folder is not where this copy of the package can find it."""


class ProjectNotFound(RuntimeError):
    """A project argument that does not name an Unreal project."""


def _project_files(directory: str) -> list[str]:
    """Names of the ``.uproject`` files directly in a folder.

    The folder is listed rather than globbed: a name such as ``Game [Test]`` is a valid
    folder, not a pattern.
    """
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted(name for name in names if name.lower().endswith(".uproject") and os.path.isfile(os.path.join(directory, name)))


def find_project_dir(start: str | None = None) -> str | None:
    """The nearest directory at or above ``start`` that holds a ``.uproject`` file."""
    current = os.path.abspath(start or os.getcwd())
    while True:
        if _project_files(current):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def find_project_file(start: str | None = None) -> str | None:
    """The ``.uproject`` file of the nearest project at or above ``start``."""
    directory = find_project_dir(start)
    if directory is None:
        return None
    return os.path.join(directory, _project_files(directory)[0])


def project_argument(path: str) -> str:
    """A ``--project`` value as the absolute path of a ``.uproject`` file.

    The value may name the file or the folder that holds it. Raises ``ProjectNotFound``
    with a message for the user otherwise.
    """
    full = os.path.abspath(path)
    if os.path.isdir(full):
        found = _project_files(full)
        if len(found) == 1:
            return os.path.join(full, found[0])
        if not found:
            raise ProjectNotFound(f"{full} is a folder with no .uproject file in it: pass the project's .uproject file")
        raise ProjectNotFound(f"{full} holds several project files ({', '.join(found)}): pass the one you mean")
    if not os.path.isfile(full):
        raise ProjectNotFound(f"no such project file: {full}")
    if not full.lower().endswith(".uproject"):
        raise ProjectNotFound(f"{full} is not an Unreal project file: pass the project's .uproject file")
    return full


def project_data_dir(project_dir: str) -> str:
    """``<Project>/Saved/UnrealCLI``: generated files; Unreal projects already ignore ``Saved/``."""
    return os.path.join(project_dir, "Saved", "UnrealCLI")


def default_db_path(explicit: str | None = None, start: str | None = None) -> str:
    """``--db``, then ``UCLI_DB``, then the enclosing project's graph, then ``./.ucli/graph.db``."""
    if explicit:
        return os.path.abspath(explicit)
    if os.environ.get("UCLI_DB"):
        return os.path.abspath(os.environ["UCLI_DB"])
    project_dir = find_project_dir(start)
    if project_dir:
        return os.path.join(project_data_dir(project_dir), "graph.db")
    return os.path.abspath(os.path.join(start or os.getcwd(), ".ucli", "graph.db"))


def existing_db_path(explicit: str | None = None, start: str | None = None) -> str:
    """``default_db_path`` for a command that reads a graph: a clear message when there is none."""
    path = default_db_path(explicit, start)
    if not os.path.isfile(path):
        raise SystemExit(
            f"no knowledge graph at {path}\n"
            "Build one first: ucli index --project <Game.uproject>  (or: ucli index --mcp), or name one with --db or UCLI_DB.\n"
            "No project at hand? ucli demo runs the whole pipeline on an invented catalog."
        )
    return path


GITIGNORE_TEXT = (
    "# Written by UnrealCLI. The knowledge graph holds text from your Unreal Engine install\n"
    "# (tool schemas and descriptions), which must not be committed or redistributed.\n"
    "*\n"
)


def prepare_graph_folder(db_path: str) -> str:
    """Create the folder a graph is written to, and return it.

    A folder named ``.ucli`` (the default outside a project) gets a ``.gitignore`` that
    ignores everything in it, unless it has one: the graph holds the engine's tool text,
    which must not end up in a repository. ``<Project>/Saved`` needs none, since Unreal
    projects already keep ``Saved/`` out of version control.
    """
    folder = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(folder, exist_ok=True)
    if os.path.basename(folder).lower() == ".ucli":
        ignore = os.path.join(folder, ".gitignore")
        if not os.path.exists(ignore):
            with open(ignore, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(GITIGNORE_TEXT)
    return folder


# -- the Unreal plugin -------------------------------------------------------------------


def cache_dir() -> str:
    """The per-user folder for files UnrealCLI makes for itself.

    ``UCLI_CACHE_DIR`` when set; otherwise ``%LOCALAPPDATA%\\UnrealCLI`` on Windows,
    ``~/Library/Caches/UnrealCLI`` on macOS and ``$XDG_CACHE_HOME/unrealcli`` (by default
    ``~/.cache/unrealcli``) elsewhere.
    """
    explicit = os.environ.get("UCLI_CACHE_DIR")
    if explicit:
        return os.path.abspath(explicit)
    home = os.path.expanduser("~")
    if os.name == "nt":
        return os.path.abspath(os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), PLUGIN_NAME))
    if sys.platform == "darwin":
        return os.path.abspath(os.path.join(home, "Library", "Caches", PLUGIN_NAME))
    base = os.environ.get("XDG_CACHE_HOME") or ""
    if not os.path.isabs(base):
        base = os.path.join(home, ".cache")
    return os.path.abspath(os.path.join(base, "unrealcli"))


def _checkout_plugin_dir() -> str | None:
    """The plugin around this package: a checkout, or an editable install of one."""
    folder = _PACKAGE_DIR
    for _ in range(3):  # ucli -> Python -> Content -> UnrealCLI
        folder = os.path.dirname(folder)
        if os.path.isfile(os.path.join(folder, PLUGIN_FILE)):
            return folder
    return None


def installed_plugin_files() -> str | None:
    """The plugin files a regular install carries next to the package, or None."""
    folder = os.path.join(_PACKAGE_DIR, INSTALLED_PLUGIN)
    return folder if os.path.isfile(os.path.join(folder, PLUGIN_FILE)) else None


def assembled_plugin_dir() -> str:
    """Where a regular install puts the plugin back together: ``<cache>/plugin/UnrealCLI``.

    The path does not change between versions, so a project that loads the plugin from
    there (``ucli sandbox`` makes one) gets the new version when UnrealCLI is upgraded.
    """
    return os.path.join(cache_dir(), "plugin", PLUGIN_NAME)


def _package_files() -> list[str]:
    """Paths (relative, sorted) of the installed package's files, caches left out."""
    found = []
    for root, dirs, names in os.walk(_PACKAGE_DIR):
        dirs[:] = sorted(name for name in dirs if name != "__pycache__")
        found.extend(os.path.relpath(os.path.join(root, name), _PACKAGE_DIR) for name in names if not name.endswith((".pyc", ".pyo")))
    return sorted(found)


def _fingerprint() -> str:
    """A hash of every file of this install: an assembled plugin made from it carries the same."""
    digest = hashlib.sha256()
    for relative in _package_files():
        with open(os.path.join(_PACKAGE_DIR, relative), "rb") as handle:
            content = handle.read()
        digest.update(relative.replace(os.sep, "/").encode("utf-8") + b"\0" + hashlib.sha256(content).digest())
    return digest.hexdigest()


def _stamp_matches(folder: str, fingerprint: str) -> bool:
    try:
        with open(os.path.join(folder, _STAMP), encoding="utf-8") as handle:
            stamp = json.load(handle)
    except (OSError, ValueError):
        return False
    return isinstance(stamp, dict) and stamp.get("fingerprint") == fingerprint and os.path.isfile(os.path.join(folder, PLUGIN_FILE))


def _assemble(files: str) -> str:
    """The installed plugin files and this package, as one plugin folder in the cache.

    A copy that matches this install is used as it is. Otherwise a new one is built in a
    staging folder beside it and swapped in, so a reader never sees half a plugin.
    """
    target = assembled_plugin_dir()
    fingerprint = _fingerprint()
    if _stamp_matches(target, fingerprint):
        return target
    staging_root = os.path.join(cache_dir(), "staging")
    for attempt in range(3):
        try:
            os.makedirs(staging_root, mode=0o700, exist_ok=True)
            staging = tempfile.mkdtemp(prefix="plugin-", dir=staging_root)
            break
        except FileNotFoundError:
            if attempt == 2:
                raise PluginNotFound(f"cannot write the UnrealCLI plugin folder under {cache_dir()}. {_CACHE_HINT}") from None
            # Another run removed the empty staging folder in between: make it again.
        except OSError as error:
            raise PluginNotFound(f"cannot write the UnrealCLI plugin folder under {cache_dir()} ({error}). {_CACHE_HINT}") from None
    try:
        built = os.path.join(staging, PLUGIN_NAME)
        shutil.copytree(files, built, ignore=shutil.ignore_patterns(*_NOT_COPIED))
        shutil.copytree(_PACKAGE_DIR, os.path.join(built, "Content", "Python", "ucli"), ignore=shutil.ignore_patterns(*_NOT_COPIED, INSTALLED_PLUGIN))
        with open(os.path.join(built, _STAMP), "w", encoding="utf-8") as handle:
            json.dump({"fingerprint": fingerprint, "source": _PACKAGE_DIR}, handle, indent=1)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if _stamp_matches(target, fingerprint):
            return target  # another process finished the same copy first
        if os.path.exists(target):
            os.rename(target, os.path.join(staging, "previous"))
        os.rename(built, target)
    except OSError as error:
        if _stamp_matches(target, fingerprint):
            return target
        raise PluginNotFound(
            f"could not set up the UnrealCLI plugin folder at {target} ({error}). Close any editor that loads the "
            "plugin from there and run again, or pass --plugin-dir <checkout>/plugin/UnrealCLI."
        ) from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        try:
            os.rmdir(staging_root)  # only when no other run is using it
        except OSError:
            pass
    return target


def plugin_status() -> dict[str, Any]:
    """Where the plugin is, without creating or changing anything (for ``ucli doctor``, and
    for ``ucli setup``, which plans with it and puts the copy together only when it writes).

    ``kind`` is ``checkout`` (the plugin around this package), ``installed`` (a regular
    install that carries the plugin files; ``ready`` says whether the assembled copy is
    current) or ``missing``.
    """
    folder = _checkout_plugin_dir()
    if folder:
        return {"kind": "checkout", "path": folder}
    files = installed_plugin_files()
    if files:
        target = assembled_plugin_dir()
        return {"kind": "installed", "path": target, "files": files, "ready": _stamp_matches(target, _fingerprint())}
    return {"kind": "missing", "path": None}


def plugin_dir(explicit: str | None = None) -> str:
    """The UnrealCLI plugin folder: the one that holds ``UnrealCLI.uplugin``.

    In a checkout, and after ``pip install -e .``, it is a few folders above this package.
    After a regular install the wheel's copy of the plugin files is put together with the
    installed package in a per-user cache folder (see ``assembled_plugin_dir``). A package
    with neither raises instead of guessing a folder.
    """
    if explicit:
        folder = os.path.abspath(explicit)
        if os.path.isfile(os.path.join(folder, PLUGIN_FILE)):
            return folder
        raise PluginNotFound(f"{folder} has no {PLUGIN_FILE}: --plugin-dir must name the plugin/UnrealCLI folder of an UnrealCLI checkout")
    folder = _checkout_plugin_dir()
    if folder:
        return folder
    files = installed_plugin_files()
    if files:
        return _assemble(files)
    raise PluginNotFound(
        f"no {PLUGIN_FILE} above {_PACKAGE_DIR}, and this install carries no copy of the Unreal plugin it belongs to. "
        "Reinstall UnrealCLI from a current release, run ucli from a checkout (pip install -e .), or pass "
        "--plugin-dir <checkout>/plugin/UnrealCLI."
    )


def plugin_python_dir(plugin: str) -> str:
    """``<plugin>/Content/Python``: what the editor's Python imports ``ucli`` and ``unrealcli_editor`` from."""
    return os.path.join(plugin, "Content", "Python")


# -- which projects load the assembled plugin -------------------------------------------------
#
# Every project that ``ucli setup`` or ``ucli sandbox`` points at the assembled copy shares it,
# so ``ucli uninstall`` may remove the copy only when none of them loads it any more. They are
# listed in ``<cache>/plugin-projects.json``, outside the plugin folder, which a new version
# replaces as a whole.


def plugin_users_path() -> str:
    """``<cache>/plugin-projects.json``: the projects pointed at the assembled plugin copy."""
    return os.path.join(cache_dir(), PLUGIN_USERS)


def same_path(first: str, second: str) -> bool:
    """Do two paths name the same file? Compared as written, then as the file system sees them."""
    if os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second)):
        return True
    try:
        return os.path.samefile(first, second)
    except (OSError, ValueError):
        return False


def plugin_users() -> list[str]:
    """The ``.uproject`` files listed as loading the assembled plugin copy."""
    try:
        with open(plugin_users_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    listed = data.get("projects") if isinstance(data, dict) else None
    return [item for item in listed if isinstance(item, str)] if isinstance(listed, list) else []


def save_plugin_users(projects: list[str]) -> None:
    """Write the list of projects in one step; an empty list removes the file."""
    path = plugin_users_path()
    if not projects:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = json.dumps({
        "about": "Projects that ucli setup or ucli sandbox pointed at the UnrealCLI plugin copy in plugin/UnrealCLI. "
                 "ucli uninstall removes the copy once none of them loads it.",
        "projects": projects,
    }, indent=1)
    handle, temporary = tempfile.mkstemp(prefix=".ucli-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text + "\n")
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


def add_plugin_user(project: str) -> bool:
    """List ``project`` (a ``.uproject``) as loading the assembled copy. Returns whether the list changed."""
    projects = plugin_users()
    if any(same_path(item, project) for item in projects):
        return False
    save_plugin_users([*projects, os.path.abspath(project)])
    return True


def uses_assembled_plugin(uproject: str, raw: bytes | None = None) -> bool:
    """Does this project load the assembled plugin copy? ``raw``: the project file's bytes, when not read from disk.

    It does when its ``AdditionalPluginDirectories`` lists the folder that holds the copy, or
    when the copy lies inside the project. A project file that exists but cannot be read
    counts as using it: the copy is kept rather than taken from a project that may need it.
    """
    project_dir = os.path.dirname(os.path.abspath(uproject))
    copy = assembled_plugin_dir()
    try:
        if os.path.commonpath([os.path.normcase(copy), os.path.normcase(project_dir)]) == os.path.normcase(project_dir):
            return True
    except ValueError:  # another drive
        pass
    if raw is None:
        try:
            with open(uproject, "rb") as handle:
                raw = handle.read()
        except FileNotFoundError:
            return False
        except OSError:
            return True
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return True
    listed = data.get("AdditionalPluginDirectories") if isinstance(data, dict) else None
    wanted = os.path.normcase(os.path.normpath(os.path.dirname(copy)))
    return any(
        isinstance(item, str) and os.path.normcase(os.path.normpath(os.path.join(project_dir, item))) == wanted
        for item in (listed if isinstance(listed, list) else [])
    )


def is_assembled_plugin(folder: str) -> bool:
    """Is ``folder`` a plugin copy that a regular install put together (it carries the install stamp)?"""
    return os.path.isfile(os.path.join(folder, _STAMP)) and os.path.isfile(os.path.join(folder, PLUGIN_FILE))


def remove_assembled_plugin() -> str:
    """Delete the assembled plugin copy; returns its folder. Raises ``OSError`` when it cannot.

    The folder is moved aside first, so a file an editor holds open makes this fail before
    anything is deleted, and nobody sees half a plugin. ``plugin/`` goes too when it is left
    empty, and so does the cache folder itself, unless ``UCLI_CACHE_DIR`` named it.
    """
    target = assembled_plugin_dir()
    staging_root = os.path.join(cache_dir(), "staging")
    os.makedirs(staging_root, mode=0o700, exist_ok=True)
    trash = tempfile.mkdtemp(prefix="removed-", dir=staging_root)
    try:
        os.rename(target, os.path.join(trash, PLUGIN_NAME))
    finally:
        shutil.rmtree(trash, ignore_errors=True)
        folders = [staging_root, os.path.dirname(target)] + ([] if os.environ.get("UCLI_CACHE_DIR") else [cache_dir()])
        for folder in folders:
            with contextlib.suppress(OSError):
                os.rmdir(folder)  # only when empty
    return target
