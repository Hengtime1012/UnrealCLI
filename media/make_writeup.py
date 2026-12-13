"""Build the website write-up from a template and the result files.

The article's numbers are not typed into its text. The templates in ``media/writeup/``
hold placeholders such as ``{{T.route.vs.tokens_cut}}``, and this script fills them from
the files in ``evals/results/``, so the prose cannot drift from the data and a rerun
updates the page. Figures are drawn by ``ucli.bench.charts`` in the site's dark theme
and placed with ``{{figure:<name>}}`` (image and the chart's own caption) or ``{{img:<name>}}``
(the image alone, for a caption written in the template). An unknown placeholder stops the build.

    python media/make_writeup.py --site <path to the site repository> --slug unrealcli
    python media/make_writeup.py --facts          # print every placeholder and its value

It also fills ``media/writeup/launch.template.md`` (the launch post and its replies) into
``media/out/launch-post.md`` and prints each part's length as X counts it.

Fact prefixes: ``C`` the catalog; ``R``, ``F`` and ``D`` retrieval on the test, fresh and dev
splits with the current rules, ``R1`` and ``F1`` the same as first scored; ``T`` the held-out
end-to-end run, ``L`` the long sessions on the same tasks, ``LL`` the live Claude Code
long-horizon case study, ``A`` and ``B`` the dev tasks after
and before the fixes; ``M`` and ``MW`` the cost model on the test split, with every session
writing the harness prefix to the cache and with that prefix already cached. This script is not
part of the ``ucli`` package.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import sys
import tempfile
from html import unescape

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "plugin", "UnrealCLI", "Content", "Python"))
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.:\-]+)\s*\}\}")
WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
DISCOVERY_TOOLS = ("list_toolsets", "describe_toolsets", "describe_tools")  # the engine's own tool search
OWN_TOOLS = ("route", "find_tools", "where_used", "depends_on", "refresh")  # UnrealCLI's, by any way in
MODEL_NAMES = {"claude-opus-5-5": "Claude Opus 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5"}


def load(name: str) -> dict | None:
    path = os.path.join(REPO, "evals", "results", *name.split("/"))
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def n0(value: float) -> str:
    return f"{value:,.0f}"


def n1(value: float) -> str:
    return f"{value:,.1f}"


def pct(value: float) -> str:
    return f"{abs(100 * value):.0f}%"


def signed_pct(value: float) -> str:
    return ("-" if value < 0 else "+") + pct(value)


def money(value: float) -> str:
    return f"${value:.2f}"


def word(value: int) -> str:
    return WORDS[value] if 0 <= value < len(WORDS) else str(value)


def pilot_facts(result: dict) -> dict[str, str]:
    """Facts of one scored pilot run, keyed ``<arm>.<fact>`` plus run-level keys."""
    facts: dict[str, str] = {}
    trials = [row for row in result["trials"] if row["ran"] and not row["check_error"]]
    tasks = sorted({row["task"] for row in result["trials"]})
    arms = [arm for arm in result["arms_order"] if result["arms"][arm]["trials"]]
    facts.update({
        "tasks": str(len(tasks)),
        "tasks_word": word(len(tasks)),
        "arms": str(len(arms)),
        "arms_word": word(len(arms)),
        "trials": n0(result["planned"]),
        "scored": n0(result["scored"]),
        "not_scored": n0(result["planned"] - result["scored"]),
        "model": ", ".join(MODEL_NAMES.get(name, name) for name in result.get("model") or []),
        "prefix_tokens": n0(min((row["first_prompt_tokens"] for row in trials if row["first_prompt_tokens"]), default=0)),
        "total_cost": f"${sum(row['cost_usd'] for row in trials):,.0f}",
        "reps": str(result.get("reps") or ""),
        "effort": str(result.get("effort") or ""),
        "page_chars": n0((result.get("settings") or {}).get("page_chars") or 0),
        "all_passed": "yes" if all(row["passed"] for row in trials) else "no",
        "passed": n0(sum(1 for row in trials if row["passed"])),
        "failed": n0(sum(1 for row in trials if not row["passed"])),
        # Failed trials whose answer was piped to the grading client and reached the check empty.
        "failed_piped_empty": n0(sum(1 for row in trials if not row["passed"] and row.get("answer_piped") and not row.get("answer_chars"))),
    })
    baseline = result["baseline"]
    last_prompt: dict[str, float] = {}
    for arm in arms:
        data = result["arms"][arm]
        rows = [row for row in trials if row["arm"] == arm]
        mean = {metric: values["mean"] for metric, values in data["all"].items()}
        listed = sum(1 for row in rows if row["calls_by_tool"].get("list_toolsets"))
        kinds: dict[str, float] = {}
        for row in rows:
            for kind, count in row["calls_by_tool"].items():
                kinds[kind] = kinds.get(kind, 0) + count
        discovery = sum(kinds.get(kind, 0) for kind in ("list_toolsets", "describe_toolsets", "describe_tools", "more")) / max(1, len(rows))
        facts.update({
            f"{arm}.passed": str(data["passed"]),
            f"{arm}.pass_low": pct(data["pass_rate_interval"][0]),
            f"{arm}.pass_high": pct(data["pass_rate_interval"][1]),
            f"{arm}.trials": str(data["trials"]),
            f"{arm}.failed": str(data["trials"] - data["passed"]),
            f"{arm}.calls": n1(mean["calls"]),
            f"{arm}.turns": n1(mean["turns"]),
            f"{arm}.tokens": n0(mean["task_context_tokens"]),
            f"{arm}.chars": n0(mean.get("delivered_chars", mean["result_chars"])),  # tool results that reached the agent
            f"{arm}.returned": n0(mean["result_chars"]),  # what the tools returned in full
            f"{arm}.cost": money(mean["cost_usd"]),
            f"{arm}.output_tokens": n0(mean["output_tokens"]),
            f"{arm}.seconds": n0(mean["seconds"]),
            f"{arm}.listed": str(listed),
            f"{arm}.discovery_calls": n1(discovery),
            f"{arm}.errors": n1(statistics.fmean(row["errors"] for row in rows)) if rows else "0",
        })
        if rows:
            facts.update({
                f"{arm}.median_calls": f"{statistics.median(row['calls'] for row in rows):g}",
                f"{arm}.median_tokens": n0(statistics.median(row["task_context_tokens"] for row in rows)),
                f"{arm}.max_calls": str(max(row["calls"] for row in rows)),
                f"{arm}.used_python": str(sum(1 for row in rows if any("execute_python" in str(call[0]) for call in row.get("call_log") or []))),
            })
        if rows and all(isinstance(row.get("last_prompt_tokens"), (int, float)) for row in rows):
            # The prompt of the agent's last request, fixed start included (the measure above leaves that start out).
            last_prompt[arm] = statistics.fmean(row["last_prompt_tokens"] for row in rows)
            facts[f"{arm}.last_prompt"] = n0(last_prompt[arm])
        if rows and all(isinstance(row.get("call_log"), list) for row in rows):
            # The engine's listing, by agent: all of it, or only the first page of a result longer than a page.
            # A call log entry is [tool, characters returned, failed, seconds, characters received].
            listings = [[entry for entry in row["call_log"] if entry[0] == "list_toolsets"] for row in rows]
            listings = [entries for entries in listings if entries]
            whole = sum(1 for entries in listings if any((entry[4] if len(entry) > 4 else entry[1]) >= entry[1] for entry in entries))
            facts[f"{arm}.listing_whole"] = str(whole)
            facts[f"{arm}.listing_first_page"] = str(len(listings) - whole)
        if rows and all(isinstance(row.get("call_log"), list) for row in rows):
            # What reached the agent, by who replied: the same split as the benchmark page's table.
            # A call log entry is [tool, characters returned, failed, seconds, characters received].
            discovery = own = other = 0.0
            for row in rows:
                for entry in row["call_log"]:
                    target, chars = entry[0], entry[4] if len(entry) > 4 else entry[1]
                    if target in DISCOVERY_TOOLS:
                        discovery += chars
                    elif target in OWN_TOOLS or str(target).startswith("unrealcli."):
                        own += chars
                    else:
                        other += chars
            total = discovery + own + other
            facts.update({
                f"{arm}.read": n0(total / len(rows)),
                f"{arm}.read_discovery": n0(discovery / len(rows)),
                f"{arm}.read_own": n0(own / len(rows)),
                f"{arm}.read_other": n0(other / len(rows)),
                f"{arm}.read_discovery_share": pct(discovery / total) if total else "0%",
            })
        for row in rows:
            if row.get("rep") in (0, 1, None) or result.get("reps") == 1:
                key = f"task.{row['task']}.{arm}"
                facts.update({
                    f"{key}.calls": str(row["calls"]),
                    f"{key}.tokens": n0(row["task_context_tokens"]),
                    f"{key}.chars": n0(row.get("delivered_chars", row["result_chars"])),
                    f"{key}.returned": n0(row["result_chars"]),
                    f"{key}.budget_cuts": str(row.get("budget_cuts", 0)),
                })
        if rows and all("budget_cuts" in row for row in rows):
            facts[f"{arm}.budget_cuts"] = str(sum(row["budget_cuts"] for row in rows))
            facts[f"{arm}.budget_cut_trials"] = str(sum(1 for row in rows if row["budget_cuts"]))
        entry = (result.get("paired_vs_baseline") or {}).get(arm)
        if not entry:
            continue
        for metric, short in (("task_context_tokens", "tokens"), ("calls", "calls"), ("turns", "turns"), ("cost_usd", "cost"), ("result_chars", "chars"), ("output_tokens", "output")):
            value = entry["metrics"][metric]
            base = value["baseline_mean"] or 1.0
            low, high = value["interval"]
            # The interval is of the mean difference per task (a bootstrap over tasks), shown in
            # the metric's own unit and, as the benchmark page does, as a share of the baseline's mean.
            unit = money if metric == "cost_usd" else (n1 if metric in ("calls", "turns") else n0)
            mean_difference = value["relative"] * base
            clear = (low > 0) == (high > 0) and low != 0 and high != 0
            facts.update({
                f"{arm}.vs.{short}": signed_pct(value["relative"]),
                f"{arm}.vs.{short}_cut": pct(value["relative"]),
                f"{arm}.vs.{short}_low": signed_pct(low / base),
                f"{arm}.vs.{short}_high": signed_pct(high / base),
                f"{arm}.vs.{short}_abs": unit(abs(mean_difference)),
                f"{arm}.vs.{short}_direction": "fewer" if mean_difference < 0 else "more",
                f"{arm}.vs.{short}_excludes_zero": "yes" if clear else "no",
                f"{arm}.vs.{short}_lower_on": str(value["tasks_lower"]),
                f"{arm}.vs.{short}_higher_on": str(value["tasks_higher"]),
            })
            if clear:  # a range of sizes means something only when the interval lies on one side of zero
                facts[f"{arm}.vs.{short}_range"] = f"{pct(min(abs(low), abs(high)) / base)} to {pct(max(abs(low), abs(high)) / base)}"
                facts[f"{arm}.vs.{short}_abs_range"] = f"{unit(min(abs(low), abs(high)))} to {unit(max(abs(low), abs(high)))}"
        rate = entry["pass_rate"]
        facts[f"{arm}.vs.pass_points"] = ("-" if rate["mean_difference"] < 0 else "+") + f"{abs(100 * rate['mean_difference']):.0f}"
        facts[f"{arm}.vs.tasks"] = str(entry["tasks"])
    # The spread behind a mean change: each task's change against the baseline (a task's value
    # under a setup is the mean of its runs, as in the paired comparison).
    cells: dict[tuple[str, str], list[float]] = {}
    for row in trials:
        cells.setdefault((row["task"], row["arm"]), []).append(row["task_context_tokens"])
    for arm in arms:
        changes = []
        for task in tasks:
            if arm != baseline and (task, arm) in cells and (task, baseline) in cells:
                before = statistics.fmean(cells[(task, baseline)])
                if before:
                    changes.append((statistics.fmean(cells[(task, arm)]) - before) / before)
        if changes:
            facts.update({
                f"{arm}.vs.tokens_task_min": signed_pct(min(changes)),
                f"{arm}.vs.tokens_task_max": signed_pct(max(changes)),
                f"{arm}.vs.tokens_task_median": signed_pct(statistics.median(changes)),
                f"{arm}.vs.tokens_task_halved": str(sum(1 for change in changes if change <= -0.5)),
            })
    # The last request with the fixed start counted in, against the baseline's (means over trials).
    if last_prompt.get(baseline):
        for arm in arms:
            if arm != baseline and arm in last_prompt:
                change = (last_prompt[arm] - last_prompt[baseline]) / last_prompt[baseline]
                facts[f"{arm}.vs.last"] = signed_pct(change)
                facts[f"{arm}.vs.last_cut"] = pct(change)
    facts["baseline"] = baseline
    # One UnrealCLI setup against another on the same tasks (the old plugin against the current one).
    means = {arm: result["arms"][arm]["all"] for arm in arms}
    for arm, base in (("route", "route0"), ("hook", "hook0")):
        if arm in means and base in means:
            for metric, short in (("task_context_tokens", "tokens"), ("cost_usd", "cost"), ("calls", "calls")):
                before = means[base][metric]["mean"] or 1.0
                facts[f"{arm}.vs_old.{short}"] = signed_pct((means[arm][metric]["mean"] - before) / before)
                facts[f"{arm}.vs_old.{short}_cut"] = pct((means[arm][metric]["mean"] - before) / before)
    return facts


def routing_facts(result: dict) -> dict[str, str]:
    facts: dict[str, str] = {}
    variants = result.get("variants") or {}
    for key, short in (("full (+ verbs, companions)", "router"), ("bm25 + generic tools (on every request)", "baseline"), ("bm25 (text only)", "bm25")):
        variant = variants.get(key)
        if not variant:
            continue
        for metric, name in (("pack_hit", "hit"), ("pack_complete", "complete")):
            value = variant.get(metric)
            if isinstance(value, (int, float)):
                facts[f"{short}.{name}"] = f"{100 * value:.1f}%"
        for metric, name in (("pack_chars_mean", "chars"), ("pack_tools_mean", "tools")):
            value = variant.get(metric)
            if isinstance(value, (int, float)):
                facts[f"{short}.{name}"] = n0(value) if value >= 100 else n1(value)
        if isinstance(variant.get("n"), int):
            facts["requests"] = str(variant["n"])
    paired = (result.get("comparisons") or {}).get("full (+ verbs, companions) vs bm25 + generic tools (on every request)") or {}
    for metric, name in (("pack_hit", "hit"), ("pack_complete", "complete")):
        entry = paired.get(metric) or {}
        if "gained" in entry and "lost" in entry and facts.get("requests"):
            points = 100.0 * (entry["gained"] - entry["lost"]) / int(facts["requests"])
            facts.update({
                f"paired.{name}.only_router": str(entry["gained"]),
                f"paired.{name}.only_baseline": str(entry["lost"]),
                f"paired.{name}.points": ("-" if points < 0 else "+") + f"{abs(points):.1f}",
                f"paired.{name}.p": f"{entry.get('mcnemar_p', 0):.2g}",
            })
    if facts.get("router.chars") and facts.get("baseline.chars"):
        facts["router.chars_share"] = pct(float(facts["router.chars"].replace(",", "")) / float(facts["baseline.chars"].replace(",", "")))
    # The baseline's generic tools: every tool the vocabulary file names outright, so a revised
    # vocabulary changes the baseline too.
    generic = result.get("generic_tools") or {}
    if isinstance(generic.get("count"), int):
        facts["generic_tools"] = str(generic["count"])
    if isinstance(generic.get("chars"), (int, float)):
        facts["generic_chars"] = n0(generic["chars"])
    return facts


COST_MODEL = "claude-opus-5-5"  # the model the end-to-end runs used; prices with prompt caching
CEILING_ARMS = ("oracle-pack",)  # a perfect pack: the cost model's floor, not a setup anyone can run


def cost_facts(result: dict) -> dict[str, str]:
    """Which setup the cost model prices lowest per request, by session length (``<requests>.first``),
    and how the pinned name map compares with the prompt hook and the best case of Unreal's tool search."""
    facts: dict[str, str] = {}
    arms = {name: sizes for name, sizes in (result.get("arms") or {}).items() if name not in CEILING_ARMS}
    for size in sorted({size for sizes in arms.values() for size in sizes}, key=int):
        price = {name: sizes[size]["usd_per_task"][COST_MODEL]["cached"] for name, sizes in arms.items() if size in sizes}
        facts[f"{size}.first"] = min(price, key=lambda name: (price[name], name))
        if {"static-map", "router-hook", "epic-oracle"} <= set(price):
            facts[f"{size}.map_vs_hook"] = pct(price["static-map"] / price["router-hook"])
            facts[f"{size}.map_beats_hook_and_search"] = "yes" if price["static-map"] < min(price["router-hook"], price["epic-oracle"]) else "no"
    return facts


