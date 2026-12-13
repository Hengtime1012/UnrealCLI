"""Scoring a pilot run: the lane server's log joined with token counts from agent transcripts.

Two independent records exist for every trial. The lane server logged each tool call it
forwarded (which tool, how many characters came back, whether it failed) and the verdict
of the task's check. The agent harness wrote a transcript whose assistant messages carry
the token usage the API reported. This module joins them by trial id and compares arms
task by task.

What is counted exactly: tool calls, result characters, check verdicts, and API-reported
tokens. What is derived: dollar cost (tokens times list prices) and context growth (the
prompt size of the last request minus that of the first).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import statistics
from typing import Any

from ..cost import PRICE_SOURCE, PRICES
from .pilot import CONTROLS, MAX_CALLS, MAX_TRIAL_SECONDS, PAGE_CHARS

TRIAL_IN_PROMPT = re.compile(r"[\\/]t[\\/]([a-z2-9]{6})\.py")
USAGE_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
METRICS = ("calls", "turns", "task_context_tokens", "context_growth_tokens", "prompt_tokens_processed", "output_tokens", "cost_usd", "result_chars", "seconds")
# Measures added after the first published results. They are summarized like METRICS, and
# their paired intervals are drawn from a generator of their own, so adding one never moves
# an interval that was already published.
LATER_METRICS = ("delivered_chars",)
OWN_TOOLS = ("route", "find_tools", "where_used", "depends_on", "refresh")  # UnrealCLI's tools, whichever way they are reached
# An answer sent to the client on standard input: a heredoc or a redirect after "done", or a pipe into the client.
DONE_PIPED = re.compile(r"\.py[\"']?\s+done\s*<|\|\s*\S*python[\w.]*\s+\S+\.py[\"']?\s+done\s*$", re.MULTILINE)
# The closing line the gateway puts on a result it cut to its budget (ucli/gateway.py).
BUDGET_CUT = re.compile(r"\[unrealcli: cut at ([\d,]+) of ([\d,]+) characters; ([\d,]+) remain")


def _lines(path: str) -> list[dict[str, Any]]:
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def read_transcript(path: str) -> dict[str, Any] | None:
    """Token usage and tool use of one agent transcript, or None if it is not a trial's."""
    trial = ""
    order: list[str] = []
    usage: dict[str, dict[str, int]] = {}
    long_writes: dict[str, int] = {}
    tools: dict[str, int] = {}
    off_script: list[str] = []
    model = ""
    prefix = ""
    piped = 0
    for row in _lines(path):
        attachment = row.get("attachment")
        if not prefix and isinstance(attachment, dict) and attachment.get("type") == "instructions":
            # The standing instructions the harness put in front of the agent (project and user
            # instruction files, a memory index): part of the fixed prefix, and not the pilot's to set.
            prefix = hashlib.sha256(json.dumps(attachment, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        message = row.get("message")
        if not isinstance(message, dict) or row.get("type", message.get("role")) != message.get("role"):
            continue  # an "api-request-blob" row repeats an earlier message inside a later request: not a turn
        content = message.get("content")
        if message.get("role") == "user" and not trial:
            text = content if isinstance(content, str) else " ".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict))
            found = TRIAL_IN_PROMPT.search(text)
            if found:
                trial = found.group(1)
        if message.get("role") != "assistant":
            continue
        model = str(message.get("model") or model)
        ident = str(message.get("id") or row.get("uuid") or "")
        if not ident:
            continue
        reported = message.get("usage") or {}
        if ident not in usage:
            usage[ident] = dict.fromkeys(USAGE_FIELDS, 0)
            order.append(ident)
        for name in USAGE_FIELDS:
            value = reported.get(name)
            if isinstance(value, int):
                usage[ident][name] = max(usage[ident][name], value)  # the same message is logged once per content block
        creation = reported.get("cache_creation")
        if isinstance(creation, dict) and isinstance(creation.get("ephemeral_1h_input_tokens"), int):
            long_writes[ident] = max(long_writes.get(ident, 0), creation["ephemeral_1h_input_tokens"])
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = str(block.get("name") or "")
            tools[name] = tools.get(name, 0) + 1
            command = str((block.get("input") or {}).get("command") or "")
            if name == "Skill":
                continue  # the session's standing instructions can make an agent load a skill; counted in "skill_loads", not as off-script
            if name == "Bash" and DONE_PIPED.search(command.strip()):
                piped += 1
            if name != "Bash" or (trial and f"/t/{trial}.py" not in command.replace("\\", "/")):
                off_script.append(f"{name}: {command[:120]}" if command else name)
    if not trial or not order:
        return None
    prompts = [usage[i]["input_tokens"] + usage[i]["cache_creation_input_tokens"] + usage[i]["cache_read_input_tokens"] for i in order]
    totals = {name: sum(usage[i][name] for i in order) for name in USAGE_FIELDS}
    price = PRICES.get(model) or PRICES["claude-opus-5-5"]
    writes_1h = sum(long_writes.values())
    writes_5m = totals["cache_creation_input_tokens"] - writes_1h
    cost = (
        price.input_cost(totals["input_tokens"])
        + price.input_cost(writes_5m) * price.cache_write_multiplier
        + price.input_cost(writes_1h) * 2.0  # one-hour cache entries are written at twice the input price
        + price.input_cost(totals["cache_read_input_tokens"]) * price.cache_read_multiplier
        + price.output_cost(totals["output_tokens"])
    )
    # The same tokens priced as if every cache write were a five-minute entry, which is what
    # an API user gets by default. The harness that ran the agents may write one-hour entries.
    standard = (
        price.input_cost(totals["input_tokens"])
        + price.input_cost(totals["cache_creation_input_tokens"]) * price.cache_write_multiplier
        + price.input_cost(totals["cache_read_input_tokens"]) * price.cache_read_multiplier
        + price.output_cost(totals["output_tokens"])
    )
    return {
        "trial": trial,
        "model": model,
        "turns": len(order),
        "first_prompt_tokens": prompts[0],
        "last_prompt_tokens": prompts[-1],
        "context_growth_tokens": prompts[-1] - prompts[0],
        "prompt_tokens_processed": sum(prompts),
        "output_tokens": totals["output_tokens"],
        "usage": totals,
        "cost_usd": round(standard, 6),
        "cost_as_billed_usd": round(cost, 6),
        "agent_tool_uses": tools,
        "off_script": off_script[:20],
        "skill_loads": tools.get("Skill", 0),
        "done_piped": piped,
        "prefix_digest": prefix,
    }


