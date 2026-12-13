"""The commands that put UnrealCLI in front of any MCP client: ``mcp``, ``setup``, ``uninstall``, ``guard``.

``ucli.cli`` adds them to its parser with ``add_extra_parsers(subparsers)``. As in the rest of
the command line, each parser sets ``run`` to a function that takes the parsed arguments and
returns an exit status, and each imports what it needs only when it runs.

``ucli guard`` is a Claude Code hook. argparse exits with status 2 on an argument it does not
know, and status 2 from a ``PreToolUse`` hook blocks the tool call, so its parser never
fails: unknown arguments are dropped and parse errors fall back to the defaults.
``guard_main`` in ``ucli.guard`` reads its options without argparse at all, for a caller that
dispatches ``guard`` before parsing (as ``ucli.cli.main`` does for ``hook``).
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

MCP_EPILOG = """\
examples:
  ucli mcp --project C:/Games/Arena/Arena.uproject
  ucli mcp --project C:/Games/Arena/Arena.uproject --max-result-chars 30000
  ucli mcp --db C:/ue/graph.db --mcp http://127.0.0.1:8001/mcp
  ucli mcp --project C:/Games/Arena/Arena.uproject --no-editor

MCP clients start this command themselves: ucli setup writes it into their config.
Logs go to stderr; stdout carries only MCP messages. Guide: {docs}clients.md"""

SETUP_EPILOG = """\
examples:
  ucli setup --project C:/Games/Arena/Arena.uproject --dry-run
  ucli setup --project C:/Games/Arena/Arena.uproject
  ucli setup --project C:/Games/Arena/Arena.uproject --guard --allow-reads
  ucli setup --project C:/Games/Arena/Arena.uproject --client codex --client cursor --user

Every change is shown as a diff before it is written; --dry-run only shows them and writes
nothing anywhere. Outside the project, only --user writes client configs. After a pipx, uv or
pip install, the project loads the plugin from a per-user copy that setup puts together and
that every project set up from that install shares; setup says when it writes it.
ucli uninstall --project <Game.uproject> undoes what setup wrote, and removes that copy once
no project set up from the install loads it. Guide: {docs}clients.md"""

UNINSTALL_EPILOG = """\
examples:
  ucli uninstall --project C:/Games/Arena/Arena.uproject --dry-run
  ucli uninstall --project C:/Games/Arena/Arena.uproject

Reads the record setup left in <Project>/Saved/UnrealCLI/setup.json. A file nobody changed
since gets its old bytes back; a file edited since loses only UnrealCLI's entries. Only the
files setup writes are touched (the project's own and the clients' user-level configs),
whatever the record names, and a record written for another project is refused. The shared
per-user plugin copy of a pipx, uv or pip install goes when no other project loads it."""

GUARD_EPILOG = """\
example, in .claude/settings.local.json (ucli setup --guard writes this):
  "PreToolUse": [{"matcher": "^mcp__.+__call_tool$",
                  "hooks": [{"type": "command", "command": "<python>", "args": ["-m", "ucli", "guard"]}]}]

