"""Entry script for a headless export: run by the editor with ``-ExecutePythonScript``.

It works whether or not the UnrealCLI plugin is enabled in the project: when the plugin's
Python folder is not already importable, this file adds it, so a project can be indexed
without being modified. The launcher names that folder in ``UCLI_PYTHON_ROOT``, because
this script may run from a temporary copy (a script path with a space cannot be passed to
the editor). The output path comes from the ``UCLI_SNAPSHOT`` environment variable;
``UCLI_SKIP_ASSETS=1`` exports the tool catalog only (with the native actor and component
classes, which need no assets).

Besides the catalog and the assets, the snapshot lists the native Actor and ActorComponent
classes and, for the level the editor opened at startup, each actor's outliner label,
class and object path, so a request can name an actor by the label a person sees. Nothing
is loaded for either: classes come from the Python wrapper types, actors from the level
that is already open.
"""

import os
import sys
import traceback

_PYTHON_ROOT = os.environ.get("UCLI_PYTHON_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PYTHON_ROOT not in sys.path:
    sys.path.insert(0, _PYTHON_ROOT)

_OUTPUT = os.environ.get("UCLI_SNAPSHOT") or None
_STATUS = (_OUTPUT or "ucli_snapshot") + ".status"

try:
    if not os.path.isdir(os.path.join(_PYTHON_ROOT, "unrealcli_editor")):
        raise RuntimeError(f"the UnrealCLI plugin's Python folder was not found at {_PYTHON_ROOT}")
    from unrealcli_editor.export import write_snapshot

    written = write_snapshot(_OUTPUT, include_assets=os.environ.get("UCLI_SKIP_ASSETS") != "1")
    message = "ok " + written
except Exception:  # noqa: BLE001 - report every failure through the status file
    message = "error " + traceback.format_exc()

# The editor's exit code does not reflect a Python error, so the outcome is written to a
# small status file the launcher reads.
try:
    with open(_STATUS, "w", encoding="utf-8") as handle:
        handle.write(message)
except OSError:
    pass
print("UnrealCLI export: " + message.splitlines()[0])