def read_transcripts(folder: str) -> dict[str, dict[str, Any]]:
    """Every trial transcript under ``folder`` (searched recursively), by trial id; the last one wins."""
    found: dict[str, dict[str, Any]] = {}
    for base, _dirs, names in os.walk(folder):
        for name in sorted(names):
            if name.endswith(".jsonl") and name.startswith("agent-"):
                parsed = read_transcript(os.path.join(base, name))
                if parsed:
                    found[parsed["trial"]] = parsed
    return found


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if not total:
        return 0.0, 0.0
    share = successes / total
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    denominator = 1 + z * z / total
    center = share + z * z / (2 * total)
    return max(0.0, (center - spread) / denominator), min(1.0, (center + spread) / denominator)


def _summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"n": 0, "mean": 0.0, "median": 0.0}
    return {"n": len(values), "mean": round(statistics.fmean(values), 4), "median": round(statistics.median(values), 4)}


def _bootstrap(differences: list[float], draws: int, rng: random.Random) -> tuple[float, float]:
    if len(differences) < 2:
        return 0.0, 0.0
    means = sorted(statistics.fmean(rng.choices(differences, k=len(differences))) for _ in range(draws))
    return means[int(0.025 * draws)], means[min(draws - 1, int(0.975 * draws))]


def run_provenance() -> dict[str, Any]:
    """Digests of the code a pilot run exercises, taken when the run is scored.

    Score a run before changing the code it ran: the digests describe the files as they
    are at scoring time.
    """
    from .evalset import file_hash, provenance

    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    root = os.path.dirname(package)
    record = provenance()
    record["pilot_sha256_16"] = {
        name: file_hash(os.path.join(package, *name.split("/")))
        for name in ("bench/pilot.py", "bench/pilot_run.py", "bench/pilot_score.py", "gateway.py", "project_instructions.py", "data/lexicon.json")
    }
    editor = ["unrealcli.py"] + sorted(
        f"unrealcli_editor/{name}" for name in os.listdir(os.path.join(root, "unrealcli_editor")) if name.endswith(".py")
    ) if os.path.isdir(os.path.join(root, "unrealcli_editor")) else []
    record["editor_plugin_sha256_16"] = {name: file_hash(os.path.join(root, *name.split("/"))) for name in editor}
    return record


