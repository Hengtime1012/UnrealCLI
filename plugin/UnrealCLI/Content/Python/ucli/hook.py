"""A Claude Code ``UserPromptSubmit`` hook: route the prompt before the model sees it.

This is the pipeline in its most direct form: the prompt goes through the decision
engine and the knowledge graph on its way in, and the model starts its first turn with
the candidate tools already in context.

The hook is deliberately timid, because it runs on every prompt:

* it only ever ADDS context. It never blocks, rewrites or answers a prompt;
* it stays silent unless something ties the prompt to the Unreal editor (a project asset
  or content path, a situation in the editor, an Unreal word), and silent when its best
  tools would be a guess. ``ucli route --as-hook "<prompt>"`` shows the decision;
* within a session it does not repeat itself. The call instructions and the notation
  legend go with the first pack only. When every tool a pack would show was sent before,
  it adds only what is new for that prompt (the object paths of assets named for the
  first time, a risk note) with the best-matching tool, and stays silent when nothing is
  new. A pack with any new tool is sent whole. Answers from the project index are added
  each time, within the same limits;
* it sends nothing that would take a session past a fixed amount of added text, and it
  never sends a pack longer than its own cap: a pack is whole or absent, never cut short;
* any error makes it silent. A hook must never get between a user and their prompt.

It reads the project's index, ``<Project>/Saved/UnrealCLI/graph.db``. When there is none
(``ucli index`` builds it with a headless editor, which cannot run on a project an open
editor is saving to) it reads the index the UnrealCLI editor plugin keeps beside it,
``editor_graph.db``. That one holds no asset references, so the answers that need them
decline. ``UCLI_HOOK_LOG=<file>`` appends one line per prompt saying why the hook stayed
silent or what it sent: outcomes and sizes, never the prompt.

Register it in the project's ``.claude/settings.json`` (see docs/claude-code-hook.md).
Set ``UCLI_HOOK=off`` to disable it without editing settings.
"""

from __future__ import annotations

import copy
import json
import os
import re
import stat
import tempfile
import time
from typing import Any, TextIO

from .graph.store import Graph
from .pack import HOOK_MAX_CHARS, SAFE_NAME, SEARCH_SHELL, build_pack
from .paths import default_db_path, find_project_dir, project_data_dir
from .router import Router

SESSION_CHAR_CAP = 60000  # the most text this hook adds to one session
STATE_MAX_AGE_SECONDS = 3 * 24 * 3600
EDITOR_INDEX_FILE = "editor_graph.db"  # what the editor plugin writes (unrealcli_editor.state.CACHE_FILE)


# -- the log ------------------------------------------------------------------------------


def _log(outcome: str) -> None:
    """Append one line to ``UCLI_HOOK_LOG``, if set. Never raises, never holds the prompt."""
    path = os.environ.get("UCLI_HOOK_LOG", "")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {outcome}\n")
    except OSError:
        pass


# -- session state ---------------------------------------------------------------------


def _state_dir() -> str:
    """Where session state lives, per user.

    On Windows that is under %TEMP%, which is already per user. Elsewhere the temp folder
    is shared by every account, so the user's cache folder is used, and the folder has to
    be private (see ``_usable_dir``): no other account may read the state or plant some.
    """
    if os.name == "nt":
        return os.path.join(tempfile.gettempdir(), "ucli_hook")
    cache = os.environ.get("XDG_CACHE_HOME") or ""
    if not os.path.isabs(cache):
        home = os.path.expanduser("~")
        cache = os.path.join(home, ".cache") if os.path.isabs(home) else ""
    if not cache:
        return os.path.join(tempfile.gettempdir(), f"ucli_hook-{os.getuid()}")
    return os.path.join(cache, "ucli", "hook")


def _is_private(info: os.stat_result, uid: int) -> bool:
    """A real folder (not a link to one), owned by ``uid``, closed to group and others."""
    return stat.S_ISDIR(info.st_mode) and info.st_uid == uid and not info.st_mode & 0o077


def _usable_dir(directory: str, create: bool) -> bool:
    """May state be read from ``directory`` (or, with ``create``, written to it)?"""
    try:
        if create:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        if os.name == "nt":
            return os.path.isdir(directory)
        uid = os.getuid()
        info = os.lstat(directory)
        if stat.S_ISDIR(info.st_mode) and info.st_uid == uid and info.st_mode & 0o077:
            os.chmod(directory, 0o700)  # ours, but left open by a umask: close it
            info = os.lstat(directory)
        return _is_private(info, uid)
    except OSError:
        return False


