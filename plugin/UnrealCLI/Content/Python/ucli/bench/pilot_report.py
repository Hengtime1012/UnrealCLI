"""Markdown for scored pilot runs: the end-to-end part of the benchmark page and the README's PILOT block.

A scored run is the dictionary ``ucli.bench.pilot_score.score_run`` returns (``ucli bench pilot
score --out``): ``arms_order``, ``arms[arm]`` with pass counts and per-metric means,
``paired_vs_baseline`` with bootstrap intervals over tasks, and ``trials`` with each trial's own
numbers, plus ``settings`` (paging limit, budgets, validation controls, bootstrap draws and
seed) and ``provenance`` (code digests) in runs scored since those were recorded. Every number
printed here is read from that dictionary, and the sentences are built from the same numbers,
so the page cannot drift from the results. No list of arms is assumed: the known arms have
labels, and any other arm is shown by its id. One pairing ``score_run`` does not make, an
arm on the old code against the same arm on the current code (``route0`` against ``route``),
is computed here from the trials with the scorer's own bootstrap (``paired_between``).
Tasks are called "held-out" only in a run on the test split.
"""

from __future__ import annotations

import inspect
import random
import statistics
from typing import Any

from .pilot_score import LATER_METRICS, METRICS, _bootstrap, score_run

# The labels of the four arms the pilot figures name are the figures' own
# (ucli.bench.charts.PILOT_ARM_LABELS), so a table and the figure under it agree.
ARM_LABELS = {
    "stock": "Unreal tool search",
    "python": "Python path (instructed)",
    "map": "Pinned name map",
    "route": "UnrealCLI route call",
    "hook": "UnrealCLI prompt hook",
    "gateway": "UnrealCLI gateway",
    "route0": "UnrealCLI route call (before the fixes)",
    "hook0": "UnrealCLI prompt hook (before the fixes)",
}
# "{budget}" is the gateway's result budget in characters, from the run's settings.
ARM_SETUPS = {
    "stock": "the engine's own tool search alone (`list_toolsets`, `describe_toolsets`, `describe_tools` and `call_tool`)",
    "python": "the same tools, plus a project instruction written for this pilot that sends the agent to the engine's Python toolset, to look APIs up with its symbol search and do the work in a few scripts (the path the engine's own guide for agents recommends; the wording is ours, not Epic's)",
    "map": "the same tools, plus a name-only map of every tool (`ucli map`) pinned in front of the request",
    "route": "the UnrealCLI plugin enabled in the editor, plus the project instruction `ucli setup` writes: call its `route` tool first, and its `find_tools` before `list_toolsets`, \"which is a very long list\"",
    "hook": "the same tools as Unreal tool search, plus the pack the UnrealCLI prompt hook would add, appended to the request",
    "gateway": "the editor reached through the UnrealCLI gateway: the `Gateway` class that `ucli mcp` serves, run inside the lane server. It adds `route` and `find_tools` to the engine's tools, its instructions say to try `find_tools` before `list_toolsets`, and it cuts a result longer than {budget} characters to its first part and a cursor",
    "route0": "the route call setup as it was before the fixes: the plugin's earlier code and its earlier project instruction, which named `route` and not `find_tools`; run on the same tasks to measure what the fixes changed",
    "hook0": "the prompt hook setup as it was before the fixes, run on the same tasks to measure what the fixes changed",
}
BEFORE_AND_AFTER = (("route0", "route"), ("hook0", "hook"))  # the same setup on the old code, then on the current code
OURS = ("route", "hook", "gateway", "route0", "hook0")  # shown in bold
CURRENT = ("route", "hook", "gateway")  # the summary's arms: what UnrealCLI ships now
NO_UNREALCLI = ("stock", "python")  # setups that never touch UnrealCLI's code
MODEL_NAMES = {"claude-opus-5-5": "Claude Opus 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5"}
# What a trial's context grew by: the scorer's own measure, or (older results) the raw size
# of the last request.
CONTEXT_COLUMNS = {"task_context_tokens": "Tokens the task added", "last_prompt_tokens": "Context at the last request (tokens)"}
# What "tokens the task added" measures, in a few words: the last request minus the smallest
# first request any setup sent for the task, so a setup's up-front text counts against it.
CONTEXT_GLOSS = "how far the agent's context grew beyond the bare request, counting what a setup adds up front"
# Kinds of call as ``calls_by_tool`` counts them, in the order a discovery conversation runs.
KINDS = (
    ("list_toolsets", "`list_toolsets`"),
    ("describe_toolsets", "`describe_toolsets`"),
    ("describe_tools", "`describe_tools`"),
    ("call_tool:router", "UnrealCLI tools via `call_tool`"),  # results scored before the plugin's tools were counted by name
    ("route", "`route`"),
    ("find_tools", "`find_tools`"),
    ("where_used", "`where_used`"),
    ("depends_on", "`depends_on`"),
    ("refresh", "`refresh`"),
    ("more:cursor", "`more` with a cursor (gateway)"),
    ("call_tool", "Engine tools via `call_tool`"),
    ("more", "`more` (next page)"),
)


# -- reading a scored run --------------------------------------------------------------------


def label(arm: str) -> str:
    return ARM_LABELS.get(arm, arm)


def shown(arm: str) -> str:
    """An arm's label, in bold for UnrealCLI's own setups."""
    return f"**{label(arm)}**" if arm in OURS else label(arm)


def present_arms(result: dict[str, Any]) -> list[str]:
    """The run's arms in its own order, leaving out any that has no scored trial."""
    data = result.get("arms") or {}
    order = list(result.get("arms_order") or data)
    return [arm for arm in order if (data.get(arm) or {}).get("trials")]


def scored_trials(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in result.get("trials") or [] if row.get("ran") and not row.get("check_error")]


def task_ids(result: dict[str, Any]) -> list[str]:
    return sorted({str(row.get("task")) for row in result.get("trials") or [] if row.get("task")})


def held_out(result: dict[str, Any] | None) -> bool:
    """A run on the held-out test tasks: those were run once, with frozen code."""
    return str((result or {}).get("split") or "") == "test"


def task_noun(result: dict[str, Any] | None) -> str:
    """How the page names a run's tasks: "held-out tasks" only for a run on the test split."""
    return "held-out tasks" if held_out(result) else "tasks"


def repeats(result: dict[str, Any]) -> int:
    """Trials per task and arm: the plan's own count, else the largest cell in the trials."""
    if result.get("reps"):
        return int(result["reps"])
    cells: dict[tuple[str, str], int] = {}
    for row in result.get("trials") or []:
        key = (str(row.get("task")), str(row.get("arm")))
        cells[key] = cells.get(key, 0) + 1
    return max(cells.values(), default=1)


def context_metric(result: dict[str, Any]) -> str:
    summaries = [(data or {}).get("all") or {} for data in (result.get("arms") or {}).values()]
    return next((metric for metric in CONTEXT_COLUMNS if any(metric in summary for summary in summaries)), "task_context_tokens")