def setup_provenance(run_dir: str, arms: list[str]) -> dict[str, Any]:
    """What each setup's editor ran, read from the run's template projects while they exist:
    the template, the project instruction its MCP server sent, and digests of the plugin the
    template enabled. A setup whose template is gone is left out."""
    from .evalset import file_hash
    from .pilot import TEMPLATE_OF_ARM

    root = os.path.dirname(os.path.dirname(os.path.abspath(run_dir)))
    found: dict[str, Any] = {}
    for arm in arms:
        template = TEMPLATE_OF_ARM.get(arm, "stock")
        folder = os.path.join(root, "templates", template)
        if not os.path.isdir(folder):
            continue
        entry: dict[str, Any] = {"template": template}
        try:
            with open(os.path.join(root, "templates", f"{template}.client.json"), encoding="utf-8") as handle:
                instructions = str(json.load(handle).get("instructions") or "")
            entry["instructions_chars"] = len(instructions)
            if instructions:
                entry["instructions_sha256_16"] = hashlib.sha256(instructions.encode("utf-8")).hexdigest()[:16]
                entry["instructions_name_find_tools"] = "find_tools" in instructions
        except (OSError, ValueError):
            pass
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".uproject"):
                continue
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    extra = json.load(handle).get("AdditionalPluginDirectories") or []
            except (OSError, ValueError):
                extra = []
            for parent in extra:
                python = os.path.join(str(parent), "UnrealCLI", "Content", "Python")
                digests = {
                    short: file_hash(os.path.join(python, *short.split("/")))
                    for short in ("ucli/data/lexicon.json", "unrealcli.py")
                    if os.path.isfile(os.path.join(python, *short.split("/")))
                }
                if digests:
                    entry["plugin_sha256_16"] = digests
        found[arm] = entry
    return found