def _state_path(session_id: str) -> str:
    return os.path.join(_state_dir(), re.sub(r"[^A-Za-z0-9_.\-]", "_", session_id)[:120] + ".json")


def _new_state() -> dict[str, Any]:
    # "preamble": the call instructions and the notation legend were sent in this session.
    return {"sent": [], "facts": [], "chars": 0, "preamble": False}


def _load_state(session_id: str) -> dict[str, Any]:
    if not _usable_dir(_state_dir(), create=False):
        return _new_state()
    try:
        with open(_state_path(session_id), encoding="utf-8") as handle:
            data = json.load(handle)
        return {
            "sent": list(data.get("sent") or []),
            "facts": list(data.get("facts") or []),
            "chars": int(data.get("chars") or 0),
            "preamble": bool(data.get("preamble")),
        }
    except (OSError, ValueError, TypeError, AttributeError):
        return _new_state()


def _save_state(session_id: str, state: dict[str, Any]) -> None:
    directory = _state_dir()
    if not _usable_dir(directory, create=True):
        raise PermissionError(f"no private folder for the hook's session state at {directory}")
    with open(_state_path(session_id), "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    cutoff = time.time() - STATE_MAX_AGE_SECONDS
    for name in os.listdir(directory):  # forget sessions that ended days ago
        path = os.path.join(directory, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


# -- what is new in a pack -------------------------------------------------------------


def _facts(result: Any) -> set[str]:
    """What a pack says about its request besides tool signatures: the assets it names
    (resolved or not), its risk or caution note and the skills it points at."""
    decision = result.decision
    facts = {f"entity {entity.text} = {' '.join(entity.resolved[:3])}" for entity in decision.entities}
    if decision.risk == "high":
        facts.add("risk note")
    elif decision.risk == "medium":
        facts.add("caution note")
    facts.update(f"skill {skill.key}" for skill in result.skills)
    return facts


def _short_name(tool: Any) -> str:
    return str(tool.node.data.get("short") or tool.node.name)


def _index_path(db_path: str | None, cwd: str) -> tuple[str, str]:
    """``(the graph to read, why there is none)``; the reason is empty when the file exists.

    ``db_path`` and ``UCLI_DB`` are used as given. Otherwise the project's own index comes
    first, then the one the editor plugin keeps beside it.
    """
    path = default_db_path(db_path, start=cwd)
    if os.path.isfile(path):
        return path, ""
    if not db_path and not os.environ.get("UCLI_DB"):
        project = find_project_dir(cwd)
        if project:
            editor = os.path.join(project_data_dir(project), EDITOR_INDEX_FILE)
            if os.path.isfile(editor):
                return editor, ""
            return path, f"no index at {path}, and no {EDITOR_INDEX_FILE} beside it"
    return path, f"no index at {path}"


def _abstained_because(decision: Any) -> str:
    """Why the router said nothing, in fixed words: the log never carries prompt text."""
    if decision.negated:
        return "the prompt only says what not to do"
    if not decision.grounded:
        return "nothing ties the prompt to the Unreal editor"
    if decision.unsure:
        return "the prompt could not be classified with confidence"
    return "its best tools would be a guess"


def context_for_prompt(prompt: str, cwd: str, session_id: str = "", db_path: str | None = None) -> str:
    """The text to add for a prompt, or an empty string to stay silent.

    ``db_path`` is the graph to read; by default ``UCLI_DB``, else the graph of the project
    that ``cwd`` is in (or the editor plugin's index beside it). With ``UCLI_HOOK_LOG``
    set, one line saying what happened is appended to that file.
    """
    try:
        text, outcome = _context(prompt, cwd, session_id, db_path)
    except Exception as error:  # noqa: BLE001 - logged, then left to the caller, which stays silent
        _log(f"silent: error {type(error).__name__}")
        raise
    _log(outcome)
    return text


def _context(prompt: str, cwd: str, session_id: str, db_path: str | None) -> tuple[str, str]:
    if os.environ.get("UCLI_HOOK", "").lower() in ("off", "0", "false"):
        return "", "silent: UCLI_HOOK is off"
    prompt = prompt.strip()
    if not prompt or prompt.startswith(("/", "!", "#")):
        return "", "silent: an empty prompt, a slash command, a shell escape or a memory note"  # not requests
    path, missing = _index_path(db_path, cwd)
    if missing:
        return "", f"silent: {missing}"
    graph = Graph(path, readonly=True)
    try:
        router = Router(graph)
        router.max_pack_chars = HOOK_MAX_CHARS
        # The pack is rendered below, once it is known which of its parts are new.
        # The router decides whether to speak at all: it abstains when nothing ties the
        # prompt to the Unreal editor, when the prompt only says what not to do, when the
        # text is mostly not English, and when its best tools would be a guess. The hook
        # adds no gate of its own, so the benchmark measures exactly what this emits.
        result = router.route(prompt, build_pack=False)
        decision = result.decision
        if result.abstain:
            return "", f"silent: the router abstained ({_abstained_because(decision)})"
        state = _load_state(session_id) if session_id else _new_state()
        sent = set(state["sent"])
        new_facts = _facts(result) - set(state["facts"])
        preamble = not state["preamble"]

        def render(route_result: Any) -> tuple[str, list[Any]]:
            return build_pack(
                graph, route_result, decision.token_budget, router.counter, schema_mode=router.schema_mode, max_chars=HOOK_MAX_CHARS,
                lexicon=router.lexicon, search=SEARCH_SHELL, preamble=preamble,
            )

        # Render first, then compare. The budget can drop candidates from a pack, and only
        # the tools a pack shows are in the conversation: comparing the candidates would
        # send such a pack again on every later prompt, because the dropped ones never
        # count as sent.
        text, shown = render(result)
        note = ""
        if result.answer is None and shown and all(tool.name in sent for tool in shown):
            if not new_facts:
                return "", "silent: every tool and fact of this pack was sent earlier in the session"
            # Only facts are new (an asset named for the first time, say). Send them with the
            # best match, which carries the example call, and name the other tools.
            keep = next((tool for tool in shown if tool.role == "primary"), shown[0])
            others = [_short_name(tool) for tool in shown if tool is not keep and SAFE_NAME.match(_short_name(tool))]
            reduced = copy.copy(result)
            reduced.tools = [keep]
            text, shown = render(reduced)
            if others:
                note = f"Also for this request, listed earlier in this session: {', '.join(others)}."
        if text and note and len(text) + 1 + len(note) <= HOOK_MAX_CHARS:
            text += "\n" + note  # a courtesy: never worth losing the pack over
        if not text or len(text) > HOOK_MAX_CHARS:
            # A pack is whole or absent: past its limit Claude Code hands the model a file path and a short preview.
            return "", f"silent: no pack fits the hook's cap of {HOOK_MAX_CHARS:,} characters"
        if state["chars"] + len(text) > SESSION_CHAR_CAP:
            return "", f"silent: {len(text):,} more characters would take the session past {SESSION_CHAR_CAP:,} (already {state['chars']:,})"
        index = os.path.basename(path)
        if result.answer is not None:
            outcome = f"sent: an answer from the project index, {len(text):,} characters ({index})"
        else:
            fresh = sum(1 for tool in shown if tool.name not in sent)
            outcome = f"sent: a pack of {len(text):,} characters, {len(shown)} tools ({fresh} new){', with the header and legend' if preamble else ''} ({index})"
        if session_id:
            state["sent"] = sorted(sent | {tool.name for tool in shown})
            state["facts"] = sorted(set(state["facts"]) | new_facts)
            state["chars"] += len(text)
            state["preamble"] = state["preamble"] or (preamble and result.answer is None)
            try:
                _save_state(session_id, state)
            except OSError:
                pass  # without state a later prompt may repeat itself; losing this pack would be worse
        return text, outcome
    finally:
        graph.close()


# -- the hook --------------------------------------------------------------------------


def _read_event(stdin: TextIO) -> str:
    """The hook event as text.

    Claude Code writes UTF-8. The bytes are read and decoded here, because the text layer
    of a piped stdin uses the console code page (cp1252 and the like on Windows), which
    garbles curly quotes and non-ASCII names or fails outright.
    """
    raw = getattr(stdin, "buffer", None)
    if raw is None:
        return stdin.read()  # already text, with no bytes underneath (a test's StringIO)
    return raw.read().decode("utf-8-sig", errors="replace")


def run_hook(stdin: TextIO, stdout: TextIO, db_path: str | None = None) -> int:
    """Read a hook event from ``stdin`` and print the hook's JSON output. Always returns 0."""
    try:
        try:
            event = json.loads(_read_event(stdin))
        except ValueError:
            _log("silent: the hook event is not JSON")
            return 0
        if not isinstance(event, dict) or event.get("hook_event_name") not in (None, "UserPromptSubmit"):
            _log("silent: not a UserPromptSubmit event")
            return 0
        text = context_for_prompt(
            str(event.get("prompt") or ""),
            str(event.get("cwd") or os.getcwd()),
            str(event.get("session_id") or ""),
            db_path=db_path,
        )
        if text:
            json.dump({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}, stdout)
    except Exception:  # noqa: BLE001 - never interfere with the prompt
        return 0
    return 0