def model_name(result: dict[str, Any]) -> str:
    models = result.get("model") or []
    models = [models] if isinstance(models, str) else list(models)
    return ", ".join(MODEL_NAMES.get(str(model), str(model)) for model in models) or "a model that was not recorded"


def mean(result: dict[str, Any], arm: str, metric: str) -> float:
    return float(((((result.get("arms") or {}).get(arm) or {}).get("all") or {}).get(metric) or {}).get("mean") or 0.0)


def called(result: dict[str, Any], arm: str, kind: str) -> tuple[int, int]:
    """How many scored trials of an arm made a kind of call at least once, and how many there are."""
    rows = [row for row in scored_trials(result) if row.get("arm") == arm]
    return sum(1 for row in rows if (row.get("calls_by_tool") or {}).get(kind)), len(rows)


def smallest_first_request(results: list[dict[str, Any]]) -> int:
    """The smallest first request (prompt tokens) any scored trial sent: the fixed prefix every agent carries."""
    firsts = [int(row.get("first_prompt_tokens") or 0) for result in results for row in scored_trials(result)]
    return min((value for value in firsts if value > 0), default=0)


# -- formatting --------------------------------------------------------------------------------


def _int(value: float) -> str:
    return f"{value:,.0f}"


def _one(value: float) -> str:
    return f"{value:,.1f}"


def _usd(value: float) -> str:
    return f"${value:,.2f}"


def _pct(value: float) -> str:
    return f"{100 * value:.0f}%"


def _signed(value: float, digits: int = 0, suffix: str = "") -> str:
    """A signed number that never reads "-0"."""
    rounded = round(value, digits)
    if rounded == 0:
        return f"{0:.{digits}f}{suffix}"
    return f"{rounded:+,.{digits}f}{suffix}"


def join_names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _unit(result: dict[str, Any]) -> str:
    return "Tasks" if repeats(result) == 1 else "Trials"


def _passed_cell(data: dict[str, Any]) -> str:
    low, high = (data.get("pass_rate_interval") or [0.0, 0.0])[:2]
    return f"{data.get('passed', 0)} of {data.get('trials', 0)} ({_pct(low)} to {_pct(high)})"


# -- tables ------------------------------------------------------------------------------------


def gateway_budget(results: list[dict[str, Any]]) -> int:
    """The gateway's result budget in characters: the one the runs recorded, else the code's."""
    for result in results:
        recorded = (result.get("settings") or {}).get("gateway_max_result_chars")
        if recorded:
            return int(recorded)
    from ..gateway import DEFAULT_MAX_RESULT_CHARS

    return int(DEFAULT_MAX_RESULT_CHARS)


def setups_list(arms: list[str], results: list[dict[str, Any]] | None = None) -> list[str]:
    """One line per setup: what the agent had."""
    budget = f"{gateway_budget(results or []):,}"
    return [f"- **{label(arm)}** (`{arm}`): {ARM_SETUPS.get(arm, 'a setup this page has no description for').replace('{budget}', budget)}." for arm in arms]


def run_line(result: dict[str, Any], tasks_word: str | None = None) -> str:
    """How big the run was and what went wrong, in one sentence. The tasks are "held-out tasks"
    only for a run on the test split, unless ``tasks_word`` names them otherwise."""
    tasks_word = tasks_word or task_noun(result)
    arms = present_arms(result)
    reps = repeats(result)
    trouble = []
    if result.get("not_run"):
        trouble.append(f"{result['not_run']} did not run")
    if result.get("check_errors"):
        trouble.append(f"{result['check_errors']} were set aside because the editor or the check failed")
    off = sum(int((data or {}).get("off_script_trials") or 0) for data in (result.get("arms") or {}).values())
    if off:
        trouble.append(f"in {off} the agent also used a tool other than the editor client")
    return (
        f"{len(task_ids(result))} {tasks_word}, {len(arms)} setups, {reps} run{'' if reps == 1 else 's'} of each: "
        f"{result.get('planned', 0)} trials, {result.get('scored', 0)} scored" + (f" ({'; '.join(trouble)})" if trouble else "") + ". "
        f"Model: {model_name(result)}" + (f", {result['effort']} effort" if result.get("effort") else "") + "."
    )


def chars_metric(result: dict[str, Any]) -> str:
    """The measure of tool results a table shows: what reached the agent, where the result file
    has it per setup, else what the tools returned in full (older files)."""
    summaries = [(data or {}).get("all") or {} for data in (result.get("arms") or {}).values()]
    return "delivered_chars" if any("delivered_chars" in summary for summary in summaries) else "result_chars"


CHARS_COLUMNS = {"delivered_chars": "Characters of tool results received", "result_chars": "Characters of tool results"}