def replay_facts(result: dict, arm: str) -> dict[str, str]:
    """The task the film replays (media/replay.py picks it) under the baseline and under ``arm``."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from replay import pick_task, task_tokens, trial_of

    from html import escape

    baseline = result["baseline"]
    task = pick_task(result, baseline, arm)
    facts = {"replay.task": task, "replay.arm": arm}
    # Why this task: its saving is the closest to the mean saving (over the tasks passed under both).
    tokens = task_tokens(result, baseline, arm)
    savings = [before - after for before, after in tokens.values()]
    facts.update({
        "replay.saving": n0(tokens[task][0] - tokens[task][1]),
        "replay.mean_saving": n0(statistics.fmean(savings)),
        "replay.mean_saving_tasks": str(len(savings)),
    })
    # The change the film draws over the two runs it replays.
    before, after = trial_of(result, task, baseline)["task_context_tokens"], trial_of(result, task, arm)["task_context_tokens"]
    if before:
        facts["replay.change"] = signed_pct((after - before) / before)
        facts["replay.change_cut"] = pct((after - before) / before)
    request = os.path.join(REPO, "evals", "tasks", str(result.get("split") or "dev"), task, "task.json")
    if os.path.isfile(request):
        with open(request, encoding="utf-8") as handle:
            facts["replay.request"] = escape(str(json.load(handle).get("request") or ""))
    for name, setup in (("base", baseline), ("arm", arm)):
        row = trial_of(result, task, setup)
        # The film's rows as a list: the tool, and the characters of its reply that reached the agent.
        items = []
        for entry in row.get("call_log") or []:
            target, returned, received = str(entry[0]), int(entry[1]), int(entry[4]) if len(entry) > 4 else int(entry[1])
            short = ".".join(target.split(".")[-2:]) if target.count(".") > 1 else target
            amount = f"{received:,} of {returned:,} characters" if returned > received else f"{received:,} characters"
            items.append(f"<li><code>{escape(short)}</code>: {amount}</li>")
        facts[f"replay.{name}.calls_html"] = "<ol>" + "".join(items) + "</ol>"
        facts.update({
            f"replay.{name}.calls": str(row["calls"]),
            f"replay.{name}.chars": n0(row.get("delivered_chars", row["result_chars"])),
            f"replay.{name}.returned": n0(row["result_chars"]),
            f"replay.{name}.tokens": n0(row["task_context_tokens"]),
            f"replay.{name}.budget_cuts": str(row.get("budget_cuts", 0)),
        })
    return facts


def long_facts(result: dict) -> dict[str, str]:
    """Facts of the scored long-session run (``ucli bench pilot score-sessions``), keyed
    ``<arm>.<fact>`` plus run-level keys. Means are per session unless the key says otherwise."""
    facts: dict[str, str] = {}
    sessions = [row for row in result["sessions"] if row["ran"]]
    parts = [row for row in result["parts"] if row["ran"] and not row["check_error"]]
    arms = [arm for arm in result["arms_order"] if result["arms"][arm]["sessions"]]
    each = max(result["arms"][arm]["sessions"] for arm in arms)
    size = max(row["parts"] for row in sessions)
    facts.update({
        "sessions": str(len(sessions)),
        "sessions_word": word(len(sessions)),
        "each": str(each),
        "each_word": word(each),
        "size": str(size),
        "size_word": word(size),
        "arms": str(len(arms)),
        "arms_word": word(len(arms)),
        "requests": n0(len(parts)),
        "passed": n0(sum(1 for row in parts if row["passed"])),
        "total_cost": f"${sum(row['cost_usd'] for row in sessions):,.0f}",
        "peak": n0(max(row["peak_prompt_tokens"] for row in sessions)),
        "drops": str(sum(row["context_drops"] for row in sessions)),
        "prefix_tokens": n0(min(row["first_prompt_tokens"] for row in sessions)),
    })

    def replies(rows: list[dict], own: bool) -> float:
        """Mean characters per request received from UnrealCLI's own tools (``own``) or from the engine's discovery tools."""
        total = 0
        for row in rows:
            for target, _returned, _failed, _when, received in row["call_log"]:
                mine = target in OWN_TOOLS or str(target).startswith("unrealcli.")
                if (own and mine) or (not own and target in DISCOVERY_TOOLS):
                    total += received
        return total / max(1, len(rows))

    for arm in arms:
        data = result["arms"][arm]
        rows = [row for row in parts if row["arm"] == arm]
        first, later = [row for row in rows if row["part"] == 1], [row for row in rows if row["part"] > 1]
        mean = {metric: values["mean"] for metric, values in data["per_session"].items()}
        listings = sum(1 for row in rows for entry in row["call_log"] if entry[0] == "list_toolsets")
        facts.update({
            f"{arm}.tokens": n0(mean["session_context_tokens"]),
            f"{arm}.cost": money(mean["cost_usd"]),
            f"{arm}.calls": n1(mean["calls"]),
            f"{arm}.turns": n1(mean["turns"]),
            f"{arm}.last": n0(mean["last_prompt_tokens"]),
            f"{arm}.chars": n0(mean["delivered_chars"]),
            f"{arm}.passed": str(data["passed"]),
            f"{arm}.requests": str(data["parts"]),
            f"{arm}.per_request": n0(statistics.fmean(row["context_added_tokens"] for row in rows)),
            f"{arm}.first_request": n0(statistics.fmean(row["context_added_tokens"] for row in first)),
            f"{arm}.later_request": n0(statistics.fmean(row["context_added_tokens"] for row in later)),
            f"{arm}.listings": n1(listings / data["sessions"]),
            f"{arm}.discovery_first": n0(replies(first, own=False)),
            f"{arm}.discovery_later": n0(replies(later, own=False)),
            f"{arm}.own_first": n0(replies(first, own=True)),
            f"{arm}.own_later": n0(replies(later, own=True)),
        })
    hook = [row for row in sessions if row["arm"] == "hook"]
    if hook:
        facts["hook.pack_chars"] = n0(statistics.fmean(row["hook_chars"] for row in hook))
        facts["hook.silent"] = str(sum(row["hook_silent"] for row in hook))
    for arm, entry in (result.get("paired_vs_baseline") or {}).items():
        if not entry.get("sessions"):
            continue
        for metric, key in (("session_context_tokens", "tokens"), ("cost_usd", "cost"), ("calls", "calls"), ("turns", "turns")):
            value = entry["session_metrics"][metric]
            facts[f"{arm}.vs.{key}"] = signed_pct(value["relative"])
            facts[f"{arm}.vs.{key}_cut"] = pct(value["relative"])
            facts[f"{arm}.vs.{key}_lower_in"] = str(value["sessions_lower"])
        for row in entry["by_length"]:
            facts[f"{arm}.vs.at{row['tasks']}"] = signed_pct(row["context_relative"])
            facts[f"{arm}.vs.cost_at{row['tasks']}"] = signed_pct(row["cost_relative"])
        added = entry["part_metrics"]["context_added_tokens"]
        facts[f"{arm}.vs.requests_lower"] = str(added["parts_lower"])
        facts[f"{arm}.vs.requests"] = str(entry["parts"])
    return facts


def live_long_facts(result: dict) -> dict[str, str]:
    """Facts of the live Claude Code long-horizon case study (``evals/results/live_long_task_ue59.json``)."""
    facts: dict[str, str] = {}
    arms = [arm for arm in result.get("arms_order") or [] if arm in (result.get("arms") or {})]
    catalog = result.get("catalog") or {}
    client = result.get("client") or {}
    controls = result.get("controls") or {}
    subsystems = result.get("subsystems") or []
    model = str(result.get("model") or "")
    facts.update({
        "engine": str(result.get("engine_version") or ""),
        "model": MODEL_NAMES.get(model, model),
        "effort": str(result.get("effort") or ""),
        "client": str(client.get("name") or ""),
        "client_version": str(client.get("version") or ""),
        "runs": str(result.get("n_runs") or 1),
        "arms": str(len(arms)),
        "arms_word": word(len(arms)),
        "subsystems": str(len(subsystems)),
        "subsystems_word": word(len(subsystems)),
        "checks": str(result.get("checks_total") or 0),
        "controls.noop": str((controls.get("noop") or {}).get("checks_passed", 0)),
        "controls.reference": str((controls.get("reference") or {}).get("checks_passed", 0)),
        "all_passed": "yes" if arms and all((result["arms"][arm].get("grade") or {}).get("passed_all") for arm in arms) else "no",
    })
    for key, out in (
        ("indexed_toolsets", "toolsets"),
        ("indexed_tools", "tools"),
        ("stock_toolsets", "stock_toolsets"),
        ("stock_tools", "stock_tools"),
        ("assets", "assets"),
        ("level_actors", "actors"),
    ):
        if isinstance(catalog.get(key), (int, float)):
            facts[out] = n0(catalog[key])
    for arm in arms:
        data = result["arms"][arm]
        grade = data.get("grade") or {}
        timing = data.get("timing") or {}
        turns = data.get("turns") or {}
        calls = data.get("tool_calls") or {}
        by_tool = calls.get("by_mcp_tool") or {}
        chars = data.get("result_chars") or {}
        tokens = data.get("tokens") or {}
        cost = data.get("cost_usd") or {}
        hook = data.get("hook") or {}
        facts.update({
            f"{arm}.passed": str(grade.get("checks_passed", 0)),
            f"{arm}.checks": str(grade.get("checks_total", 0)),
            f"{arm}.passed_all": "yes" if grade.get("passed_all") else "no",
            f"{arm}.seconds": n0(timing.get("wall_seconds", 0)),
            f"{arm}.seconds_1": n1(timing.get("wall_seconds", 0)),
            f"{arm}.turns": str(turns.get("api_turns", 0)),
            f"{arm}.claude_turns": str(turns.get("claude_num_turns", 0)),
            f"{arm}.calls": str(calls.get("total", 0)),
            f"{arm}.errors": str(calls.get("errors", 0)),
            f"{arm}.listed": str(by_tool.get("list_toolsets", 0)),
            f"{arm}.described_toolsets": str(by_tool.get("describe_toolsets", 0)),
            f"{arm}.discovery_chars": n0(chars.get("total_discovery_chars", 0)),
            f"{arm}.total_chars": n0(chars.get("total_result_chars", 0)),
            f"{arm}.discovery_share": pct(chars.get("discovery_share", 0)),
            f"{arm}.first_prompt": n0(tokens.get("first_prompt_tokens", 0)),
            f"{arm}.peak_prompt": n0(tokens.get("peak_prompt_tokens", 0)),
            f"{arm}.tokens": n0(tokens.get("task_context_added_tokens", 0)),
            f"{arm}.processed_tokens": n0(tokens.get("prompt_tokens_processed", 0)),
            f"{arm}.output_tokens": n0(tokens.get("output_tokens", 0)),
            f"{arm}.cost": money(cost.get("claude_reported_usd", 0)),
            f"{arm}.cost_5m": money(cost.get("list_price_5m_cache_usd", 0)),
        })
        if hook.get("fired"):
            facts.update({
                f"{arm}.hook_ms": n0(hook.get("elapsed_ms", 0)),
                f"{arm}.hook_chars": n0(hook.get("additional_context_chars", 0)),
                f"{arm}.hook_tools": str(hook.get("tools_injected", 0)),
            })
    rel_map = (
        ("task_context_added_tokens_rel", "tokens"),
        ("peak_prompt_tokens_rel", "peak"),
        ("prompt_tokens_processed_rel", "processed"),
        ("cost_reported_rel", "cost"),
        ("cost_5m_list_rel", "cost_5m"),
        ("wall_seconds_rel", "seconds"),
        ("api_turns_rel", "turns"),
        ("tool_calls_rel", "calls"),
        ("total_discovery_chars_rel", "discovery"),
        ("total_result_chars_rel", "chars"),
        ("output_tokens_rel", "output"),
    )
    for arm, entry in (result.get("vs_stock") or {}).items():
        if not isinstance(entry, dict):
            continue
        for field, short in rel_map:
            value = entry.get(field)
            if isinstance(value, (int, float)):
                facts[f"{arm}.vs.{short}"] = signed_pct(value)
                facts[f"{arm}.vs.{short}_cut"] = pct(value)
    return facts


def film_facts(assets: str, pilot: dict | None) -> dict[str, str]:
    """What the built film holds (``film.json``, written by ``media/make_film.py`` beside the
    film), as facts under ``V``. A film that opens with a rendered clip gets a paragraph for its
    text description and a clause for its caption; a film without one gets empty strings there."""
    from html import escape

    path = os.path.join(assets, "film.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        made = json.load(handle)
    facts = {
        "V.seconds": f"{made.get('seconds') or 0:.0f}",
        "V.long_sessions": "yes" if made.get("long_sessions") else "no",
        "V.shot": "no",
        "V.opening_html": "",
        "V.opening_caption": "",
        "V.replay_lead": "one held-out task",
        "V.title_lead": "It opens with a title",
    }
    shot = made.get("shot")
    if not shot or not pilot:
        return facts
    task = str(shot.get("task") or "")
    task_file = os.path.join(REPO, "evals", "tasks", str(pilot.get("split") or "test"), task, "task.json")
    with open(task_file, encoding="utf-8") as handle:
        request = json.load(handle)["request"]
    runs = [row for row in pilot["trials"] if row["task"] == task and row["ran"] and not row["check_error"]]
    passed = sum(1 for row in runs if row["passed"])
    tasks = len({row["task"] for row in pilot["trials"]})
    seconds = float(shot.get("seconds") or 0)
    length = f"{word(round(seconds))} seconds" if seconds == round(seconds) else f"{seconds:g} seconds"
    shows = f" {escape(str(shot['alt']))}" if shot.get("alt") else ""
    facts.update({
        "V.shot": "yes",
        "V.shot.task": task,
        "V.shot.seconds": f"{seconds:g}",
        "V.shot.passed": str(passed),
        "V.shot.runs": str(len(runs)),
        "V.shot.described": "yes" if shot.get("alt") else "no",
        "V.opening_html": (
            f"<p>It opens with {length} of rendered Unreal, the result of one of the {tasks} held-out tasks: <q>{escape(request)}</q>{shows} "
            f"A band along the bottom of the picture gives that request and says that agents passed the task in {passed} of {len(runs)} runs. "
            f"{escape(str(shot.get('note') or ''))}</p>"
        ),
        "V.opening_caption": "one held-out task's result as the engine renders it, then ",
        "V.replay_lead": "another held-out task",
        "V.title_lead": "Then a title",
    })
    return facts


def build_facts(pilot_arm: str = "gateway") -> dict[str, str]:
    facts: dict[str, str] = {}
    catalog = load("catalog_ue59.json")
    if catalog:
        for key in ("toolsets", "tools", "list_toolsets_chars", "describe_toolsets_mean_chars", "describe_toolsets_max_chars", "describe_tools_mean_chars", "eager_definitions_chars", "static_name_map_chars"):
            if isinstance(catalog.get(key), (int, float)):
                facts[f"C.{key}"] = n0(catalog[key])
        facts["C.engine"] = str(catalog.get("engine_version") or "").split("+")[0]
        if isinstance(catalog.get("eager_share_of_1m_context"), (int, float)):
            facts["C.eager_share"] = pct(catalog["eager_share_of_1m_context"])
        if isinstance(catalog.get("project_assets"), int):
            facts["C.project_assets"] = n0(catalog["project_assets"])
    for prefix, name in (("R", "routing_test.json"), ("F", "routing_fresh.json"), ("D", "routing_dev.json"), ("R1", "first/routing_test.json"), ("F1", "first/routing_fresh.json")):
        result = load(name)
        if result:
            facts.update({f"{prefix}.{key}": value for key, value in routing_facts(result).items()})
    for prefix, name in (("T", "pilot_test.json"), ("A", "pilot_dev.json"), ("B", "pilot_dev_before.json")):
        result = load(name)
        if result:
            facts.update({f"{prefix}.{key}": value for key, value in pilot_facts(result).items()})
            if prefix == "T" and pilot_arm in result["arms"] and result["arms"][pilot_arm]["trials"]:
                facts.update({f"T.{key}": value for key, value in replay_facts(result, pilot_arm).items()})
    for prefix, name in (("M", "cost_test.json"), ("MW", "cost_test_warm.json")):
        result = load(name)
        if result:
            facts.update({f"{prefix}.{key}": value for key, value in cost_facts(result).items()})
    long = load("pilot_long_test.json")
    if long and long.get("kind") == "sessions":
        facts.update({f"L.{key}": value for key, value in long_facts(long).items()})
    live_long = load("live_long_task_ue59.json")
    if live_long and live_long.get("kind") == "live_long_case_study":
        facts.update({f"LL.{key}": value for key, value in live_long_facts(live_long).items()})
    from ucli.gateway import DEFAULT_MAX_RESULT_CHARS

    facts["G.max_result_chars"] = n0(DEFAULT_MAX_RESULT_CHARS)
    return facts


def number(text: str) -> float:
    """A fact back as a number: "1,872", "-50%", "$0.79", "12.4"."""
    return float(re.sub(r"[^0-9.\-]", "", text.replace("+", "")) or 0)


# Phrases the templates type out in words, each with the data that must hold for it to stay
# true. A build that would publish one of them against the data stops instead.
CLAIMS = (
    ("every stock run called list_toolsets", lambda f: f["T.stock.listed"] == f["T.stock.trials"]),
    ("no current route run called list_toolsets", lambda f: f["T.route.listed"] == "0"),
    ("all stock tasks passed", lambda f: f["T.stock.passed"] == f["T.stock.trials"]),
    ("all gateway tasks passed, and the gateway was lower on every task", lambda f: f["T.gateway.passed"] == f["T.gateway.trials"] and f["T.gateway.vs.tokens_lower_on"] == f["T.tasks"]),
    ("one trial failed, under the route call, and the result file records its answer as piped and empty at the check", lambda f: f["T.failed"] == "1" and f["T.route.failed"] == "1" and f["T.failed_piped_empty"] == "1"),
    ("every agent under Unreal's tool search read the listing again, some only its first page and the rest all of it", lambda f: number(f["T.stock.listing_first_page"]) + number(f["T.stock.listing_whole"]) == number(f["T.stock.listed"]) == number(f["T.stock.trials"]) and number(f["T.stock.listing_first_page"]) > 0 and number(f["T.stock.listing_whole"]) > 0),
    ("the gateway's change per task ran between two cuts (every task's change is below zero)", lambda f: f["T.gateway.vs.tokens_task_max"].startswith("-") and f["T.gateway.vs.tokens_task_min"].startswith("-")),
    ("with the fixed start counted in, the gateway's last request was smaller on average", lambda f: f["T.gateway.vs.last"].startswith("-")),
    ("the replayed task's saving is the one closest to the mean over all tasks, and smaller as a share than the average", lambda f: f["T.replay.mean_saving_tasks"] == f["T.tasks"] and number(f["T.replay.change_cut"]) < number(f["T.gateway.vs.tokens_cut"]) and f["T.replay.change"].startswith("-")),
    ("the baseline's generic tools grew between the two scorings and its pack with them, the router's own packs got smaller, and the router's pack was smaller than the baseline's in both", lambda f: number(f["R1.generic_tools"]) < number(f["R.generic_tools"]) and number(f["R1.baseline.chars"]) < number(f["R.baseline.chars"]) and number(f["R.router.chars"]) < number(f["R1.router.chars"]) and number(f["R1.router.chars"]) < number(f["R1.baseline.chars"]) and number(f["R.router.chars"]) < number(f["R.baseline.chars"])),
    ("the cost model put the map ahead of the hook and Unreal's tool search over several requests", lambda f: all(f[f"M.{size}.map_beats_hook_and_search"] == "yes" for size in ("5", "20"))),
    ("for a single request it put the hook first when every session writes the prefix, and the map far ahead of the hook when the prefix is cached", lambda f: f["M.1.first"] == "router-hook" and f["MW.1.first"] == "static-map" and number(f["MW.1.map_vs_hook"]) <= 50),
    ("the pilot did not bear the map's lead out: the map cost about what the hook did", lambda f: abs(number(f["T.map.cost"]) - number(f["T.hook.cost"])) <= 0.05),
    ("the three current setups each added less context, with intervals that exclude zero", lambda f: all(f[f"T.{arm}.vs.tokens_excludes_zero"] == "yes" and f[f"T.{arm}.vs.tokens"].startswith("-") for arm in ("gateway", "route", "hook"))),
    ("the gateway and the route call cost less, the hook's cost difference could be noise", lambda f: f["T.gateway.vs.cost_excludes_zero"] == "yes" and f["T.route.vs.cost_excludes_zero"] == "yes" and f["T.hook.vs.cost_excludes_zero"] == "no"),
    ("the map did not change the context added, and lowered calls and cost", lambda f: f["T.map.vs.tokens_excludes_zero"] == "no" and f["T.map.vs.calls_excludes_zero"] == "yes" and f["T.map.vs.cost_excludes_zero"] == "yes" and f["T.map.vs.cost"].startswith("-")),
    ("the instructed Python path cost more and wrote about three times the output", lambda f: f["T.python.vs.cost_excludes_zero"] == "yes" and f["T.python.vs.cost"].startswith("+") and 2.5 <= number(f["T.python.output_tokens"]) / number(f["T.stock.output_tokens"]) <= 3.5),
    ("the earlier setup saved less than the current one", lambda f: number(f["T.route0.vs.tokens"]) > number(f["T.route.vs.tokens"])),
    ("the gateway cut one result in one trial, on the task the film replays", lambda f: f["T.gateway.budget_cuts"] == "1" and f["T.gateway.budget_cut_trials"] == "1" and f["T.replay.arm"] == "gateway" and f["T.replay.arm.budget_cuts"] == "1"),
    ("the film replays the task that lowers a particle emitter's spawn rate (the film's description says so in words)", lambda f: f["T.replay.task"] == "t6-niagara-spore-rate"),
    ("on labels the router tied its baseline in both scorings", lambda f: number(f["R1.paired.hit.p"]) > 0.05 and number(f["R.paired.hit.p"]) > 0.05),
    ("the first dev run still opened the listing, the second did not", lambda f: number(f["B.route.listed"]) > 0 and f["A.route.listed"] == "0"),
    ("the Sequencer task took more calls and less context under the route call", lambda f: number(f["T.task.t6-seq-pillar-rise.route.calls"]) > number(f["T.task.t6-seq-pillar-rise.stock.calls"]) and number(f["T.task.t6-seq-pillar-rise.route.tokens"]) < number(f["T.task.t6-seq-pillar-rise.stock.tokens"])),
    # The long sessions.
    ("every request of the long sessions passed, under three setups, on the tasks of the held-out run", lambda f: f["L.passed"] == f["L.requests"] and f["L.arms"] == "3" and number(f["L.each"]) * number(f["L.size"]) == number(f["T.tasks"])),
    ("in a long session the hook and the gateway each added less context and cost less than Unreal's tool search, in every session", lambda f: all(f[f"L.{arm}.vs.{key}"].startswith("-") and f[f"L.{arm}.vs.{key}_lower_in"] == f["L.each"] for arm in ("hook", "gateway") for key in ("tokens", "cost"))),
    ("the gateway's saving over a long session was less than half of its single-task saving, in context and in cost a little more than half", lambda f: number(f["L.gateway.vs.tokens_cut"]) < number(f["T.gateway.vs.tokens_cut"]) / 2 and number(f["T.gateway.vs.cost_cut"]) / 2 <= number(f["L.gateway.vs.cost_cut"]) < number(f["T.gateway.vs.cost_cut"])),
    ("in a long session the hook made about half the tool calls of Unreal's tool search, cost less than the gateway and added more context than it", lambda f: 40 <= number(f["L.hook.vs.calls_cut"]) <= 60 and f["L.hook.vs.calls"].startswith("-") and number(f["L.hook.cost"]) < number(f["L.gateway.cost"]) and number(f["L.hook.tokens"]) > number(f["L.gateway.tokens"])),
    ("after the first task the hook's session had added more than Unreal's tool search (its packs are all in the first message), and the gateway's less", lambda f: f["L.hook.vs.at1"].startswith("+") and f["L.gateway.vs.at1"].startswith("-")),
    ("under Unreal's tool search a later request still received discovery replies, fewer than the first, and the listing was read more than once per session on average", lambda f: 0 < number(f["L.stock.discovery_later"]) < number(f["L.stock.discovery_first"]) and number(f["L.stock.listings"]) > 1),
    ("the gateway's own replies did not shrink after the first request", lambda f: number(f["L.gateway.own_later"]) >= number(f["L.gateway.own_first"])),
    ("no long session reached the point where the harness drops context, and neither UnrealCLI setup read the listing", lambda f: f["L.drops"] == "0" and f["L.hook.listings"] == "0.0" and f["L.gateway.listings"] == "0.0"),
    ("the hook's agents made fewer requests to the model than those under Unreal's tool search", lambda f: number(f["L.hook.turns"]) < number(f["L.stock.turns"])),
    ("a later request of a long session added less than a single-task session did, under Unreal's tool search and through the gateway, and the gateway's later requests added less than the tool search's", lambda f: number(f["L.stock.later_request"]) < number(f["T.stock.tokens"]) and number(f["L.gateway.later_request"]) < number(f["T.gateway.tokens"]) and number(f["L.gateway.later_request"]) < number(f["L.stock.later_request"])),
    ("the long-session saving was about a fifth in context through the gateway and about a quarter in dollars with the hook", lambda f: 17 <= number(f["L.gateway.vs.tokens_cut"]) <= 23 and 22 <= number(f["L.hook.vs.cost_cut"]) <= 28),
    # The live Claude Code long-horizon case study.
    (
        "in the live Claude Code case study all three setups passed every check, neither UnrealCLI setup called list_toolsets, and both cut added context, cost and wall time",
        lambda f: (
            f["LL.all_passed"] == "yes"
            and f["LL.stock.listed"] != "0"
            and f["LL.gateway.listed"] == "0"
            and f["LL.gateway.described_toolsets"] == "0"
            and f["LL.gateway_hook.listed"] == "0"
            and all(f[f"LL.{arm}.vs.{key}"].startswith("-") for arm in ("gateway", "gateway_hook") for key in ("tokens", "cost", "seconds"))
        ),
    ),
    # The film as built (media/out/film.json).
    ("the film opens with the Sequencer task as the engine renders it, described in words, and shows the long sessions before it closes", lambda f: f["V.shot"] == "yes" and f["V.shot.task"] == "t6-seq-pillar-rise" and f["V.shot.described"] == "yes" and f["V.shot.passed"] == f["V.shot.runs"] and f["V.long_sessions"] == "yes"),
)


def check_claims(facts: dict[str, str]) -> list[str]:
    """The typed-out phrases the data no longer supports (or cannot be checked for)."""
    broken = []
    for phrase, holds in CLAIMS:
        try:
            if not holds(facts):
                broken.append(phrase)
        except KeyError as missing:
            broken.append(f"{phrase} (no fact {missing})")
    return broken


PHONE_WIDTH = 400  # the chart is drawn again at this width, so its text stays readable on a phone
PHONE_MEDIA = "(max-width: 640px)"


def image_html(entry: dict, slug: str, name: str) -> str:
    """The figure's image alone, for a template that writes its own caption. When the figure
    has a version drawn for a phone, a <picture> offers it to narrow screens."""
    from html import escape

    # data-title: the chart's own title, a short name for the button that enlarges it.
    named = f' data-title="{escape(entry["title"], quote=True)}"' if entry.get("title") else ""
    image = f'<img src="/w/{slug}/{name}.svg" width="{entry["width"]}" height="{entry["height"]}" alt="{escape(entry["alt"], quote=True)}"{named} loading="lazy">'
    phone = entry.get("phone")
    if not phone:
        return image
    return f'<picture><source media="{PHONE_MEDIA}" srcset="/w/{slug}/{name}-m.svg" width="{phone["width"]}" height="{phone["height"]}">{image}</picture>'


def figure_html(entry: dict, slug: str, name: str) -> str:
    from html import escape

    return f'<figure>\n  {image_html(entry, slug, name)}\n  <figcaption>{escape(entry["caption"])}</figcaption>\n</figure>'


def fill(text: str, facts: dict[str, str], figures: dict[str, dict], slug: str, where: str) -> str:
    """Put the facts and figures into a template. In a JSON template a value goes inside a
    string, so it is escaped as JSON text."""
    missing: list[str] = []
    quote = (lambda value: json.dumps(value, ensure_ascii=False)[1:-1]) if where.endswith(".json") else (lambda value: value)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key.startswith(("figure:", "img:")):
            kind, name = key.split(":", 1)
            if name not in figures:
                missing.append(key)
                return match.group(0)
            return quote(figure_html(figures[name], slug, name) if kind == "figure" else image_html(figures[name], slug, name))
        if key not in facts:
            missing.append(key)
            return match.group(0)
        return quote(facts[key])

    out = PLACEHOLDER.sub(replace, text)
    if missing:
        raise SystemExit(f"{where}: no value for {', '.join(sorted(set(missing)))}")
    return out


POST_LIMIT = 280  # characters X allows in one post without a subscription; a link counts as 23


def launch_post(facts: dict[str, str], templates_dir: str, out_dir: str) -> str:
    """Fill media/writeup/launch.template.md into <out_dir>/launch-post.md and report each
    section's length as X counts it. Returns a line to print, or "" when there is no template."""
    source = os.path.join(templates_dir, "launch.template.md")
    if not os.path.isfile(source):
        return ""
    with open(source, encoding="utf-8") as handle:
        text = fill(handle.read(), facts, {}, "", "launch.template.md")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "launch-post.md")
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    lengths = []
    for section in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        title, _, body = section.partition("\n")
        counted = len(re.sub(r"https?://\S+", "x" * 23, body.strip()))
        lengths.append(f"{title.strip()}: {counted}" + (" (over the limit)" if counted > POST_LIMIT else ""))
    return f"wrote {target}; characters as X counts them, limit {POST_LIMIT}: " + "; ".join(lengths)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", help="the site repository (content/writeups and public/w are written there)")
    parser.add_argument("--slug", default="unrealcli")
    parser.add_argument("--templates", default=os.path.join(REPO, "media", "writeup"))
    parser.add_argument("--assets", default=os.path.join(REPO, "media", "out"), help="folder with film.mp4, poster.webp, cover.webp and og.png")
    parser.add_argument("--pilot-arm", default="gateway", help="the setup the per-task figure sets against the baseline")
    parser.add_argument("--facts", action="store_true", help="print every placeholder and its value, then stop")
    args = parser.parse_args()

    facts = build_facts(args.pilot_arm)
    facts.update(film_facts(args.assets, load("pilot_test.json")))
    if args.facts:
        for key in sorted(facts):
            print(f"{key} = {facts[key]}")
        return 0
    broken = check_claims(facts)
    if broken:
        raise SystemExit("the templates say in words what the results no longer show; rewrite those sentences first:\n  " + "\n  ".join(broken))
    line = launch_post(facts, args.templates, args.assets)
    if line:
        print(line)
    if not args.site:
        parser.error("--site is required unless --facts is given")
    from ucli.bench.charts import render_figures

    public = os.path.join(args.site, "public", "w", args.slug)
    content = os.path.join(args.site, "content", "writeups", args.slug)
    os.makedirs(public, exist_ok=True)
    os.makedirs(content, exist_ok=True)
    # Everything in public/ is served, so only the figures the templates place are written there.
    templates = {}
    for template in ("body.template.html", "meta.template.json"):
        with open(os.path.join(args.templates, template), encoding="utf-8") as handle:
            templates[template] = handle.read()
    placed = {match.group(1).split(":", 1)[1] for text in templates.values() for match in PLACEHOLDER.finditer(text) if match.group(1).startswith(("figure:", "img:"))}
    scratch = tempfile.mkdtemp(prefix="ucli_writeup_")
    try:
        drawn = render_figures(os.path.join(REPO, "evals", "results"), scratch, "dark", pilot_arm=args.pilot_arm, width=960)
        figures = {entry["name"]: entry for entry in drawn}
        for entry in drawn:
            with open(entry["path"], encoding="utf-8") as handle:
                found = re.search(r"<title[^>]*>(.*?)</title>", handle.read(), re.DOTALL)
            entry["title"] = unescape(found.group(1)).strip() if found else ""
        narrow = render_figures(os.path.join(REPO, "evals", "results"), os.path.join(scratch, "phone"), "dark", pilot_arm=args.pilot_arm, width=PHONE_WIDTH)
        for entry in narrow:
            if entry["name"] in figures:
                figures[entry["name"]]["phone"] = entry
        # A chart that had to cut a label with an ellipsis has lost meaning: stop instead of publishing it.
        from ucli.bench.charts import ELLIPSIS

        cut = []
        for entry in drawn:
            for kind, source in (("wide", entry), ("phone", entry.get("phone"))):
                if entry["name"] in placed and source:
                    with open(source["path"], encoding="utf-8") as handle:
                        drawing = re.sub(r"<(title|desc)[^>]*>.*?</\1>", "", handle.read(), flags=re.DOTALL)
                    if ELLIPSIS in drawing:
                        cut.append(f"{entry['name']} ({kind})")
        if cut:
            raise SystemExit("these charts cut a label short; widen them or shorten the label: " + ", ".join(cut))
        for entry in drawn:
            for suffix, source in ((".svg", entry), ("-m.svg", entry.get("phone"))):
                target = os.path.join(public, entry["name"] + suffix)
                if entry["name"] in placed and source:
                    shutil.copyfile(source["path"], target)
                elif os.path.isfile(target):
                    os.remove(target)  # a figure an earlier build placed and this one does not
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    for name in ("film.mp4", "poster.webp", "cover.webp", "og.png"):
        source = os.path.join(args.assets, name)
        if os.path.isfile(source):
            shutil.copyfile(source, os.path.join(public, name))
    for template, target in (("body.template.html", "body.html"), ("meta.template.json", "meta.json")):
        text = fill(templates[template], facts, figures, args.slug, template)
        if target.endswith(".json"):
            built = json.loads(text)  # the filled metadata must still be valid JSON
            # Publishing is done on the site: a rebuild keeps what was set there.
            try:
                with open(os.path.join(content, target), encoding="utf-8") as handle:
                    current = json.load(handle)
            except (OSError, ValueError):
                current = {}
            kept = {key: current[key] for key in ("published", "publishedAt", "position") if key in current and current[key] != built.get(key)}
            if kept:
                built.update(kept)
                text = json.dumps(built, indent=2, ensure_ascii=False) + "\n"
                print("kept from the site's meta.json: " + ", ".join(f"{key} = {value!r}" for key, value in kept.items()))
        with open(os.path.join(content, target), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    words = len(re.sub(r"<[^>]+>", " ", open(os.path.join(content, "body.html"), encoding="utf-8").read()).split())
    print(f"wrote {content} ({words:,} words) and {len(placed & set(figures))} figures in {public}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
