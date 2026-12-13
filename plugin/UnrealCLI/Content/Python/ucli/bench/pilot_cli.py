"""``ucli bench pilot`` subcommands."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import urllib.request
from typing import Any


def _root(args: argparse.Namespace) -> str:
    root = args.root or os.environ.get("UCLI_PILOT_ROOT") or os.path.join(tempfile.gettempdir(), "ucli_pilot")
    if " " in root:
        raise SystemExit(f"the pilot folder must have no space in its path ({root}); pass --root or set UCLI_PILOT_ROOT")
    return os.path.abspath(root)


def _engine(args: argparse.Namespace, root: str) -> str:
    from ..ue.engine import find_engine_root
    from .pilot import PROJECT_NAME, template_dir

    project = os.path.join(template_dir(root, "stock"), f"{PROJECT_NAME}.uproject")
    return find_engine_root(project if os.path.isfile(project) else None, getattr(args, "engine", None))


def _post(port: int, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload or {}).encode("utf-8") if path != "/" else None
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=60) as reply:
        return json.loads(reply.read().decode("utf-8"))


def _templates(args: argparse.Namespace) -> int:
    from ..paths import plugin_dir
    from .pilot import build_templates

    root = _root(args)
    plugin_parent = os.path.dirname(plugin_dir(args.plugin_dir))
    earlier = os.path.dirname(os.path.abspath(args.earlier_plugin_dir.rstrip("\\/"))) if args.earlier_plugin_dir else ""
    found = build_templates(root, _engine(args, root), plugin_parent, args.port, earlier_plugin_parent=earlier)
    for name, info in found.items():
        print(f"{name}: {len(info['tools'])} MCP tools, list_toolsets {info['list_toolsets_chars']:,} chars, instructions {len(info['instructions'])} chars")
    print(f"templates are in {os.path.join(root, 'templates')} (engine content: keep out of version control)")
    return 0


def _validate(args: argparse.Namespace) -> int:
    from .pilot import CONTROLS, load_tasks, validate_tasks

    root = _root(args)
    tasks = load_tasks(args.tasks, args.task or None)
    rows = validate_tasks(tasks, root, _engine(args, root), args.port, args.workers)
    bad = sorted({row["task"] for row in rows if not row["ok"]})
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=1)
    if not args.counts_only:
        for task in tasks:
            marks = []
            for control in CONTROLS:
                row = next(r for r in rows if r["task"] == task.id and r["control"] == control)
                marks.append(f"{control}={'ok' if row['ok'] else 'BAD'}")
            print(f"{task.id:28} {'  '.join(marks)}")
            for row in rows:
                if row["task"] == task.id and not row["ok"]:
                    print(f"    {row['control']}: expected {'pass' if row['expected'] else 'fail'}, got {'pass' if row['passed'] else 'fail'}: {row['detail'][:300]}")
    print(f"{len(tasks) - len(bad)} of {len(tasks)} tasks passed all four controls" + (f"; failing: {', '.join(bad)}" if bad else ""))
    return 1 if bad else 0


def _prepare(args: argparse.Namespace) -> int:
    from ..paths import existing_db_path
    from .pilot import load_tasks
    from .pilot_run import prepare_run

    root = _root(args)
    tasks = load_tasks(args.tasks, args.task or None)
    arms = [arm.strip() for arm in args.arms.split(",") if arm.strip()]
    summary = prepare_run(root, args.run_name, tasks, arms, args.reps, args.lanes, args.seed, existing_db_path(args.db), args.port, args.model, args.effort, args.ucli_root or "")
    print(f"{summary['trials']} trials planned in {summary['run_dir']}")
    if summary["hook_silent_for"]:
        print(f"the prompt hook stays silent for {len(summary['hook_silent_for'])} task(s): {', '.join(summary['hook_silent_for'])}")
    if summary["map_chars"]:
        print(f"name map: {summary['map_chars']:,} characters")
    print(f"workflow script: {summary['workflow']}")
    return 0


def _workflow(args: argparse.Namespace) -> int:
    from .pilot_run import name_map, rebuild_workflow

    root = _root(args)
    run_dir = os.path.join(root, "runs", args.run_name)
    shared = None
    if args.db:
        shared = [name_map(args.db, args.ucli_root or "")]
    skip: set[str] = set()
    if args.skip_checked:
        path = os.path.join(run_dir, "trials.jsonl")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as handle:
                skip = {json.loads(line)["id"] for line in handle if line.strip()}
    summary = rebuild_workflow(run_dir, shared, skip, args.suffix)
    print(f"{summary['trials']} trials in {summary['workflow']} ({summary['bytes']:,} bytes)")
    return 0


def _serve(args: argparse.Namespace) -> int:
    from .pilot import LaneServer, client_command, load_tasks, serve

    root = _root(args)
    run_dir = os.path.join(root, "runs", args.run_name)
    with open(os.path.join(run_dir, "plan.json"), encoding="utf-8") as handle:
        plan = json.load(handle)
    tasks = load_tasks(args.tasks)
    if plan.get("sessions"):
        # A long-session run: the same server, except that "done" only says to stop after a session's last request.
        from .pilot_long import SessionLaneServer

        long_server = SessionLaneServer(root, run_dir, tasks, plan["trials"], _engine(args, root), args.base_port, client_command(run_dir), plan.get("graph_db") or "")
        long_server.set_sessions(plan["sessions"])
        server: LaneServer = long_server
    else:
        server = LaneServer(root, run_dir, tasks, plan["trials"], _engine(args, root), args.base_port, client_command(run_dir), plan.get("graph_db") or "")
    print(f"serving {len(plan['trials'])} trials on http://127.0.0.1:{plan['port']} with {len(server.lanes)} editors from port {args.base_port}", flush=True)
    serve(server, int(plan["port"]))
    print("stopped; every editor is shut down", flush=True)
    return 0


def _status(args: argparse.Namespace) -> int:
    status = _post(args.port, "/")
    print(f"{status['trials']} trials: {status['states']}; passed so far: {status['passed']}")
    for lane in status["lanes"]:
        print(f"  lane {lane['lane']} (port {lane['port']}): trial {lane['position'] + 1} of {lane['of']}  {lane['trial']} {lane['state']} calls={lane['calls']}")
    return 0


def _stop(args: argparse.Namespace) -> int:
    print(_post(args.port, "/v1/stop").get("text"))
    return 0


def _score(args: argparse.Namespace) -> int:
    from .pilot_score import render_text, score_run

    root = _root(args)
    result = score_run(os.path.join(root, "runs", args.run_name), args.transcripts)
    result["split"] = args.split
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=1)
        print(f"wrote {args.out}")
    print(render_text(result))
    return 0


def _sessions(args: argparse.Namespace) -> int:
    from ..paths import existing_db_path
    from .pilot import load_tasks
    from .pilot_long import prepare_sessions

    root = _root(args)
    tasks = load_tasks(args.tasks, args.task or None)
    arms = [arm.strip() for arm in args.arms.split(",") if arm.strip()]
    summary = prepare_sessions(root, args.run_name, tasks, arms, args.size, args.lanes, args.seed, existing_db_path(args.db), args.port, args.model, args.effort)
    sizes = " or ".join(str(size) for size in summary["sizes"])
    print(f"{summary['sessions']} sessions of {sizes} requests ({summary['trials']} requests in all) planned in {summary['run_dir']}")
    if summary["hook_silent"]:
        print(f"the prompt hook adds nothing to {summary['hook_silent']} request(s): its session memory had nothing new for them, or the session had its fill")
    print(f"prompts: {os.path.join(summary['run_dir'], 'prompts.json')}")
    print(f"workflow script: {summary['workflow']}")
    return 0


def _score_sessions(args: argparse.Namespace) -> int:
    from .pilot_long import render_text, score_sessions

    root = _root(args)
    result = score_sessions(os.path.join(root, "runs", args.run_name), args.transcripts)
    result["split"] = args.split
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=1)
        print(f"wrote {args.out}")
    print(render_text(result))
    return 0


def _editors(args: argparse.Namespace) -> int:
    """Keep a few fresh editors up for exploring (task authoring), until the stop file appears."""
    import time

    from .pilot import PROJECT_NAME, Editor, mirror, template_dir

    root = _root(args)
    engine = _engine(args, root)
    stop_file = os.path.join(root, "editors.stop")
    if os.path.exists(stop_file):
        os.remove(stop_file)
    editors = []
    try:
        for index in range(args.count):
            folder = os.path.join(root, "explore", f"e{index}")
            mirror(template_dir(root, args.template), folder)
            editor = Editor(engine, os.path.join(folder, f"{PROJECT_NAME}.uproject"), args.base_port + index, os.path.join(root, "logs", f"explore_e{index}.log"))
            editor.start()
            editors.append(editor)
            time.sleep(2.0)
        for editor in editors:
            editor.wait_ready()
            print(f"ready: {editor.url}", flush=True)
        print(f"{len(editors)} editors up; create {stop_file} to shut them down", flush=True)
        while not os.path.exists(stop_file):
            time.sleep(2.0)
    finally:
        for editor in editors:
            editor.stop()
        import shutil

        shutil.rmtree(os.path.join(root, "explore"), ignore_errors=True)
        if os.path.exists(stop_file):
            os.remove(stop_file)
    print("editors shut down", flush=True)
    return 0


def _probe(args: argparse.Namespace) -> int:
    """One call to a running editor: for exploring while writing a task."""
    import sys

    from ..mcp.client import McpClient, McpError, UnrealMcp
    from .pilot import PYTHON_TOOLSET, result_text

    url = f"http://127.0.0.1:{args.port}/mcp"
    words = list(args.words)
    try:
        with McpClient(url, timeout=180) as client:
            unreal_mcp = UnrealMcp(client)
            if args.what == "list":
                print(unreal_mcp.list_toolsets_text())
                return 0
            if args.what == "describe":
                print(unreal_mcp.describe_toolsets_text(words, include_schemas=args.schemas))
                return 0
            if args.what == "tools":
                print(unreal_mcp.describe_tools_text(words))
                return 0
            if args.what == "py":
                source = open(words[0], encoding="utf-8").read() if words and os.path.isfile(words[0]) else (" ".join(words) or sys.stdin.read())
                result = unreal_mcp.call(PYTHON_TOOLSET, "execute_python", {"script": {"content": source, "language": "Python"}})
            else:
                if len(words) < 2:
                    raise SystemExit("usage: probe call <toolset> <tool> ['<json arguments>']")
                arguments = json.loads(words[2]) if len(words) > 2 else (json.loads(sys.stdin.read() or "{}") if not sys.stdin.isatty() else {})
                result = unreal_mcp.call(words[0], words[1], arguments)
    except McpError as error:
        print(f"error: {error}")
        return 1
    print(result_text(result))
    return 1 if result.get("isError") else 0


def add_pilot_parser(kinds: argparse._SubParsersAction) -> None:
    pilot = kinds.add_parser("pilot", help="end to end: agents do editor tasks in fresh headless editors, with and without UnrealCLI")
    actions = pilot.add_subparsers(dest="pilot_command", required=True)

    def action(name: str, run: Any, text: str) -> argparse.ArgumentParser:
        parser = actions.add_parser(name, help=text)
        parser.add_argument("--root", help="working folder for templates, lanes and runs: a short path with no space (default: UCLI_PILOT_ROOT, else the temp folder)")
        parser.set_defaults(run=run)
        return parser

    templates = action("templates", _templates, "create the template projects every trial starts from")
    templates.add_argument("--engine", help="engine root (or set UCLI_ENGINE)")
    templates.add_argument("--plugin-dir", help="the plugin/UnrealCLI folder of a checkout")
    templates.add_argument(
        "--earlier-plugin-dir",
        help="an earlier copy of the plugin/UnrealCLI folder (for example from a worktree of an older commit): also builds the plugin0 "
        "template from it, with the project instruction of that time, for the route0 setup",
    )
    templates.add_argument("--port", type=int, default=8200)

    validate = action("validate", _validate, "prove each task's check: doing nothing fails, the reference passes twice, the wrong solution fails")
    validate.add_argument("--tasks", required=True, help="folder with one subfolder per task")
    validate.add_argument("--task", action="append", help="only this task (repeatable)")
    validate.add_argument("--engine")
    validate.add_argument("--workers", type=int, default=4, help="editors to run side by side")
    validate.add_argument("--port", type=int, default=8210, help="first editor port")
    validate.add_argument("--counts-only", action="store_true", help="print counts and failing ids only (for a held-out task set)")
    validate.add_argument("--out", help="write every control's result as JSON")

    prepare = action("prepare", _prepare, "plan a run: trial order, prompts, clients and the workflow script")
    prepare.add_argument("--name", dest="run_name", required=True, help="a name for the run")
    prepare.add_argument("--tasks", required=True)
    prepare.add_argument("--task", action="append")
    prepare.add_argument("--arms", default="stock,python,map,route,hook")
    prepare.add_argument("--ucli-root", help="Python folder of another copy of the package (a frozen earlier version) whose hook and name map go into the prompts")
    prepare.add_argument("--reps", type=int, default=1)
    prepare.add_argument("--lanes", type=int, default=8)
    prepare.add_argument("--seed", type=int, default=7)
    prepare.add_argument("--db", help="the graph the prompt hook and the name map read")
    prepare.add_argument("--port", type=int, default=8290, help="lane server port")
    prepare.add_argument("--model", default="opus")
    prepare.add_argument("--effort", default="max")

    workflow = action("workflow", _workflow, "write a prepared run's workflow script again (smaller, or without trials already checked)")
    workflow.add_argument("--name", dest="run_name", required=True, help="the run")
    workflow.add_argument("--db", help="the graph whose name map the prompts repeat (only for runs prepared before shared texts were recorded)")
    workflow.add_argument("--ucli-root")
    workflow.add_argument("--skip-checked", action="store_true", help="leave out trials that already have a verdict")
    workflow.add_argument("--suffix", default="", help="file name suffix, so an earlier script is kept")

    serve = action("serve", _serve, "run the lane server for a prepared run until it is told to stop")
    serve.add_argument("--name", dest="run_name", required=True, help="the run to serve")
    serve.add_argument("--tasks", required=True)
    serve.add_argument("--engine")
    serve.add_argument("--base-port", type=int, default=8201, help="first editor port")

    status = action("status", _status, "what the lane server is doing")
    status.add_argument("--port", type=int, default=8290)

    stop = action("stop", _stop, "check open trials, shut every editor down and stop the lane server")
    stop.add_argument("--port", type=int, default=8290)

    score = action("score", _score, "join the lane server's log with agent transcripts and compare the arms")
    score.add_argument("--name", dest="run_name", required=True, help="the run to score")
    score.add_argument("--transcripts", required=True, action="append", help="folder with the agents' transcripts (repeatable)")
    score.add_argument("--split", default="dev", choices=["dev", "test"])
    score.add_argument("--out", help="write the scored run as JSON")

    sessions = action("sessions", _sessions, "plan a long-session run: each agent gets several tasks, one after another (serve it like any run)")
    sessions.add_argument("--name", dest="run_name", required=True, help="a name for the run")
    sessions.add_argument("--tasks", required=True)
    sessions.add_argument("--task", action="append")
    sessions.add_argument("--arms", default="stock,hook,gateway")
    sessions.add_argument("--size", type=int, default=6, help="tasks per session; the tasks are dealt into sessions as evenly as their number allows")
    sessions.add_argument("--lanes", type=int, default=6, help="editors side by side; a lane runs its sessions one after another")
    sessions.add_argument("--seed", type=int, default=7)
    sessions.add_argument("--db", help="the graph the prompt hook and the gateway read")
    sessions.add_argument("--port", type=int, default=8290, help="lane server port")
    sessions.add_argument("--model", default="opus")
    sessions.add_argument("--effort", default="max")

    score_sessions = action("score-sessions", _score_sessions, "score a long-session run: per session, per request and by session length")
    score_sessions.add_argument("--name", dest="run_name", required=True, help="the run to score")
    score_sessions.add_argument("--transcripts", required=True, action="append", help="folder with the agents' transcripts (repeatable)")
    score_sessions.add_argument("--split", default="dev", choices=["dev", "test"])
    score_sessions.add_argument("--out", help="write the scored run as JSON")

    editors = action("editors", _editors, "keep a few fresh editors up for exploring, until <root>/editors.stop appears")
    editors.add_argument("--count", type=int, default=1)
    editors.add_argument("--base-port", type=int, default=8401)
    editors.add_argument("--template", default="stock", choices=["stock", "plugin"])
    editors.add_argument("--engine")

    probe = action("probe", _probe, "one call to a running editor: list, describe <toolsets>, tools <names>, call <toolset> <tool> <json>, py <file or code>")
    probe.add_argument("what", choices=["list", "describe", "tools", "call", "py"])
    probe.add_argument("words", nargs="*")
    probe.add_argument("--port", type=int, required=True)
    probe.add_argument("--schemas", action="store_true", help="with describe: include input and output schemas")