def arms_table(result: dict[str, Any]) -> list[str]:
    """Per setup: passed with its interval, then means per trial."""
    metric = context_metric(result)
    chars = chars_metric(result)
    lines = [
        f"| Setup | {_unit(result)} passed (95% interval) | Tool calls | Model turns | {CONTEXT_COLUMNS[metric]} | {CHARS_COLUMNS[chars]} | Cost at list prices | Called `list_toolsets` |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in present_arms(result):
        data = result["arms"][arm]
        listed, total = called(result, arm, "list_toolsets")
        lines.append(
            f"| {shown(arm)} | {_passed_cell(data)} | {_one(mean(result, arm, 'calls'))} | {_one(mean(result, arm, 'turns'))} | "
            f"{_int(mean(result, arm, metric))} | {_int(mean(result, arm, chars))} | {_usd(mean(result, arm, 'cost_usd'))} | {listed} of {total} |"
        )
    return lines


def _paired_measures(result: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """(metric, column, what lower is called, what higher is called) for the paired table."""
    metric = context_metric(result)
    return [
        ("calls", "Tool calls", "fewer tool calls", "more tool calls"),
        ("turns", "Model turns", "fewer model turns", "more model turns"),
        (metric, CONTEXT_COLUMNS[metric], "fewer tokens added" if metric == "task_context_tokens" else "less context", "more tokens added" if metric == "task_context_tokens" else "more context"),
        ("cost_usd", "Cost", "lower cost", "higher cost"),
    ]


def relative_cell(entry: dict[str, Any], interval: bool = True) -> str:
    """A paired difference as a change relative to the baseline's mean, with its interval."""
    base = float(entry.get("baseline_mean") or 0.0)
    difference = float(entry.get("mean_difference") or 0.0)
    low, high = (entry.get("interval") or [difference, difference])[:2]
    if not base:
        point = _signed(difference, 1)
        return f"{point} ({_signed(low, 1)} to {_signed(high, 1)})" if interval else point
    point = _signed(100 * difference / base, 0, "%")
    return f"{point} ({_signed(100 * low / base, 0, '%')} to {_signed(100 * high / base, 0, '%')})" if interval else point


def pass_cell(entry: dict[str, Any]) -> str:
    """A paired difference in pass rate, in percentage points, with its interval."""
    difference = float(entry.get("mean_difference") or 0.0)
    low, high = (entry.get("interval") or [difference, difference])[:2]
    return f"{_signed(100 * difference, 0, ' points')} ({_signed(100 * low)} to {_signed(100 * high)})"


def paired_arms(result: dict[str, Any]) -> list[str]:
    paired = result.get("paired_vs_baseline") or {}
    return [arm for arm in present_arms(result) if (paired.get(arm) or {}).get("tasks")]


def paired_table(result: dict[str, Any]) -> list[str]:
    """Each setup against the baseline, paired by task."""
    arms = paired_arms(result)
    if not arms:
        return []
    measures = _paired_measures(result)
    lines = [
        f"| Against {label(str(result.get('baseline')))} | Tasks | Passed | " + " | ".join(column for _metric, column, _less, _more in measures) + " |",
        "|---|---:|---:|" + "---:|" * len(measures),
    ]
    for arm in arms:
        entry = result["paired_vs_baseline"][arm]
        cells = [relative_cell((entry.get("metrics") or {}).get(metric) or {}) for metric, _column, _less, _more in measures]
        lines.append(f"| {shown(arm)} | {entry['tasks']} | {pass_cell(entry.get('pass_rate') or {})} | " + " | ".join(cells) + " |")
    return lines


def _direction(entry: dict[str, Any], metric: str) -> int:
    """-1 or +1 when the 95% interval of a paired difference lies below or above zero, else 0."""
    value = entry.get("pass_rate") if metric == "pass_rate" else (entry.get("metrics") or {}).get(metric)
    low, high = ((value or {}).get("interval") or [0.0, 0.0])[:2]
    return -1 if high < 0 else 1 if low > 0 else 0


def _all_measures(result: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [("pass_rate", "", "a lower pass rate", "a higher pass rate")] + _paired_measures(result)


def clear_differences(result: dict[str, Any]) -> list[str]:
    """The paired differences whose 95% interval excludes zero, as phrases: "fewer tool calls with every setup"."""
    arms = paired_arms(result)
    paired = result.get("paired_vs_baseline") or {}
    parts = []
    for metric, _column, less, more in _all_measures(result):
        directions = {arm: _direction(paired[arm], metric) for arm in arms}
        lower = [label(arm) for arm in arms if directions[arm] < 0]
        higher = [label(arm) for arm in arms if directions[arm] > 0]
        for names, phrase in ((lower, less), (higher, more)):
            if names:
                parts.append(f"{phrase} with {'every setup' if len(names) == len(arms) > 1 else join_names(names)}")
    return parts


def entry_differences(entry: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """For one paired comparison, the differences whose 95% interval excludes zero: "fewer tool calls"."""
    parts = []
    for metric, _column, less, more in _all_measures(result):
        direction = _direction(entry, metric)
        if direction:
            parts.append(less if direction < 0 else more)
    return parts


# -- one setup before and after a change, on the same tasks -------------------------------------


def bootstrap_settings(result: dict[str, Any]) -> tuple[int, int]:
    """The bootstrap draws and seed the run was scored with (its ``settings``), else ``score_run``'s own defaults."""
    settings = result.get("settings") or {}
    defaults = inspect.signature(score_run).parameters
    draws = settings.get("bootstrap_draws")
    seed = settings.get("bootstrap_seed")
    return int(defaults["draws"].default if draws is None else draws), int(defaults["seed"].default if seed is None else seed)


def paired_between(result: dict[str, Any], base_arm: str, arm: str, draws: int | None = None, seed: int | None = None) -> dict[str, Any] | None:
    """``arm`` against ``base_arm``, paired by task, the way ``score_run`` pairs every arm with the
    baseline: a task's value is the mean of its repeats; the intervals come from the same
    bootstrap (``pilot_score._bootstrap``), drawn in the same order (each metric, then the pass
    rate) from a generator seeded as the run was scored. None when no task ran under both."""
    default_draws, default_seed = bootstrap_settings(result)
    draws = default_draws if draws is None else draws
    seed = default_seed if seed is None else seed
    cell: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in scored_trials(result):
        cell.setdefault((str(row.get("task")), str(row.get("arm"))), []).append(row)
    tasks = sorted(task for (task, name) in cell if name == arm and (task, base_arm) in cell)
    if not tasks:
        return None
    rng = random.Random(seed)
    entry: dict[str, Any] = {"tasks": len(tasks), "metrics": {}}

    def means(name: str, key: str) -> list[float]:
        return [statistics.fmean(float(row.get(key) or 0) for row in cell[(task, name)]) for task in tasks]

    for metric in METRICS:
        base, other = means(base_arm, metric), means(arm, metric)
        differences = [b - a for a, b in zip(base, other)]
        low, high = _bootstrap(differences, draws, rng)
        base_mean = statistics.fmean(base)
        entry["metrics"][metric] = {
            "baseline_mean": round(base_mean, 4),
            "arm_mean": round(statistics.fmean(other), 4),
            "mean_difference": round(statistics.fmean(differences), 4),
            "interval": [round(low, 4), round(high, 4)],
            "relative": round(statistics.fmean(differences) / base_mean, 4) if base_mean else 0.0,
            "tasks_lower": sum(1 for d in differences if d < 0),
            "tasks_higher": sum(1 for d in differences if d > 0),
        }
    pass_base, pass_arm = means(base_arm, "passed"), means(arm, "passed")
    differences = [b - a for a, b in zip(pass_base, pass_arm)]
    low, high = _bootstrap(differences, draws, rng)
    entry["pass_rate"] = {
        "baseline_mean": round(statistics.fmean(pass_base), 4),
        "arm_mean": round(statistics.fmean(pass_arm), 4),
        "mean_difference": round(statistics.fmean(differences), 4),
        "interval": [round(low, 4), round(high, 4)],
    }
    later = random.Random(seed + 1)  # the measures added later have a generator of their own, as in score_run
    for metric in LATER_METRICS:
        if not all(metric in row for task in tasks for name in (base_arm, arm) for row in cell[(task, name)]):
            continue
        base, other = means(base_arm, metric), means(arm, metric)
        differences = [b - a for a, b in zip(base, other)]
        low, high = _bootstrap(differences, draws, later)
        base_mean = statistics.fmean(base)
        entry["metrics"][metric] = {
            "baseline_mean": round(base_mean, 4),
            "arm_mean": round(statistics.fmean(other), 4),
            "mean_difference": round(statistics.fmean(differences), 4),
            "interval": [round(low, 4), round(high, 4)],
            "relative": round(statistics.fmean(differences) / base_mean, 4) if base_mean else 0.0,
            "tasks_lower": sum(1 for d in differences if d < 0),
            "tasks_higher": sum(1 for d in differences if d > 0),
        }
    return entry


def before_and_after(result: dict[str, Any]) -> list[str]:
    """The same setup on the old code and on the current code, on the same tasks: one row of the
    old code's means per trial, one row of the current code's change against it, paired by task
    with the same measures and intervals as the comparison with the baseline."""
    arms = present_arms(result)
    measures = _paired_measures(result)
    lines: list[str] = []
    for old, new in BEFORE_AND_AFTER:
        if old not in arms or new not in arms:
            continue
        entry = paired_between(result, old, new)
        if not entry:
            continue
        tasks = set(task_ids({"trials": [row for row in scored_trials(result) if row.get("arm") == new]}))
        before = [row for row in scored_trials(result) if row.get("arm") == old and str(row.get("task")) in tasks]
        means = {metric: float((entry["metrics"].get(metric) or {}).get("baseline_mean") or 0.0) for metric, _column, _less, _more in measures}
        formats = {"calls": _one, "turns": _one, "cost_usd": _usd}
        lines += [
            f"| Same {task_noun(result)}, before and after the fixes | Tasks | Passed | " + " | ".join(column for _metric, column, _less, _more in measures) + " |",
            "|---|---:|---:|" + "---:|" * len(measures),
            f"| Before: {shown(old)}, mean per trial | {entry['tasks']} | {sum(1 for row in before if row.get('passed'))} of {len(before)} | "
            + " | ".join(formats.get(metric, _int)(means[metric]) for metric, _column, _less, _more in measures) + " |",
            f"| After: {shown(new)}, change against before | {entry['tasks']} | {pass_cell(entry['pass_rate'])} | "
            + " | ".join(relative_cell(entry["metrics"][metric]) for metric, _column, _less, _more in measures) + " |",
            "",
        ]
        parts = entry_differences(entry, result)
        lines.append(
            f"After the fixes, on the same {entry['tasks']} tasks: {join_names(parts)} (the 95% bootstrap interval excludes zero); the other differences could be noise."
            if parts else f"On the same {entry['tasks']} tasks, no difference between the two has a 95% bootstrap interval that excludes zero."
        )
        lines.append("")
    return lines


def paired_reading(result: dict[str, Any]) -> str:
    """Which differences in the paired table the run can tell from noise."""
    if not paired_arms(result):
        return ""
    parts = clear_differences(result)
    if not parts:
        return f"Every interval in this table includes zero: on these tasks no setup differs from {label(str(result.get('baseline')))} by more than noise."
    return "Differences whose 95% interval excludes zero: " + "; ".join(parts) + ". The other differences in the table could be noise."


def discovery_table(result: dict[str, Any]) -> list[str]:
    """Mean calls per trial by kind, as the lane server logged them."""
    arms = present_arms(result)
    means = {arm: (result["arms"][arm].get("calls_by_tool_mean") or {}) for arm in arms}
    seen = {kind for values in means.values() for kind in values}
    known = [kind for kind, _name in KINDS]
    kinds = [kind for kind in known if kind in seen] + sorted(seen - set(known))
    if not kinds:
        return []
    names = dict(KINDS)
    lines = ["| Setup | " + " | ".join(names.get(kind, f"`{kind}`") for kind in kinds) + " |", "|---|" + "---:|" * len(kinds)]
    for arm in arms:
        cells = []
        for kind in kinds:
            value = float(means[arm].get(kind) or 0.0)
            cells.append("0" if value == 0 else "<0.1" if value < 0.05 else _one(value))
        lines.append(f"| {shown(arm)} | " + " | ".join(cells) + " |")
    return lines


DISCOVERY_TOOLS = ("list_toolsets", "describe_toolsets", "describe_tools")  # the engine's own tool search
OWN_TOOLS = ("route", "find_tools", "where_used", "depends_on", "refresh")  # UnrealCLI's, by any way in


def reading_means(result: dict[str, Any]) -> dict[str, tuple[float, float, float, float]]:
    """Per setup, the mean characters of tool results per trial that reached the agent, by what
    replied (the engine's discovery tools, UnrealCLI's own tools, every other tool), and the
    mean the tools returned in full. A call log entry holds both sizes; an older one holds the
    full size only, which then stands for both. Empty when the result file has no call logs."""
    out: dict[str, tuple[float, float, float, float]] = {}
    for arm in present_arms(result):
        rows = [row for row in scored_trials(result) if row.get("arm") == arm]
        if not rows or not all(isinstance(row.get("call_log"), list) for row in rows):
            continue
        discovery = own = other = full = 0.0
        for row in rows:
            for entry in row["call_log"]:
                name, returned = str(entry[0]), float(entry[1])
                received = float(entry[4]) if len(entry) > 4 else returned
                full += returned
                if name in DISCOVERY_TOOLS:
                    discovery += received
                elif name in OWN_TOOLS or name.startswith("unrealcli."):
                    own += received
                else:
                    other += received
        out[arm] = (discovery / len(rows), own / len(rows), other / len(rows), full / len(rows))
    return out


def reading_table(result: dict[str, Any]) -> list[str]:
    """What reached the agents: characters of tool results per trial, split by what replied."""
    means = reading_means(result)
    if not means:
        return []
    lines = [
        "| Setup | From the engine's discovery tools | From UnrealCLI's tools | From every other tool | Discovery, share of what was received | Returned in full, all tools |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm in present_arms(result):
        if arm not in means:
            continue
        discovery, own, other, full = means[arm]
        total = discovery + own + other
        lines.append(f"| {shown(arm)} | {_int(discovery)} | {_int(own)} | {_int(other)} | {_pct(discovery / total) if total else '-'} | {_int(full)} |")
    return lines


def reading_sentence(result: dict[str, Any]) -> str:
    """The share of what reached the baseline's agents that was discovery, in one sentence."""
    means = reading_means(result)
    baseline = str(result.get("baseline"))
    if baseline not in means or not sum(means[baseline][:3]):
        return ""
    discovery, own, other, _full = means[baseline]
    return (
        f"Under {label(baseline)}, {_pct(discovery / (discovery + own + other))} of the characters an agent received from tools came from the engine's three discovery tools "
        f"({_int(discovery)} of {_int(discovery + own + other)} per trial): the catalog, not the project."
    )


def budget_sentence(result: dict[str, Any]) -> str:
    """What the gateway's result budget did in this run. The budget is part of that setup, and
    a reader should be able to tell its share of the saving from routing's."""
    rows = [row for row in scored_trials(result) if row.get("arm") == "gateway" and "budget_cuts" in row]
    if not rows:
        return ""
    limit = f"{gateway_budget([result]):,}"
    cut = [row for row in rows if row.get("budget_cuts")]
    if not cut:
        return f"The gateway cuts a result longer than {limit} characters: in this run no result under {label('gateway')} was that long."
    replies = sum(int(row["budget_cuts"]) for row in cut)
    left_out = sum(int(row.get("budget_cut_chars") or 0) for row in cut)
    asked = sum(int((row.get("calls_by_tool") or {}).get("more:cursor") or 0) for row in cut)
    return (
        f"The gateway cuts a result longer than {limit} characters: under {label('gateway')} that happened to {replies:,} result{'' if replies == 1 else 's'} "
        f"in {len(cut):,} of {len(rows):,} trials and left out {_int(left_out / len(rows))} characters per trial on average"
        + (", and no agent asked for the rest." if not asked else f"; agents asked for more of a cut result {asked:,} time{'' if asked == 1 else 's'}.")
        + " The table counts what the agents received; the last column counts those results in full."
    )


def first_call_sentence(result: dict[str, Any]) -> str:
    """How often the agents of the setups that are told to call ``route`` first did so."""
    parts = []
    for arm in present_arms(result):
        rows = [row for row in scored_trials(result) if row.get("arm") == arm and isinstance(row.get("call_log"), list)]
        if not rows or not any(str(entry[0]).split(".")[-1] == "route" for row in rows for entry in row["call_log"]):
            continue
        first = sum(1 for row in rows if row["call_log"] and str(row["call_log"][0][0]).split(".")[-1] == "route")
        parts.append(f"{first} of {len(rows)} trials under {label(arm)}")
    return f"`route` was the first call in {join_names(parts)}." if parts else ""


def tokens_table(result: dict[str, Any], name_tasks: bool = True) -> list[str]:
    """One row per task: the tokens the task added under each setup (the mean of its runs)."""
    arms = present_arms(result)
    metric = context_metric(result)
    if not arms:
        return []
    cells: dict[tuple[str, str], list[float]] = {}
    for row in scored_trials(result):
        cells.setdefault((str(row.get("task")), str(row.get("arm"))), []).append(float(row.get(metric) or 0))
    lines = ["| Task | " + " | ".join(label(arm) for arm in arms) + " |", "|---|" + "---:|" * len(arms)]
    for number, task in enumerate(task_ids(result), 1):
        values = [_int(statistics.fmean(cells[(task, arm)])) if cells.get((task, arm)) else "-" for arm in arms]
        lines.append(f"| {f'`{task}`' if name_tasks else f'Task {number}'} | " + " | ".join(values) + " |")
    return lines


def tasks_table(result: dict[str, Any], name_tasks: bool = True) -> list[str]:
    """One row per task: pass or FAIL under each setup, with the trial's tool calls. With
    ``name_tasks`` False the rows are numbered in the order of the task ids."""
    arms = present_arms(result)
    if not arms:
        return []
    cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in result.get("trials") or []:
        cells.setdefault((str(row.get("task")), str(row.get("arm"))), []).append(row)
    lines = ["| Task | " + " | ".join(label(arm) for arm in arms) + " |", "|---|" + "---:|" * len(arms)]
    for number, task in enumerate(task_ids(result), 1):
        parts = []
        for arm in arms:
            shown_rows = []
            for row in sorted(cells.get((task, arm), []), key=lambda row: int(row.get("rep") or 0)):
                if not row.get("ran"):
                    shown_rows.append("not run")
                elif row.get("check_error"):
                    shown_rows.append("check failed")
                else:
                    shown_rows.append(f"{'pass' if row.get('passed') else 'FAIL'} ({row.get('calls', 0)})")
            parts.append("; ".join(shown_rows) or "-")
        name = f"`{task}`" if name_tasks else f"Task {number}"
        lines.append(f"| {name} | " + " | ".join(parts) + " |")
    return lines


def failure_notes(result: dict[str, Any], name_tasks: bool = True) -> list[str]:
    """One line per trial whose check did not pass: what the check said and how much of an
    answer reached it. An answer of zero characters means the check saw no answer at all, and
    the page should let a reader tell such a trial from one that answered wrongly. Each line says
    only what the result file records."""
    numbers = {task: number for number, task in enumerate(task_ids(result), 1)}
    lines = []
    for row in scored_trials(result):
        if row.get("passed"):
            continue
        task = str(row.get("task"))
        name = f"`{task}`" if name_tasks else f"Task {numbers.get(task, '?')}"
        said = str(row.get("check_detail") or "").strip().replace("|", "/").replace("\n", " ")
        line = f"- {name} under {label(str(row.get('arm')))}:"
        line += f" the check said \"{said}\"." if said else " the check did not pass."
        if "answer_chars" in row:
            size = int(row.get("answer_chars") or 0)
            if not row.get("done_called"):
                line += " The agent never reported that it was done."
            elif size == 0 and row.get("answer_piped"):
                line += (
                    " The agent piped its answer into `done`, and this run's client read an answer from its arguments only, "
                    "so the check received an empty one."
                )
            elif size == 0:
                line += " The answer that reached the check was empty: the agent's answer was lost on the way, or it gave none."
            else:
                line += f" The answer that reached the check was {size:,} characters long."
        lines.append(line)
    return lines


def _cell(result: dict[str, Any], arm: str, what: str) -> str:
    """One run's value for one setup in the before-and-after table, or "-" when the setup did not run."""
    data = (result.get("arms") or {}).get(arm) or {}
    if not data.get("trials"):
        return "-"
    metric = context_metric(result)
    if what == "passed":
        return f"{data.get('passed', 0)} of {data.get('trials', 0)}"
    if what == "calls":
        return _one(mean(result, arm, "calls"))
    if what == "context":
        return _int(mean(result, arm, metric))
    if what == "cost":
        return _usd(mean(result, arm, "cost_usd"))
    if arm == result.get("baseline"):
        return "baseline"
    entry = (((result.get("paired_vs_baseline") or {}).get(arm) or {}).get("metrics") or {}).get(metric)
    return relative_cell(entry, interval=False) if entry else "-"


STRIP_MAX_TASKS = 30  # beyond this many tasks a strip is too wide to read; tasks_table is used instead


def _verdicts(result: dict[str, Any], task: str, arm: str) -> str:
    """One cell of the strip: ✓ or ✗ for a single trial, "passed/runs" for repeats."""
    rows = [row for row in result.get("trials") or [] if str(row.get("task")) == task and str(row.get("arm")) == arm]
    if not rows:
        return ""
    scored = [row for row in rows if row.get("ran") and not row.get("check_error")]
    if not scored:
        return "-" if not any(row.get("ran") for row in rows) else "?"
    passed = sum(1 for row in scored if row.get("passed"))
    if len(rows) == 1:
        return "✓" if passed else "✗"
    return f"{passed}/{len(rows)}"


def tasks_strip(result: dict[str, Any]) -> list[str]:
    """Pass or fail per task, one row per setup and one numbered column per task (the numbers
    follow the sorted task ids, as ``tasks_table`` numbers them), so a task every setup fails
    shows as a column of ✗."""
    arms, tasks = present_arms(result), task_ids(result)
    if not arms or not tasks:
        return []
    lines = ["| Setup | " + " | ".join(str(number) for number in range(1, len(tasks) + 1)) + " |", "|---|" + ":-:|" * len(tasks)]
    for arm in arms:
        lines.append(f"| {shown(arm)} | " + " | ".join(_verdicts(result, task, arm) for task in tasks) + " |")
    return lines


def strip_legend(result: dict[str, Any]) -> str:
    """What the marks in ``tasks_strip`` mean, naming only marks the strip can hold."""
    marks = "✓ passed, ✗ failed" if repeats(result) == 1 else "passed trials out of the task's runs"
    extra = []
    if any(not row.get("ran") for row in result.get("trials") or []):
        extra.append("- a trial that did not run")
    if any(row.get("ran") and row.get("check_error") for row in result.get("trials") or []):
        extra.append("? a trial set aside because the editor or the check failed")
    return f"Per task ({marks}{''.join('; ' + item for item in extra)}). The tasks are numbered in the order of their ids."


def before_after_table(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """The same tasks run twice, before and after a change: one row per setup, each cell "before → after".
    The paired change is shown without its interval; each run's own paired table has those."""
    order = present_arms(after) + [arm for arm in present_arms(before) if arm not in present_arms(after)]
    context = CONTEXT_COLUMNS[context_metric(after)]
    columns = (("passed", "Passed"), ("calls", "Tool calls"), ("context", context), ("paired", f"Change in {context[0].lower() + context[1:]} against {label(str(after.get('baseline')))}"), ("cost", "Cost"))
    lines = ["| Setup | " + " | ".join(name for _key, name in columns) + " |", "|---|" + "---:|" * len(columns)]
    for arm in order:
        lines.append(f"| {shown(arm)} | " + " | ".join(f"{_cell(before, arm, key)} → {_cell(after, arm, key)}" for key, _name in columns) + " |")
    return lines


# -- the method ----------------------------------------------------------------------------------

CONTROL_TEXT = {
    "noop": "doing nothing must fail the check",
    "reference": "the reference solution must pass",
    "wrong": "a plausible wrong solution must fail",
    "replay": "the reference, replayed on another fresh editor, must pass again",
}
WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def _count(number: int) -> str:
    return WORDS[number] if 0 <= number < len(WORDS) else f"{number:,}"


def method_lines(
    runs: list[tuple[str, dict[str, Any]]],
    *,
    controls: tuple[str, ...] = (),
    page_chars: int = 0,
    project_assets: int = 0,
    tuned_on_dev: bool = False,
    long_sessions: str = "",
) -> list[str]:
    """The method, written once for every run on the page. ``runs`` pairs a short name with a
    scored run. The paging limit, the budgets, the validation controls and the bootstrap come
    from each run's ``settings``; ``controls`` and ``page_chars`` (read from the pilot harness's
    code) stand in for a run scored before results carried them. ``project_assets`` comes from
    the catalog result. ``long_sessions`` is what to say once sessions of several tasks have
    been measured (``pilot_long_report.method_note``); without it the limit says they were not."""
    results = [result for _name, result in runs]
    if not results:
        return []
    sizes = "; ".join(
        f"{name}: {len(task_ids(result))} tasks × {len(present_arms(result))} setups × {repeats(result)} run{'' if repeats(result) == 1 else 's'} = "
        f"{result.get('planned', 0)} trials, {result.get('scored', 0)} scored"
        for name, result in runs
    )
    prices = sorted({str(result.get("price_source")) for result in results if result.get("price_source")})
    recorded_controls = _settings(runs, "controls")
    controls = tuple(recorded_controls[0][1]) if recorded_controls else tuple(controls)
    calls, seconds = _one_setting(runs, "max_calls"), _one_setting(runs, "max_trial_seconds")
    budget = ""
    if calls is not None and seconds is not None:
        span = f"{int(seconds) // 60} minutes" if int(seconds) % 60 == 0 else f"{int(seconds):,} seconds"
        budget = f" A trial is cut off after {int(calls)} tool calls or {span}."
    draws, seed = _one_setting(runs, "bootstrap_draws"), _one_setting(runs, "bootstrap_seed")
    bootstrap = f" ({int(draws):,} draws, seed {seed})" if draws is not None and seed is not None else ""
    lines = [
        "### Method",
        "",
        f"- **A trial** is one agent doing one task under one setup, alone in a fresh editor ({sizes}). "
        "Trials ran in random order, and a trial's id does not say which setup it belongs to.",
        "- **A lane** is one headless editor (no window, no rendering) on its own port, with its own copy of a template project, so every trial "
        "starts from an identical copy. A local lane server gives each trial its editor, forwards and logs every tool call, and runs the task's "
        f"check when the agent says it is done. The agent is not told the verdict.{budget}",
    ]
    if controls:
        listed = "; ".join(CONTROL_TEXT.get(control, f"the `{control}` control") for control in controls)
        lines.append(
            f"- **Each task is validated** before any agent sees it, with {_count(len(controls))} controls, each on a fresh headless editor made from the "
            f"template project without the plugin: {listed}. A task that fails a control is fixed or dropped. The templates the route call setups use have "
            "the same content and differ only in the enabled plugin and its instruction."
        )
    lines += [
        "- **Exact:** tool calls, characters of tool results (what each tool returned and what reached the agent), token counts as the API "
        "reported them, and the checks' verdicts. A model turn is one request to the model.",
        "- **Derived:** dollars are those token counts times list prices"
        + (f" ({'; '.join(prices)})" if prices else "")
        + ", with every cache write priced as a five-minute write. \"Tokens the task added\" is the prompt size of the agent's last request "
        "minus the smallest first request any setup sent for the same task, so what a setup puts in up front (a pack, a map) counts against it "
        "and the harness's fixed prefix does not. Pass rates have 95% Wilson intervals. Differences against the baseline are paired by task "
        f"(a task's value under a setup is the mean of its runs), with 95% bootstrap intervals over tasks{bootstrap}.",
        "",
        "**Known limits**",
        "",
        "- **One task per session.** Every trial is a fresh session with a single task, so each agent that uses the engine's tool search pays "
        "for its listing again. In a longer session the listing is read once, and what a setup saves per task after the first is smaller. "
        + (long_sessions or "Sessions of several requests were modeled (see the modeled discovery cost) and not measured."),
        "- Agents reached the editor through a command-line client that forwards each call to the lane server, not through a native MCP connection.",
        f"- {_paging(runs, page_chars)}. Asking for the next page (`more`) is not counted as a tool call, but it is a model turn."
        + _paging_effect(results),
    ]
    lines += _gateway_limits(results)
    lines.append("- " + _instruction_limit(results))
    prefix = smallest_first_request(results)
    if prefix:
        lines.append(
            f"- Every agent carries a large fixed prefix: the smallest first request in these runs was {prefix:,} tokens. It holds the harness's own "
            "instructions and tools, the bare request, and the standing instructions of the session the agents ran in (this repository's and the "
            "developer's own instruction files and a memory index), which an outside rerun will not have. It is left out of \"tokens the task added\" "
            "but is part of every request, and so of every cost." + _prefix_versions(runs)
        )
    lines += _client_limits(runs)
    models = sorted({model_name(result) for result in results})
    lines.append(
        f"- One model ({'; '.join(models)}), one small project"
        + (f" ({project_assets:,} assets)" if project_assets else "")
        + ", and tasks written by language-model agents."
    )
    off = sum(int((data or {}).get("off_script_trials") or 0) for result in results for data in (result.get("arms") or {}).values())
    if off:
        lines.append(f"- In {off} trial{'' if off == 1 else 's'} the agent also used a tool other than the editor client; those trials are scored like the others.")
    if tuned_on_dev:
        lines.append("- The fixes were developed on the dev tasks, so a dev run after the fixes is optimistic.")
    lines += ["", "**Provenance** (digests of the code each run used, taken when it was first scored)", ""]
    lines += [f"- {name}: {provenance_line(result)}" for name, result in runs]
    lines.append("")
    return lines


def _paging_effect(results: list[dict[str, Any]]) -> str:
    """What paging did to the baseline in the first run that recorded both sizes: it lowers
    what its agents received and adds a turn for each page asked for."""
    for result in results:
        baseline = str(result.get("baseline") or "")
        rows = [row for row in scored_trials(result) if row.get("arm") == baseline and row.get("delivered_chars")]
        if not rows:
            continue
        returned = statistics.fmean(float(row.get("result_chars") or 0) for row in rows)
        received = statistics.fmean(float(row.get("delivered_chars") or 0) for row in rows)
        pages = statistics.fmean(float((row.get("calls_by_tool") or {}).get("more") or 0) for row in rows)
        if returned <= received:
            return ""
        return (
            f" Under {label(baseline)} agents received {_int(received)} of the {_int(returned)} characters their calls returned per trial "
            f"and asked for a further page {_one(pages)} times per trial: paging makes the token savings on this page smaller than a client "
            "that delivers results whole would show, and adds turns and a little cost to the setups that page."
        )
    return ""


def _instruction_limit(results: list[dict[str, Any]]) -> str:
    """The instruction that comes with the route call and the gateway, which no setup isolates,
    and what was never run as one setup. The baseline is said to have had no instruction only
    when a run's provenance records that its editor sent none."""
    told = [name for arm, name in (("route", "route call"), ("gateway", "gateway")) if any(arm in present_arms(result) for result in results)]
    text = ""
    if told:
        bare = ""
        for result in results:
            baseline = str(result.get("baseline") or "")
            entry = (((result.get("provenance") or {}).get("setups") or {}).get(baseline)) or {}
            if baseline and entry.get("instructions_chars") == 0:
                bare = label(baseline)
                break
        many = len(told) > 1
        text = (
            f"The {join_names(told)} setup{'s were' if many else ' was'} also told to try `find_tools` before `list_toolsets`, which steers "
            f"{'their' if many else 'its'} agents away from the listing" + (f", and {bare} got no instruction" if bare else "") + ". "
            "No setup isolates that instruction, so the runs cannot say how much of a saving it accounts for. "
        )
    return text + (
        "What `ucli setup` installs by default (the gateway, the prompt hook and the route instruction together) was not run as one setup, "
        "and neither was a client's own tool search."
    )


def _gateway_limits(results: list[dict[str, Any]]) -> list[str]:
    """The gateway's result budget next to the harness's pages, when a run has that setup."""
    if not any("gateway" in present_arms(result) for result in results):
        return []
    pages = sorted({int((result.get("settings") or {}).get("page_chars") or 0) for result in results} - {0})
    other = f"; the other setups get the harness's {pages[0]:,}-character pages" if len(pages) == 1 else ""
    return [
        f"- The gateway cuts a result longer than {gateway_budget(results):,} characters to its first part and a cursor (asking for the rest with "
        f"its `more` is a tool call){other}. The gateway ran inside the lane server; its stdio server was not run inside a client."
    ]


def _prefix_versions(runs: list[tuple[str, dict[str, Any]]]) -> str:
    """A sentence for each run in which the session's standing instructions changed part way."""
    parts = []
    for name, result in runs:
        versions = (result.get("settings") or {}).get("prefix_versions") or {}
        if len(versions) > 1:
            counts = sorted((int(count) for count in versions.values()), reverse=True)
            parts.append(f"{sum(counts[1:])} of {sum(counts)} trials of the run on the {name} started under a later version")
    return f" Those standing instructions were edited while agents ran: {join_names(parts)}." if parts else ""


def _client_limits(runs: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """What the session and the client did to single trials: skill loads and piped answers."""
    lines = []
    for name, result in runs:
        rows = scored_trials(result)
        loads: dict[str, int] = {}
        for row in rows:
            if row.get("skill_loads"):
                loads[str(row.get("arm"))] = loads.get(str(row.get("arm")), 0) + 1
        if loads:
            listed = join_names([f"{count} under {label(arm)}" for arm, count in sorted(loads.items(), key=lambda item: -item[1])])
            lines.append(
                f"- In the run on the {name}, {sum(loads.values())} of {len(rows)} agents also loaded a skill that the session's standing instructions "
                f"point to ({listed}); its text counts in those trials' tokens."
            )
        piped = [row for row in rows if row.get("answer_piped")]
        if piped:
            # Only what the file records: how many piped answers reached the check empty, and how
            # many of those trials failed. Whether a check needed the answer is not recorded.
            empty = sum(1 for row in piped if not row.get("answer_chars"))
            failed = sum(1 for row in piped if not row.get("passed"))
            one = len(piped) == 1
            if empty == len(piped):
                received = "so its check received an empty answer" if one else "so their checks received an empty answer"
            elif empty:
                received = f"and the checks of {_count(empty)} of them received an empty answer"
            else:
                received = "and its answer still reached the check" if one else "and their answers still reached the checks"
            if one:
                outcome = "that trial failed" if failed else "that trial passed"
            else:
                outcome = f"{_count(failed)} of those trials failed" if failed else "none of those trials failed"
            lines.append(
                f"- In the run on the {name}, the client read the answer given to `done` from its arguments only. {len(piped)} of {len(rows)} "
                f"agent{'' if one else 's'} piped the answer in instead, {received}; {outcome}. The client has read an answer from standard input "
                "as well since then."
            )
    return lines


def _settings(runs: list[tuple[str, dict[str, Any]]], key: str) -> list[tuple[str, Any]]:
    """Each run's recorded value of one setting, for the runs that recorded it."""
    return [(name, (result.get("settings") or {})[key]) for name, result in runs if (result.get("settings") or {}).get(key) is not None]


def _one_setting(runs: list[tuple[str, dict[str, Any]]], key: str) -> Any:
    """A setting every run that recorded it agrees on, else None."""
    values = {repr(value) for _name, value in _settings(runs, key)}
    return _settings(runs, key)[0][1] if len(values) == 1 else None


def _paging(runs: list[tuple[str, dict[str, Any]]], fallback: int) -> str:
    """The sentence's subject on paging: the recorded limit, each run's own when they differ."""
    recorded = _settings(runs, "page_chars")
    if len({int(value) for _name, value in recorded}) == 1:
        return f"A tool result longer than {int(recorded[0][1]):,} characters arrives in pages"
    if recorded:
        return "A tool result longer than " + "; ".join(f"{int(value):,} characters ({name})" for name, value in recorded) + " arrives in pages"
    return f"A tool result longer than {fallback:,} characters arrives in pages" if fallback else "A long tool result arrives in pages"


def provenance_line(result: dict[str, Any]) -> str:
    """What a run ran on: the ucli version and the vocabulary digest, as the routing results say
    it; then any setup whose editor ran another copy of the plugin; then the files of the
    harness and the gateway that have changed since the run was first scored."""
    made = result.get("provenance") or {}
    setups = made.get("setups") or {}
    if not made.get("ucli_version"):
        text = "not recorded in the file"
    else:
        text = f"ucli {made['ucli_version']}"
        if made.get("lexicon_version") is not None:
            text += f", vocabulary version {made['lexicon_version']}"
        text += f" (sha256 `{made['lexicon_sha256_16']}`)" if made.get("lexicon_sha256_16") else ""
    others = []
    for arm in result.get("arms_order") or []:
        plugin = ((setups.get(arm) or {}).get("plugin_sha256_16") or {}).get("ucli/data/lexicon.json")
        if plugin and plugin != made.get("lexicon_sha256_16"):
            entry = setups[arm]
            instruction = ""
            if entry.get("instructions_chars"):
                names = "names" if entry.get("instructions_name_find_tools") else "does not name"
                instruction = f" and a project instruction of {int(entry['instructions_chars']):,} characters that {names} `find_tools`"
            others.append(f"`{arm}` ran a copy of the plugin with vocabulary sha256 `{plugin}`{instruction}")
    if others:
        text += ". " + "; ".join(others)
    changed = changed_since(result)
    if changed:
        text += f". Changed since the run: {join_names([f'`{name}`' for name in changed])}"
    return text


def changed_since(result: dict[str, Any]) -> list[str]:
    """The files a run exercised (as its provenance lists them) whose digest is no longer the
    recorded one: what a reader would have to check out an earlier commit to get back."""
    import os

    from .evalset import file_hash

    made = result.get("provenance") or {}
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    changed = []
    for group in ("rules_sha256_16", "measurement_sha256_16", "pilot_sha256_16"):
        for name, recorded in (made.get(group) or {}).items():
            path = os.path.join(package, *str(name).split("/"))
            if os.path.isfile(path) and file_hash(path) != recorded and name not in changed:
                changed.append(str(name))
    return sorted(changed)


# -- the summary and the README block --------------------------------------------------------


def _summary_arms(result: dict[str, Any]) -> list[str]:
    baseline = result.get("baseline")
    ours = [arm for arm in paired_arms(result) if arm in CURRENT]
    return ours or [arm for arm in paired_arms(result) if arm != baseline]


def summary_points(result: dict[str, Any], tasks_word: str | None = None) -> list[str]:
    """Up to three bullets for the page summary and the README headline: passed, context, cost."""
    arms = present_arms(result)
    baseline = str(result.get("baseline") or "")
    if not arms:
        return []
    tasks_word = tasks_word or task_noun(result)
    shown_arms = ([baseline] if baseline in arms else []) + [arm for arm in _summary_arms(result) if arm != baseline]
    tasks = len(task_ids(result))
    passed = "; ".join(f"{label(arm)} {_passed_cell(result['arms'][arm])}" for arm in shown_arms)
    points = [f"**{_unit(result)} passed** on {tasks} {tasks_word} (95% interval): {passed}."]
    paired = result.get("paired_vs_baseline") or {}
    compared = [arm for arm in _summary_arms(result) if arm in paired]
    if compared and baseline:
        metric = context_metric(result)
        what = f"Tokens the task added ({CONTEXT_GLOSS})" if metric == "task_context_tokens" else "Context at the last request"
        for key, heading in ((metric, what), ("cost_usd", "Cost per trial at list prices")):
            cells = "; ".join(f"{label(arm)} {relative_cell((paired[arm].get('metrics') or {}).get(key) or {})}" for arm in compared)
            point = f"**{heading}**, change against {label(baseline)} on the same {tasks} tasks (95% interval): {cells}."
            if key == "task_context_tokens":
                whole = last_request_sentence(result, compared)
                point += f" {whole}" if whole else ""
            points.append(point)
    return points


def last_request_means(result: dict[str, Any]) -> dict[str, float]:
    """Per setup, the mean prompt size of the agent's last request in tokens, as the API reported
    it, over the setup's scored trials: the fixed start every setup carries included. A setup
    with a scored trial that does not record it is left out."""
    values: dict[str, list[float]] = {}
    incomplete: set[str] = set()
    for row in scored_trials(result):
        arm, size = str(row.get("arm")), row.get("last_prompt_tokens")
        if isinstance(size, (int, float)) and not isinstance(size, bool) and size > 0:
            values.setdefault(arm, []).append(float(size))
        else:
            incomplete.add(arm)
    return {arm: statistics.fmean(sizes) for arm, sizes in values.items() if arm not in incomplete}


def last_request_sentence(result: dict[str, Any], arms: list[str]) -> str:
    """What a change in "tokens the task added" is not: the change in the whole last request,
    the fixed start included, for ``arms`` against the baseline. A change of the means per
    setup, with no interval; empty when the trials do not record the last request."""
    baseline = str(result.get("baseline") or "")
    means = last_request_means(result)
    base = means.get(baseline)
    changes = [(arm, (means[arm] - base) / base) for arm in arms if base and arm in means and arm != baseline]
    if not base or not changes:
        return ""
    lead = "With the fixed start that every setup carries counted in, the agent's last request"
    against = f"(change of the mean against {_int(base)} tokens under {label(baseline)})"
    if all(round(100 * change) < 0 for _arm, change in changes):
        parts = [f"{_pct(-change)}{' smaller on average' if index == 0 else ''} under {label(arm)}" for index, (arm, change) in enumerate(changes)]
        return f"{lead} was {join_names(parts)} {against}."
    parts = [f"{_signed(100 * change, 0, '%')} under {label(arm)}" for arm, change in changes]
    return f"{lead} changed by {join_names(parts)} {against}."


def readme_block(result: dict[str, Any] | None, page: str = "docs/benchmarks.md", dev_runs: int = 0) -> str:
    """The README's PILOT block: the per-setup table of the run on the test tasks and one sentence on how it was run."""
    if not result or not present_arms(result):
        line = "The end-to-end pilot on the test tasks has not been run yet."
        if dev_runs:
            runs = "The first run, on dev tasks, is" if dev_runs == 1 else "The first runs, on dev tasks, are"
            line += f" {runs} in [{page.rsplit('/', 1)[-1]}]({page}#end-to-end)."
        return line
    lines = arms_table(result)
    effort = f" at {result['effort']} effort" if result.get("effort") else ""
    which = "held-out editor tasks" if held_out(result) else "editor tasks"
    lines += [
        "",
        f"{model_name(result)} agents{effort} did {len(task_ids(result))} {which} in fresh headless editors under each setup; "
        "a check inside the editor graded every trial, and tokens are the API's own counts. "
        f"Setups, paired differences and the method are in [{page.rsplit('/', 1)[-1]}]({page}#end-to-end).",
    ]
    return "\n".join(lines)