def budget_cuts(run_dir: str, ident: str) -> dict[int, tuple[int, int]]:
    """The results of one trial that the gateway cut to its result budget, by call number: the
    result's full size and how many characters the cut left out. Read from the payloads the lane
    server logged. A reply to ``more`` is a further part of a result already counted."""
    path = os.path.join(run_dir, "payloads", f"{ident}.jsonl")
    cuts: dict[int, tuple[int, int]] = {}
    for row in _lines(path):
        if row.get("tool") == "more":
            continue
        result = row.get("result")
        found = BUDGET_CUT.search(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
        if found:
            cuts[int(row.get("n") or 0)] = (int(found.group(2).replace(",", "")), int(found.group(3).replace(",", "")))
    return cuts


def score_run(run_dir: str, transcripts: str | list[str], baseline: str = "stock", draws: int = 5000, seed: int = 7) -> dict[str, Any]:
    """Join the run's logs and transcripts and compare every arm with ``baseline``."""
    with open(os.path.join(run_dir, "plan.json"), encoding="utf-8") as handle:
        plan = json.load(handle)
    agents: dict[str, dict[str, Any]] = {}
    for folder in [transcripts] if isinstance(transcripts, str) else transcripts:
        agents.update(read_transcripts(folder))
    checked = {row["id"]: row for row in _lines(os.path.join(run_dir, "trials.jsonl"))}
    by_tool: dict[str, dict[str, int]] = {}
    sequences: dict[str, list[list[Any]]] = {}
    for call in _lines(os.path.join(run_dir, "calls.jsonl")):
        trial, tool = str(call.get("trial")), str(call.get("tool"))
        if tool == "more" and "result_chars" not in call:
            # The lane server's next page of a long result: not a tool call. What it delivered
            # belongs to the call whose result is being paged.
            name = "more"
            if sequences.get(trial):
                sequences[trial][-1][4] += int(call.get("delivered_chars") or 0)
        else:
            # What was called, by identifier, and how much came back: no arguments, no result text.
            toolset, tool_name = str(call.get("toolset_name") or ""), str(call.get("tool_name") or "")
            target = f"{toolset}.{tool_name}".strip(".") if tool == "call_tool" else tool
            returned = int(call.get("result_chars") or 0)
            delivered = int(call["delivered_chars"]) if isinstance(call.get("delivered_chars"), int) else returned
            sequences.setdefault(trial, []).append([target, returned, bool(call.get("is_error")), float(call.get("t") or 0), delivered, int(call.get("n") or 0)])
            if tool == "call_tool" and toolset.startswith("unrealcli."):
                name = tool_name if tool_name in OWN_TOOLS else "call_tool:router"  # the plugin's tools by name, as the gateway's are
            elif tool == "more":
                name = "more:cursor"  # the gateway's own "more", called with a cursor: a tool call
            else:
                name = tool
        counts = by_tool.setdefault(trial, {})
        counts[name] = counts.get(name, 0) + 1

    trials = []
    for planned in plan["trials"]:
        ident = planned["id"]
        server = checked.get(ident) or {}
        agent = agents.get(ident) or {}
        check = server.get("check") or {}
        # Each call: what it was, the characters the tool returned in full, whether it failed,
        # when, and the characters that reached the agent (pages it asked for included). A
        # result the gateway cut to its budget counts in full as returned, like a paged one.
        cuts = budget_cuts(run_dir, ident)
        calls_made = sequences.get(ident, [])
        started = calls_made[0][3] if calls_made else 0.0
        log, uncounted = [], 0
        for target, returned, failed, when, delivered, number in calls_made:
            if number in cuts and cuts[number][0] > returned:
                uncounted += cuts[number][0] - returned
                returned = cuts[number][0]
            elif target == "more":
                uncounted -= returned  # a further part of a result whose full size is already counted
                returned = 0
            log.append([target, returned, failed, round(when - started, 1), delivered])
        row: dict[str, Any] = {
            "id": ident,
            "task": planned["task"],
            "arm": planned["arm"],
            "rep": planned["rep"],
            "prompt_chars": planned.get("prompt_chars", 0),
            "hook_chars": planned.get("hook_chars", 0),
            "ran": bool(server) and bool(agent),
            "passed": bool(check.get("passed")),
            "check_error": bool(check.get("error")) or server.get("state") == "failed",
            "done_called": bool(server.get("done_called")),
            # How much of an answer reached the check, and for a trial that did not pass, what
            # the check said about it. The answer's text itself stays in the run folder.
            "answer_chars": len(str(server.get("answer") or "")),
            "check_detail": "" if check.get("passed") else str(check.get("detail") or check.get("error") or "")[:300],
            # Results the gateway cut to its budget, and the characters those cuts left out.
            "budget_cuts": len(cuts),
            "budget_cut_chars": sum(left_out for _full, left_out in cuts.values()),
            "answer_piped": bool(agent.get("done_piped")),
            "skill_loads": int(agent.get("skill_loads") or 0),
            "prefix_digest": str(agent.get("prefix_digest") or ""),
            "calls": int(server.get("calls") or 0),
            "errors": int(server.get("errors") or 0),
            "result_chars": int(server.get("result_chars") or 0) + uncounted,
            "delivered_chars": int(server.get("delivered_chars") or 0),
            "seconds": round(float(server.get("finished") or 0) - float(server.get("first_call") or 0), 1) if server.get("first_call") and server.get("finished") else 0.0,
            "calls_by_tool": by_tool.get(ident, {}),
            "call_log": log,
            "off_script": len(agent.get("off_script") or []),
        }
        for name in ("turns", "first_prompt_tokens", "last_prompt_tokens", "context_growth_tokens", "prompt_tokens_processed", "output_tokens", "cost_usd", "cost_as_billed_usd", "model"):
            row[name] = agent.get(name, "" if name == "model" else 0)
        trials.append(row)

    # What a task added to the context: the size of the last request minus the smallest first
    # request any arm sent for that task. The smallest first request is the harness's own
    # prefix plus the bare task prompt, so what an arm adds up front (a hook's pack, a pinned
    # map) counts against that arm, and the harness's constant prefix does not count at all.
    floor: dict[str, int] = {}
    for row in trials:
        if row["ran"] and row["first_prompt_tokens"]:
            floor[row["task"]] = min(floor.get(row["task"], row["first_prompt_tokens"]), row["first_prompt_tokens"])
    for row in trials:
        row["task_context_tokens"] = max(0, row["last_prompt_tokens"] - floor.get(row["task"], 0)) if row["ran"] else 0

    valid = [row for row in trials if row["ran"] and not row["check_error"]]
    arms: dict[str, Any] = {}
    for arm in plan["arms"]:
        rows = [row for row in valid if row["arm"] == arm]
        passed = [row for row in rows if row["passed"]]
        low, high = wilson(len(passed), len(rows))
        arms[arm] = {
            "trials": len(rows),
            "passed": len(passed),
            "pass_rate": round(len(passed) / len(rows), 4) if rows else 0.0,
            "pass_rate_interval": [round(low, 4), round(high, 4)],
            "off_script_trials": sum(1 for row in rows if row["off_script"]),
            "all": {metric: _summary([float(row[metric]) for row in rows]) for metric in METRICS + LATER_METRICS},
            "passed_only": {metric: _summary([float(row[metric]) for row in passed]) for metric in METRICS + LATER_METRICS},
            "calls_by_tool_mean": {
                name: round(sum(row["calls_by_tool"].get(name, 0) for row in rows) / len(rows), 3)
                for name in sorted({name for row in rows for name in row["calls_by_tool"]})
            } if rows else {},
        }

    # Paired by task: a task's value under an arm is the mean over its repeats.
    rng = random.Random(seed)
    paired: dict[str, Any] = {}
    cell: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in valid:
        cell.setdefault((row["task"], row["arm"]), []).append(row)
    for arm in plan["arms"]:
        if arm == baseline:
            continue
        tasks = sorted(task for (task, name) in cell if name == arm and (task, baseline) in cell)
        entry: dict[str, Any] = {"tasks": len(tasks), "metrics": {}}
        for metric in METRICS:
            base = [statistics.fmean(float(row[metric]) for row in cell[(task, baseline)]) for task in tasks]
            other = [statistics.fmean(float(row[metric]) for row in cell[(task, arm)]) for task in tasks]
            differences = [b - a for a, b in zip(base, other)]
            low, high = _bootstrap(differences, draws, rng)
            base_mean = statistics.fmean(base) if base else 0.0
            entry["metrics"][metric] = {
                "baseline_mean": round(base_mean, 4),
                "arm_mean": round(statistics.fmean(other), 4) if other else 0.0,
                "mean_difference": round(statistics.fmean(differences), 4) if differences else 0.0,
                "interval": [round(low, 4), round(high, 4)],
                "relative": round(statistics.fmean(differences) / base_mean, 4) if base_mean else 0.0,
                "tasks_lower": sum(1 for d in differences if d < 0),
                "tasks_higher": sum(1 for d in differences if d > 0),
            }
        pass_base = [statistics.fmean(float(row["passed"]) for row in cell[(task, baseline)]) for task in tasks]
        pass_arm = [statistics.fmean(float(row["passed"]) for row in cell[(task, arm)]) for task in tasks]
        differences = [b - a for a, b in zip(pass_base, pass_arm)]
        low, high = _bootstrap(differences, draws, rng)
        entry["pass_rate"] = {
            "baseline_mean": round(statistics.fmean(pass_base), 4) if pass_base else 0.0,
            "arm_mean": round(statistics.fmean(pass_arm), 4) if pass_arm else 0.0,
            "mean_difference": round(statistics.fmean(differences), 4) if differences else 0.0,
            "interval": [round(low, 4), round(high, 4)],
        }
        paired[arm] = entry
    later = random.Random(seed + 1)
    for arm, entry in paired.items():
        tasks = sorted(task for (task, name) in cell if name == arm and (task, baseline) in cell)
        for metric in LATER_METRICS:
            base = [statistics.fmean(float(row[metric]) for row in cell[(task, baseline)]) for task in tasks]
            other = [statistics.fmean(float(row[metric]) for row in cell[(task, arm)]) for task in tasks]
            differences = [b - a for a, b in zip(base, other)]
            low, high = _bootstrap(differences, draws, later)
            base_mean = statistics.fmean(base) if base else 0.0
            entry["metrics"][metric] = {
                "baseline_mean": round(base_mean, 4),
                "arm_mean": round(statistics.fmean(other), 4) if other else 0.0,
                "mean_difference": round(statistics.fmean(differences), 4) if differences else 0.0,
                "interval": [round(low, 4), round(high, 4)],
                "relative": round(statistics.fmean(differences) / base_mean, 4) if base_mean else 0.0,
                "tasks_lower": sum(1 for d in differences if d < 0),
                "tasks_higher": sum(1 for d in differences if d > 0),
            }

    models = sorted({row["model"] for row in trials if row["model"]})
    prefixes: dict[str, int] = {}
    for row in valid:
        if row["prefix_digest"]:
            prefixes[row["prefix_digest"]] = prefixes.get(row["prefix_digest"], 0) + 1
    record = run_provenance()
    setups = setup_provenance(run_dir, list(plan["arms"]))
    if setups:
        record["setups"] = setups
    from ..gateway import DEFAULT_MAX_RESULT_CHARS

    return {
        "run": plan.get("run"),
        "model": models,
        "effort": plan.get("effort"),
        "reps": plan.get("reps"),
        "arms_order": plan["arms"],
        "baseline": baseline,
        "price_source": PRICE_SOURCE,
        "provenance": record,
        "settings": {
            "page_chars": PAGE_CHARS,
            "gateway_max_result_chars": DEFAULT_MAX_RESULT_CHARS,
            # How many scored trials started under each version of the session's standing
            # instructions (by digest): more than one means the fixed prefix changed during the run.
            "prefix_versions": prefixes,
            "max_calls": MAX_CALLS,
            "max_trial_seconds": MAX_TRIAL_SECONDS,
            "controls": list(CONTROLS),
            "bootstrap_draws": draws,
            "bootstrap_seed": seed,
            "plan_seed": plan.get("seed"),
        },
        "planned": len(trials),
        "scored": len(valid),
        "not_run": sum(1 for row in trials if not row["ran"]),
        "check_errors": sum(1 for row in trials if row["ran"] and row["check_error"]),
        "arms": arms,
        "paired_vs_baseline": paired,
        "trials": trials,
    }


def render_text(result: dict[str, Any]) -> str:
    """A terminal summary of a scored run."""
    lines = [
        f"run {result['run']}: {result['scored']} of {result['planned']} trials scored "
        f"({result['not_run']} not run, {result['check_errors']} check errors); model {', '.join(result['model']) or '?'}",
        f"{'arm':7} {'pass':>9} {'calls':>7} {'turns':>7} {'task tokens':>11} {'output tok':>11} {'cost $':>8} {'result chars':>13} {'off-script':>10}",
    ]
    for arm in result["arms_order"]:
        data = result["arms"][arm]
        everything = data["all"]
        lines.append(
            f"{arm:7} {data['passed']:>4}/{data['trials']:<4} {everything['calls']['mean']:>7.1f} {everything['turns']['mean']:>7.1f} "
            f"{everything['task_context_tokens']['mean']:>11,.0f} {everything['output_tokens']['mean']:>11,.0f} {everything['cost_usd']['mean']:>8.3f} "
            f"{everything['result_chars']['mean']:>13,.0f} {data['off_script_trials']:>10}"
        )
    for arm, entry in result["paired_vs_baseline"].items():
        lines.append(f"{arm} vs {result['baseline']} over {entry['tasks']} tasks (mean difference, 95% interval):")
        for metric in ("calls", "turns", "task_context_tokens", "result_chars", "output_tokens", "cost_usd"):
            value = entry["metrics"][metric]
            lines.append(
                f"  {metric:24} {value['mean_difference']:>12,.3f}  [{value['interval'][0]:,.3f}, {value['interval'][1]:,.3f}]  "
                f"{value['relative']:+.0%}  lower on {value['tasks_lower']}, higher on {value['tasks_higher']}"
            )
        rate = entry["pass_rate"]
        lines.append(f"  {'pass rate':24} {rate['mean_difference']:>+12.3f}  [{rate['interval'][0]:+.3f}, {rate['interval'][1]:+.3f}]")
    return "\n".join(lines)