Answers "ask" for write, execute and unknown editor tools, and with --allow-reads "allow"
for read tools. Never blocks, always exits 0. UCLI_GUARD=off disables it."""


class _LenientParser(argparse.ArgumentParser):
    """A parser that cannot fail: what a hook must never do is exit with status 2."""

    class _Failed(Exception):
        pass

    def error(self, message: str) -> Any:  # noqa: D401 - argparse's hook
        raise self._Failed(message)

    def parse_known_args(self, args: Any = None, namespace: Any = None) -> Any:
        namespace = namespace if namespace is not None else argparse.Namespace()
        try:
            parsed, _unknown = super().parse_known_args(args, namespace)
        except self._Failed:
            parsed = namespace
            for action in self._actions:
                if action.dest is not argparse.SUPPRESS and not hasattr(parsed, action.dest):
                    setattr(parsed, action.dest, action.default)
            for key, value in self._defaults.items():
                setattr(parsed, key, value)
        return parsed, []  # unknown arguments are dropped, so the top-level parser has nothing to reject


def _reconfigure_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def cmd_mcp(args: argparse.Namespace) -> int:
    from .gateway import Gateway
    from .mcp.stdio import serve_stdio, stderr_logger
    from .paths import find_project_file

    log = stderr_logger()
    project = None
    if args.project:
        path = os.path.abspath(args.project)
        project = find_project_file(path) if os.path.isdir(path) else path
    else:
        project = find_project_file()
    if args.no_editor:
        upstream: Any = None
    elif args.mcp:
        upstream = args.mcp
    else:
        def upstream() -> str:  # looked up on each connect: the editor may start later, on another port
            from .ue.engine import default_mcp_url

            return default_mcp_url(project)

    gateway = Gateway(
        upstream,
        args.db,
        project=project,
        max_result_chars=args.max_result_chars,
        timeout=args.timeout,
        allow_remote=args.allow_remote,
        log=log,
    )
    index = gateway.db_path if os.path.isfile(gateway.db_path) else f"{gateway.db_path} (missing: run ucli index)"
    editor = "none (--no-editor)" if upstream is None else (args.mcp or "found when first needed")
    budget = f"{gateway.max_result_chars:,} characters" if gateway.max_result_chars else "off"
    log(f"UnrealCLI gateway, ucli {_version()}; index {index}; editor {editor}; result budget {budget}")
    return serve_stdio(gateway, log=log)


def _version() -> str:
    from . import __version__

    return __version__


def cmd_setup(args: argparse.Namespace) -> int:
    from .setup import Launcher, SetupError, SetupOptions, find_launcher, resolve_project, run_setup

    try:
        project = resolve_project(args.project)
        launcher: Launcher = find_launcher(args.python)
        options = SetupOptions(
            project=project,
            clients=tuple(args.client or ["claude"]),
            name=args.name,
            db=args.db,
            mcp_url=args.mcp,
            hook=not args.no_hook,
            plugin=not args.no_plugin,
            instructions=not args.no_instructions,
            guard=args.guard,
            allow_reads=args.allow_reads,
            user=args.user,
            force=args.force,
            plugin_dir=args.plugin_dir,
            launcher=launcher,
        )
        if not launcher.importable:
            print(f"note: {launcher.python} cannot import this copy of ucli by itself, so the entries point it at {launcher.package_root}. "
                  "For shorter entries, install it: python -m pip install -e <checkout>", file=sys.stderr)
        return run_setup(options, sys.stdout, dry_run=args.dry_run)
    except (SetupError, OSError) as error:
        print(f"ucli setup: {error}", file=sys.stderr)
        return 1


def cmd_uninstall(args: argparse.Namespace) -> int:
    from .setup import SetupError, resolve_project, run_uninstall

    try:
        return run_uninstall(resolve_project(args.project), sys.stdout, dry_run=args.dry_run)
    except (SetupError, OSError) as error:
        print(f"ucli uninstall: {error}", file=sys.stderr)
        return 1


def cmd_guard(args: argparse.Namespace) -> int:
    try:
        from .guard import guard_main

        argv = (["--db", args.db] if getattr(args, "db", None) else []) + (["--allow-reads"] if getattr(args, "allow_reads", False) else [])
        return guard_main(argv)
    except BaseException:  # noqa: BLE001 - a hook must never fail
        return 0


def add_extra_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add ``mcp``, ``setup``, ``uninstall`` and ``guard`` to a ``ucli`` subcommand parser."""
    from .paths import DOCS_URL  # a regular install carries no docs folder: the guides are online

    raw = argparse.RawDescriptionHelpFormatter

    mcp = subparsers.add_parser(
        "mcp",
        help="run the MCP gateway on stdio: UnrealCLI's tools plus the editor's, for any MCP client",
        description="An MCP server over stdio. Lists route, find_tools, where_used, depends_on and more,\n"
                    "answered from the project index, and forwards Unreal's list_toolsets, describe_toolsets,\n"
                    "describe_tools and call_tool to the editor unchanged.",
        epilog=MCP_EPILOG.format(docs=DOCS_URL),
        formatter_class=raw,
    )
    mcp.add_argument("--project", help="the .uproject (or its folder): sets the index and finds the editor that has it open (default: the one around the current folder)")
    mcp.add_argument("--db", help="the graph to read (default: UCLI_DB, else <Project>/Saved/UnrealCLI/graph.db)")
    mcp.add_argument("--mcp", metavar="URL", help="the editor's MCP URL (default: UCLI_MCP_URL, else the running editor of --project, else http://127.0.0.1:8000/mcp)")
    mcp.add_argument("--no-editor", action="store_true", help="serve only UnrealCLI's own tools (for a client already connected to the editor)")
    mcp.add_argument("--max-result-chars", type=int, default=20000, metavar="N", help="cut a text result longer than N characters and serve the rest through 'more' (0 = never cut; default 20000)")
    mcp.add_argument("--timeout", type=float, default=600.0, metavar="SECONDS", help="how long one editor call may take (default 600)")
    mcp.add_argument("--allow-remote", action="store_true", help="allow an editor MCP URL that is not on this machine")
    mcp.set_defaults(run=cmd_mcp)

    setup = subparsers.add_parser(
        "setup",
        help="connect a project to MCP clients (Claude Code by default), showing every change first",
        description="Writes the gateway into each client's MCP config and, for Claude Code, the prompt hook;\n"
                    "enables the UnrealCLI plugin in the .uproject and adds the route instruction to\n"
                    "Config/DefaultGame.ini. Running it again changes nothing.",
        epilog=SETUP_EPILOG.format(docs=DOCS_URL),
        formatter_class=raw,
    )
    setup.add_argument("--project", help="the .uproject (or its folder; default: the one around the current folder)")
    setup.add_argument("--client", action="append", choices=["claude", "codex", "cursor", "gemini", "desktop"], help="a client to configure (repeatable; default: claude). desktop is Claude Desktop")
    setup.add_argument("--dry-run", action="store_true", help="show the changes and write nothing anywhere")
    setup.add_argument("--user", action="store_true", help="also write user-level client configs when the project has none (the only place Claude Desktop reads)")
    setup.add_argument("--name", default="unrealcli", help="the server's name in client configs (default: unrealcli)")
    setup.add_argument("--db", help="the graph the gateway and hooks read (default: UCLI_DB, else <Project>/Saved/UnrealCLI/graph.db)")
    setup.add_argument("--mcp", metavar="URL", help="pin the editor's MCP URL in the gateway's command (default: found at run time)")
    setup.add_argument("--python", help="the Python clients run ucli with (default: this one)")
    setup.add_argument("--plugin-dir", help="the plugin/UnrealCLI folder to enable (default: the one this package belongs to, or the copy a regular install carries)")
    setup.add_argument("--no-hook", action="store_true", help="do not add the Claude Code prompt hook")
    setup.add_argument("--no-plugin", action="store_true", help="leave the .uproject and DefaultGame.ini alone")
    setup.add_argument("--no-instructions", action="store_true", help="leave Config/DefaultGame.ini alone")
    setup.add_argument("--guard", action="store_true", help="also add the Claude Code PreToolUse guard that asks before editor tools that change things")
    setup.add_argument("--allow-reads", action="store_true", help="with --guard: let read-only editor tools run without asking")
    setup.add_argument("--force", action="store_true", help="replace an existing server entry of the same name")
    setup.set_defaults(run=cmd_setup)

    uninstall = subparsers.add_parser(
        "uninstall",
        help="undo what ucli setup wrote for a project",
        epilog=UNINSTALL_EPILOG,
        formatter_class=raw,
    )
    uninstall.add_argument("--project", help="the .uproject (or its folder; default: the one around the current folder)")
    uninstall.add_argument("--dry-run", action="store_true", help="show what would be undone and change nothing")
    uninstall.set_defaults(run=cmd_uninstall)

    guard = subparsers.add_parser(
        "guard",
        help="Claude Code PreToolUse hook for call_tool: asks before editor tools that change things; always exits 0",
        epilog=GUARD_EPILOG,
        formatter_class=raw,
    )
    guard.__class__ = _LenientParser  # a bad argument must not become exit status 2, which blocks the tool call
    guard.add_argument("--db", help="the graph to read access modes from (default: UCLI_DB, else the graph of the session's project)")
    guard.add_argument("--allow-reads", action="store_true", help="answer allow for tools the catalog marks read")
    guard.set_defaults(run=cmd_guard)


def build_parser() -> argparse.ArgumentParser:
    """A parser with only these commands (for tests, and for running them before ``ucli.cli`` lists them)."""
    parser = argparse.ArgumentParser(prog="ucli")
    add_extra_parsers(parser.add_subparsers(dest="command", required=True))
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["guard"]:
        from .guard import guard_main

        return guard_main(argv[1:])
    _reconfigure_output()
    args = build_parser().parse_args(argv)
    return int(args.run(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
