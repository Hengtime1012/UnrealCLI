"""Renders the benchmark page and the README's generated blocks from result files, so no number is typed by hand.

The page leads with what a reader needs: a short summary, the end-to-end pilot, retrieval on
requests the rules were not tuned on, and what the catalog costs. Everything else is in an appendix: ablations,
the dev split, groups of requests, retrieval details, the modeled discovery cost, export
integrity, hook latency and how to reproduce. Every number comes from the result files in
``evals/results``. The few that describe the pilot harness itself (the size at which a long
tool result is paged, the validation controls) are read from ``ucli.bench.pilot``.

The paired difference between the router and its strongest baseline is computed here, from
the discordant counts each routing result records (see ``paired_difference``).
"""

from __future__ import annotations

import argparse
import fnmatch
import html
import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from typing import Any

from . import pilot_long_report, pilot_report
from .routing import BM25, BM25_PLUS_GENERIC, FULL, GENERIC_ONLY

ARM_NOTES = {
    "epic-oracle": "Unreal's tool search with perfect choices: the listing, the right toolsets, the needed tools. The best case of the stock flow, not a prediction.",
    "epic-scripted": "Unreal's tool search where toolsets are picked by keyword match (with the router's synonym list), a few at a time. A pessimistic stand-in for a model.",
    "listing-pinned": "the `list_toolsets` text kept in the cached system prompt",
    "static-map": "a name-only map of all tools kept in the cached system prompt (`ucli map`); the model is assumed to pick the right tool from names alone",
    "router-hook": "**this project**: pack injected with the prompt; a miss is recovered the way `epic-oracle` discovers",
    "router-hook-scripted": "**this project**: the same pack; a miss is recovered the way `epic-scripted` discovers",
    "router-tool": "**this project**: pack returned by one `route` call",
    "router-hook+map": "**this project**: pack injected with the prompt, plus the pinned name map; a miss goes straight to `describe_tools`",
    "router-json": "this project's pack with exact input schemas instead of compact signatures",
    "bm25-pack": "the same pack built by plain text search: no vocabulary, no graph grounding, no first-step tools",
    "oracle-pack": "a pack holding exactly the needed tools: the floor for any pack",
}
MODEL_COLUMNS = (("claude-opus-5-5", "Opus 5.5", 4), ("claude-sonnet-5-5", "Sonnet 5.5", 4), ("claude-haiku-5-5", "Haiku 5.5", 5))
BASELINES = (BM25_PLUS_GENERIC, BM25, GENERIC_ONLY)
VARIANT_LABELS = {FULL: "UnrealCLI router", BM25_PLUS_GENERIC: "BM25 plus generic tools", BM25: "BM25 alone", GENERIC_ONLY: "Generic tools alone"}
SPLIT_WORDS = {"test": "test", "fresh": "fresh", "dev": "dev"}
STRATA = (("slice", "Kind of request"), ("asset_reference", "How it names an asset"), ("writer", "Author"), ("lexical_overlap", "Words shared with the tool's text"))
MIN_GROUP = 20  # a group of requests smaller than this gets no rates in the appendix
README_BLOCKS = ("HEADLINE", "PILOT", "CATALOG", "RESULTS")
PAGE = "docs/benchmarks.md"  # where the README links to


@dataclass
class ReportInputs:
    """Everything the page and the README blocks are made from; a missing file is None."""

    catalog: dict[str, Any] | None = None
    routing_test: dict[str, Any] | None = None  # the current rules: the second scoring of the test split
    routing_fresh: dict[str, Any] | None = None  # likewise for the fresh split
    routing_dev: dict[str, Any] | None = None
    routing_test_first: dict[str, Any] | None = None  # the first scoring, with the rules frozen before any look at the split
    routing_fresh_first: dict[str, Any] | None = None
    costs: list[dict[str, Any]] = field(default_factory=list)
    agreement: dict[str, Any] | None = None
    graph_check: dict[str, Any] | None = None
    pilot_test: dict[str, Any] | None = None
    pilot_dev: dict[str, Any] | None = None
    pilot_dev_before: dict[str, Any] | None = None
    pilot_long_test: dict[str, Any] | None = None  # long sessions on the test tasks (ucli bench pilot score-sessions)
    live_long: dict[str, Any] | None = None  # live Claude Code long-horizon case study (live_long_task_ue59.json)
    name_held_out_tasks: bool = False  # name the test tasks of a pilot on the test split instead of numbering them
    sources: dict[str, str] = field(default_factory=dict)  # input name -> the path it was read from

    def untuned(self) -> list[tuple[str, dict[str, Any]]]:
        """The splits the rules were not tuned on, as the current rules score them (the second scoring), test first."""
        return [(split, result) for split, result in (("test", self.routing_test), ("fresh", self.routing_fresh)) if _has_router(result)]

    def first_scoring(self) -> list[tuple[str, dict[str, Any]]]:
        """The same splits as first scored, with the rules frozen, when those files are on hand."""
        return [(split, result) for split, result in (("test", self.routing_test_first), ("fresh", self.routing_fresh_first)) if _has_router(result)]

    def name_tasks(self) -> bool:
        """Name the tasks of the run on the test tasks: only when asked, and only for a run on the test split."""
        return self.name_held_out_tasks and pilot_report.held_out(self.pilot_test)

    def source(self, name: str, default: str) -> str:
        return (self.sources.get(name) or default).replace("\\", "/")


def _has_router(result: dict[str, Any] | None) -> bool:
    return bool(result) and FULL in ((result or {}).get("variants") or {})


def _has_arms(result: dict[str, Any] | None) -> bool:
    return bool(result) and bool(pilot_report.present_arms(result or {}))


def _has_live_long(result: dict[str, Any] | None) -> bool:
    return isinstance(result, dict) and isinstance(result.get("arms"), dict) and bool(result["arms"])


def _load(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    if not os.path.isfile(path):
        print(f"skipped: {path} not found")
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


# -- formatting ----------------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.1f}%"


def _pct0(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def _p_value(value: float) -> str:
    return "< 0.0001" if value < 0.0001 else f"= {value:.2g}"


def _points(value: float, suffix: str = "") -> str:
    """A share difference in signed percentage points, one decimal, never "-0.0"."""
    rounded = round(100 * value, 1)
    if rounded == 0:
        return f"0.0{suffix}"
    return f"{rounded:+.1f}{suffix}"


def _engine(catalog: dict[str, Any]) -> str:
    return str(catalog.get("engine_version") or (catalog.get("measured_on") or {}).get("version", "unknown"))


def _engine_short(catalog: dict[str, Any] | None) -> str:
    """"5.9" from "5.9.0-60738873+++UE5+Release-5.9"."""
    parts = _engine(catalog or {}).split("-", 1)[0].split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 and all(part.isdigit() for part in parts[:2]) else _engine(catalog or {})


# -- the paired difference ------------------------------------------------------------------------
#
# The routing results record, for the router against BM25 plus the generic tools, how many
# requests only the router got right ("gained") and how many only the baseline got right
# ("lost"). From those two counts and the number of requests the difference in share and a
# percentile bootstrap interval over requests follow exactly: resampling n requests with
# replacement, the number of one-sided requests drawn is Binomial(n, (gained + lost) / n),
# and the number of those the router won is Binomial(m, gained / (gained + lost)). Summing
# over every outcome instead of drawing at random gives the bootstrap distribution itself,
# with no simulation noise and no seed.


def _check_counts(gained: int, lost: int, n: int) -> None:
    if n < 1 or gained < 0 or lost < 0 or gained + lost > n:
        raise ValueError(f"impossible paired counts: {gained} gained and {lost} lost out of {n}")


def _log_binomial(k: int, n: int, p: float) -> float:
    """log P(X = k) for X ~ Binomial(n, p); minus infinity when it cannot happen."""
    if p <= 0.0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if k == n else -math.inf
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) + k * math.log(p) + (n - k) * math.log1p(-p)


def bootstrap_distribution(gained: int, lost: int, n: int) -> dict[int, float]:
    """P(G* - L* = k) for every k, where G* and L* count the requests only the first and only
    the second method got right in a resample of the n requests (with replacement)."""
    _check_counts(gained, lost, n)
    discordant = gained + lost
    share, won = discordant / n, (gained / discordant if discordant else 0.0)
    negligible = -60.0  # terms below e**-60 cannot move a quantile
    distribution: dict[int, float] = {}
    for drawn in range(n + 1):
        log_drawn = _log_binomial(drawn, n, share)
        if log_drawn < negligible:
            continue
        for first in range(drawn + 1):
            log_both = log_drawn + _log_binomial(first, drawn, won)
            if log_both < negligible:
                continue
            k = 2 * first - drawn
            distribution[k] = distribution.get(k, 0.0) + math.exp(log_both)
    total = sum(distribution.values())
    return {k: value / total for k, value in sorted(distribution.items())}


def _quantile(distribution: dict[int, float], p: float) -> int:
    """The smallest k with P(K <= k) >= p, for a distribution sorted by k."""
    total = 0.0
    for k, probability in distribution.items():
        total += probability
        if total >= p - 1e-12:
            return k
    return max(distribution)


def paired_difference(gained: int, lost: int, n: int, level: float = 0.95) -> dict[str, Any]:
    """The difference in share between two methods scored on the same ``n`` requests, from
    the requests only one of them got right: ``(gained - lost) / n``, with a ``level``
    percentile bootstrap interval over requests, computed exactly."""
    distribution = bootstrap_distribution(gained, lost, n)
    tail = (1.0 - level) / 2.0
    return {
        "n": n,
        "gained": gained,
        "lost": lost,
        "difference": (gained - lost) / n,
        "low": _quantile(distribution, tail) / n,
        "high": _quantile(distribution, 1.0 - tail) / n,
        "level": level,
    }


def _comparison(result: dict[str, Any], key: str) -> dict[str, Any] | None:
    comparisons = result.get("comparisons") or {}
    entry = comparisons.get(f"{FULL} vs {BM25_PLUS_GENERIC}")
    if entry is None:
        entry = next((value for name, value in comparisons.items() if name.endswith(BM25_PLUS_GENERIC)), None)
    return (entry or {}).get(key)


def versus_baseline(result: dict[str, Any], key: str) -> dict[str, Any] | None:
    """The router minus BM25 plus the generic tools on ``pack_hit`` or ``pack_complete``,
    paired by request, or None when the result does not record the counts."""
    entry = _comparison(result, key)
    variants = result.get("variants") or {}
    router = variants.get(FULL)
    if not entry or not router or entry.get("gained") is None or entry.get("lost") is None:
        return None
    out = paired_difference(int(entry["gained"]), int(entry["lost"]), int(router["n"]))
    base = variants.get(BM25_PLUS_GENERIC) or {}
    if router.get(key) is not None and base.get(key) is not None:
        # The rates are rounded to four decimals, so their difference can be off by 0.0001.
        out["consistent"] = abs(out["difference"] - (router[key] - base[key])) <= 1.5e-4
    return out


def _paired_cell(comparison: dict[str, Any] | None) -> str:
    if not comparison:
        return "-"
    return f"{_points(comparison['difference'], ' points')} ({_points(comparison['low'])} to {_points(comparison['high'])})"


def _what_it_rules_out(comparison: dict[str, Any]) -> str:
    """What a paired interval can and cannot rule out, in words."""
    low, high = 100 * comparison["low"], 100 * comparison["high"]
    if comparison["gained"] == comparison["lost"] == 0:
        return "the two packs agree on every request"
    if low > 0:
        return f"the router is ahead, by {low:.1f} to {high:.1f} points"
    if high < 0:
        return f"the baseline is ahead, by {-high:.1f} to {-low:.1f} points"
    lead = f"a router lead above {high:.1f} points" if high > 0 else "any router lead"
    deficit = f"a router deficit above {-low:.1f}" if low < 0 else "any router deficit"
    return f"the data cannot tell the two apart; they rule out {lead} and {deficit}"


def check_inputs(inputs: ReportInputs) -> list[str]:
    """Things in the result files that do not add up; printed, so they are not missed."""
    problems = []
    named = [("routing_test", inputs.routing_test), ("routing_fresh", inputs.routing_fresh), ("routing_dev", inputs.routing_dev),
             ("routing_test_first", inputs.routing_test_first), ("routing_fresh_first", inputs.routing_fresh_first)]
    for name, result in named:
        if not _has_router(result):
            continue
        for key in ("pack_hit", "pack_complete"):
            comparison = versus_baseline(result or {}, key)
            if comparison and comparison.get("consistent") is False:
                problems.append(f"{name}: the {key} counts ({comparison['gained']} gained, {comparison['lost']} lost of {comparison['n']}) do not match the difference of the rates")
    for name, result in (("pilot_test", inputs.pilot_test), ("pilot_dev", inputs.pilot_dev), ("pilot_dev_before", inputs.pilot_dev_before)):
        if result and result.get("baseline") and result.get("baseline") not in pilot_report.present_arms(result):
            problems.append(f"{name}: the baseline {result.get('baseline')!r} has no scored trial")
    if _has_live_long(inputs.live_long):
        assert inputs.live_long is not None
        base = inputs.live_long.get("baseline")
        if base and base not in (inputs.live_long.get("arms") or {}):
            problems.append(f"live_long: the baseline {base!r} is missing from arms")
    return problems


# -- figures -----------------------------------------------------------------------------------------


def _source_prefix(paths: list[str]) -> str:
    """The folder the result files were read from, as a figure's footer should cite it."""
    folders = {os.path.dirname(os.path.abspath(path)) for path in paths if path}
    if len(folders) != 1:
        return "evals/results/"
    try:
        relative = os.path.relpath(folders.pop()).replace("\\", "/")
    except ValueError:  # another drive than the working folder
        return ""
    return "" if relative == "." or relative.startswith("..") else relative.rstrip("/") + "/"


def _link(path: str, page_dir: str) -> str:
    """``path`` relative to the page's folder, with forward slashes, as the page links to it."""
    try:
        return os.path.relpath(os.path.abspath(path), page_dir).replace("\\", "/")
    except ValueError:  # another drive: no relative link exists
        return os.path.abspath(path).replace("\\", "/")


def draw_figures(inputs: ReportInputs, out_dir: str, page_path: str) -> dict[str, dict[str, Any]]:
    """Draw the figures (light theme) from exactly the data the page uses; returns them by name,
    each with the link the page puts in its ``<img>`` tag.

    ``charts.render_figures`` reads a folder of result files under their standard names, so the
    loaded results are written to a temporary folder under those names first. The run on the
    test tasks is drawn on its own, with its tasks numbered unless ``inputs.name_tasks()``."""
    from .charts import render_figures

    shared = {
        "routing_test.json": inputs.routing_test,
        "routing_fresh.json": inputs.routing_fresh,
        "pilot_dev.json": inputs.pilot_dev,
    }
    if inputs.catalog:
        name = os.path.basename(inputs.sources.get("catalog") or "")
        shared[name if fnmatch.fnmatch(name, "catalog_*.json") else "catalog_input.json"] = inputs.catalog
    prefix = _source_prefix([inputs.sources.get(key, "") for key in ("catalog", "routing_test", "routing_fresh", "pilot_dev", "pilot_test")])
    entries: list[dict[str, Any]] = []
    test_files = {"pilot_test.json": inputs.pilot_test, "pilot_long_test.json": inputs.pilot_long_test}
    groups = (("shared", shared, True, inputs.pilot_dev), ("test_tasks", test_files, inputs.name_tasks(), inputs.pilot_test))
    with tempfile.TemporaryDirectory(prefix="ucli_figures_") as staging:
        for folder, files, named, pilot in groups:
            files = {name: data for name, data in files.items() if data}
            if not files:
                continue
            os.makedirs(os.path.join(staging, folder))
            for name, data in files.items():
                with open(os.path.join(staging, folder, name), "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
            # The per-task figure sets the baseline against UnrealCLI's own first setup in the run.
            arm = next((arm for arm in pilot_report.present_arms(pilot or {}) if arm in pilot_report.CURRENT), None)
            entries += render_figures(os.path.join(staging, folder), out_dir, "light", pilot_arm=arm, pilot_task_names=named, source_prefix=prefix)
    page_dir = os.path.dirname(os.path.abspath(page_path))
    return {entry["name"]: dict(entry, link=_link(entry["path"], page_dir)) for entry in entries}


def _figure(figures: dict[str, dict[str, Any]] | None, name: str, note: str = "") -> list[str]:
    """An embedded figure with its generated alt text, and its generated caption folded under it
    (the caption repeats the table's numbers at length, so it stays out of the way until asked for).
    ``note`` is said in the fold's visible line, for what the drawn figure cannot say."""
    entry = (figures or {}).get(name)
    if not entry:
        return []
    link, alt = html.escape(entry["link"], quote=True), html.escape(" ".join(str(entry.get("alt") or "").split()), quote=True)
    caption = html.escape(" ".join(str(entry.get("caption") or "").split()), quote=False)
    summary = "About this figure" + (f" ({html.escape(note, quote=False)})" if note else "")
    return [f'<img src="{link}" alt="{alt}">', f"<details><summary>{summary}</summary>{caption}</details>", ""]


SECOND_SCORING = "second scoring, with the current rules"  # what a routing figure from the current result files shows


# -- summary -----------------------------------------------------------------------------------------


def _retrieval_point(split: str, result: dict[str, Any], lead: bool, first: dict[str, Any] | None = None) -> str:
    """One summary bullet for a split the rules were not tuned on, as the current rules score it
    (the second scoring), with the first scoring's pack hit after it when that is on hand."""
    variants = result["variants"]
    router, base = variants[FULL], variants.get(BM25_PLUS_GENERIC) or {}
    comparison = versus_baseline(result, "pack_hit")
    if split == "fresh":
        title = f"**Retrieval, second scoring, {router['n']} fresh requests the rules were not tuned on** (new authors):"
    else:
        title = (
            f"**Retrieval, second scoring, {router['n']} {SPLIT_WORDS.get(split, split)} requests the rules were not tuned on** "
            "(the rules were revised on the dev split after a first scoring whose overall results were known; both scorings are on the page):"
        )
    interval = router.get("pack_hit_ci95")
    text = f"{title} the router's pack held a correct first tool for {_pct(router['pack_hit'])}"
    text += f" (95% interval {_pct(interval[0])} to {_pct(interval[1])})" if interval else ""
    if base.get("pack_hit") is not None:
        text += f", BM25 plus the generic tools for {_pct(base['pack_hit'])}"
    text += "."
    if comparison:
        text += (
            f" Paired by request, the router is {_points(comparison['difference'], ' points')} (95% interval {_points(comparison['low'])} to "
            f"{_points(comparison['high'])}): {_what_it_rules_out(comparison).split(';')[0]}."
        )
    if lead and base.get("pack_chars_mean"):
        text += f" Its packs average {router['pack_chars_mean']:,} characters, {_pct0(router['pack_chars_mean'] / base['pack_chars_mean'])} of that baseline's"
        earlier_share = _router_share(first) if _has_router(first) else None
        text += f" ({_pct0(earlier_share)} as first scored; {_why_the_share_moved(first or {}, result)})." if earlier_share is not None else "."
    earlier = versus_baseline(first, "pack_hit") if _has_router(first) else None
    if earlier:
        text += (
            f" As first scored, with the rules frozen: {_pct((first or {})['variants'][FULL]['pack_hit'])}, paired {_points(earlier['difference'], ' points')} "
            f"({_points(earlier['low'])} to {_points(earlier['high'])})."
        )
    return text


def _catalog_point(catalog: dict[str, Any]) -> str:
    return (
        f"**Catalog:** registering all {catalog['tools']:,} tool definitions up front takes {catalog['eager_definitions_chars']:,} characters, "
        f"about {_pct0(catalog['eager_share_of_1m_context'])} of a 1M-token context (estimated)."
    )


def headline_points(inputs: ReportInputs) -> list[str]:
    """The three or four numbers to leave with: from the pilot on the test tasks when it exists, else from retrieval."""
    untuned = inputs.untuned()
    first = dict(inputs.first_scoring())
    points: list[str] = []
    live_point = _live_long_summary_point(inputs.live_long)
    if _has_arms(inputs.pilot_test):
        points += pilot_report.summary_points(inputs.pilot_test or {})
        # Long sessions come right after the single-task context number they qualify: a reader
        # who stops at that number would take the best case for the general one.
        long_point = pilot_long_report.summary_point(inputs.pilot_long_test or {})
        if long_point:
            points.insert(min(2, len(points)), long_point)
        if live_point:
            points.insert(min(3 if long_point else 2, len(points)), live_point)
        if untuned:
            split, result = untuned[0]
            points.append(_retrieval_point(split, result, lead=True, first=first.get(split)))
        return points[: 4 + int(bool(long_point)) + int(bool(live_point))]
    points += [_retrieval_point(split, result, lead=index == 0, first=first.get(split)) for index, (split, result) in enumerate(untuned)]
    if live_point:
        points.append(live_point)
    if inputs.catalog:
        points.append(_catalog_point(inputs.catalog))
    return points[: 4 + int(bool(live_point))]


def _measured_sentence(inputs: ReportInputs) -> str:
    catalog = inputs.catalog
    where = f"Unreal Engine {_engine_short(catalog)} ({catalog['toolsets']} toolsets, {catalog['tools']:,} tools)" if catalog else "Unreal Engine"
    requests = sum(result["variants"][FULL]["n"] for _split, result in inputs.untuned())
    retrieval = f"whether the router's pack holds the right tools on {requests} requests the rules were not tuned on (second scoring), scored against labels" if requests else ""
    if _has_arms(inputs.pilot_test):
        pilot = inputs.pilot_test or {}
        which = "held-out editor tasks" if pilot_report.held_out(pilot) else "editor tasks"
        doing = (
            f"{pilot_report.model_name(pilot)} agents doing {len(pilot_report.task_ids(pilot))} {which} end to end "
            f"under {len(pilot_report.present_arms(pilot))} setups"
        )
        return f"**What was measured,** on {where}: {doing}" + (f", and {retrieval}." if retrieval else ".")
    parts = [part for part in (retrieval, "what the catalog costs in a model's context" if catalog else "") if part]
    text = f"**What was measured,** on {where}: " + (", and ".join(parts) if parts else "nothing yet") + ". "
    text += "The end-to-end pilot on the test tasks has not been run yet" + (", so the numbers below are about retrieval." if requests else ".")
    dev = [result for result in (inputs.pilot_dev, inputs.pilot_dev_before) if _has_arms(result)]
    if len(dev) == 1:
        text += f" The one end-to-end run so far used {len(pilot_report.task_ids(dev[0]))} dev tasks; it is under [End to end](#end-to-end)."
    elif dev:
        text += f" The end-to-end runs so far used {len(pilot_report.task_ids(dev[0]))} dev tasks; they are under [End to end](#end-to-end)."
    return text


def summary_lines(inputs: ReportInputs) -> list[str]:
    points = headline_points(inputs)
    return [_measured_sentence(inputs), ""] + [f"- {point}" for point in points] + ([""] if points else [])


# -- end to end ------------------------------------------------------------------------------------


def _pilot_harness() -> tuple[tuple[str, ...], int]:
    """The validation controls and the page size of long tool results, from the harness's code."""
    try:
        from .pilot import CONTROLS, PAGE_CHARS
    except ImportError:  # pragma: no cover - the harness is part of the package
        return (), 0
    return tuple(CONTROLS), int(PAGE_CHARS)


def _test_tasks_pilot(result: dict[str, Any], figures: dict[str, dict[str, Any]], name_tasks: bool = False) -> list[str]:
    """The run on the test tasks: per setup, against the baseline, before and after the fixes,
    what the agents called, and per task (numbered unless ``name_tasks``)."""
    lines = [pilot_report.run_line(result), ""]
    lines += pilot_report.arms_table(result) + [""]
    lines += _figure(figures, "pilot_test_arms") + _figure(figures, "pilot_test_context")
    paired = pilot_report.paired_table(result)
    if paired:
        lines += [_paired_lead(result), ""] + paired + ["", pilot_report.paired_reading(result), ""] + _figure(figures, "pilot_test_paired")
    lines += pilot_report.before_and_after(result)
    discovery = pilot_report.discovery_table(result)
    if discovery:
        lines += [
            "What the agents called, mean per trial. `list_toolsets`, `describe_toolsets` and `describe_tools` are the engine's discovery tools; "
            "`more` asks for the next page of a long result and is not counted as a tool call.",
            "",
        ]
        lines += discovery + [""]
    first = pilot_report.first_call_sentence(result)
    if first:
        lines += [first, ""]
    reading = pilot_report.reading_table(result)
    if reading:
        lines += [
            "What reached the agents, in mean characters of tool results per trial, by what replied. A long result reaches an agent in pages, "
            "and only the pages it asked for are counted; the last column is what the tools returned in full.",
            "",
        ]
        lines += reading + ["", pilot_report.reading_sentence(result), ""]
        budget = pilot_report.budget_sentence(result)
        if budget:
            lines += [budget, ""]
    if name_tasks:
        lines += ["Per task: pass or FAIL, with the trial's tool calls in parentheses.", ""] + pilot_report.tasks_table(result, name_tasks=True) + [""]
    elif len(pilot_report.task_ids(result)) <= pilot_report.STRIP_MAX_TASKS:
        lines += [pilot_report.strip_legend(result), ""] + pilot_report.tasks_strip(result) + [""]
    else:
        lines += ["Per task: pass or FAIL, with the trial's tool calls in parentheses. The tasks are numbered in the order of their ids.", ""]
        lines += pilot_report.tasks_table(result, name_tasks=False) + [""]
    failures = pilot_report.failure_notes(result, name_tasks=name_tasks)
    if failures:
        lines += ["Trials that did not pass:", ""] + failures + [""]
    if name_tasks:
        lines += ["Tokens each task added under each setup:", ""] + pilot_report.tokens_table(result, name_tasks=True) + [""]
    lines += _figure(figures, "pilot_test_tasks")
    return lines


def _old_plugin_sentence(result: dict[str, Any]) -> str:
    ours = [f"`{arm}`" for arm in pilot_report.present_arms(result) if arm in pilot_report.OURS]
    return f"In this run, UnrealCLI's setups ({pilot_report.join_names(ours)}) ran its code as it was before the fixes." if ours else ""


def _paired_lead(result: dict[str, Any]) -> str:
    baseline = pilot_report.label(str(result.get("baseline")))
    return (
        f"Each setup against {baseline}, paired by task. A cell is the mean change per task as a share of {baseline}'s mean, with a 95% "
        f"bootstrap interval over the {len(pilot_report.task_ids(result))} tasks; Passed is in percentage points."
    )


def _single_dev_run(result: dict[str, Any], figures: dict[str, dict[str, Any]], with_figures: bool) -> list[str]:
    lines = [pilot_report.run_line(result, "dev tasks"), ""] + pilot_report.arms_table(result) + [""]
    paired = pilot_report.paired_table(result)
    if paired:
        lines += [_paired_lead(result), ""] + paired + ["", pilot_report.paired_reading(result), ""]
    if with_figures:
        lines += _figure(figures, "pilot_dev_arms") + _figure(figures, "pilot_dev_paired")
    return lines


def _dev_pilot(inputs: ReportInputs, figures: dict[str, dict[str, Any]]) -> list[str]:
    before = inputs.pilot_dev_before if _has_arms(inputs.pilot_dev_before) else None
    after = inputs.pilot_dev if _has_arms(inputs.pilot_dev) else None
    after_path = inputs.source("pilot_dev", "evals/results/pilot_dev.json")
    if before and after:
        unchanged = [pilot_report.label(arm) for arm in pilot_report.NO_UNREALCLI if arm in pilot_report.present_arms(before) and arm in pilot_report.present_arms(after)]
        lines = ["### Dev tasks, before and after the fixes", ""]
        lines += [f"- Before: {pilot_report.run_line(before, 'dev tasks')} {_old_plugin_sentence(before)}".rstrip(), f"- After: {pilot_report.run_line(after, 'dev tasks')}", ""]
        lines += ["Each cell is the run before the fixes, then the run after them; means per trial.", ""]
        lines += pilot_report.before_after_table(before, after) + [""]
        if unchanged:
            lines += [f"{pilot_report.join_names(unchanged)} {'does' if len(unchanged) == 1 else 'do'} not use UnrealCLI, so {'its row shows' if len(unchanged) == 1 else 'their rows show'} how much a rerun alone moves the numbers.", ""]
        if pilot_report.paired_arms(after):
            baseline = pilot_report.label(str(after.get("baseline")))
            parts = pilot_report.clear_differences(after)
            lines += [
                (f"After the fixes, paired by task against {baseline}, these differences have a 95% bootstrap interval that excludes zero: {'; '.join(parts)}."
                 if parts else f"After the fixes, no difference from {baseline}, paired by task, has a 95% bootstrap interval that excludes zero."),
                "",
            ]
        lines += _figure(figures, "pilot_dev_arms") + _figure(figures, "pilot_dev_paired")
        return lines
    if before:
        lines = ["### Dev tasks, before the fixes", ""]
        lines += [f"{_old_plugin_sentence(before)} There is no run after the fixes yet (`{after_path}`).".lstrip(), ""]
        return lines + _single_dev_run(before, figures, with_figures=False)
    if after:
        lines = ["### Dev tasks", "", "There is no run from before the fixes to compare with.", ""]
        return lines + _single_dev_run(after, figures, with_figures=True)
    return ["### Dev tasks", "", f"No run on dev tasks has been scored yet (`{after_path}`).", ""]


def _heading_anchor(title: str) -> str:
    """GitHub-style Markdown anchor for a heading."""
    cleaned = "".join(ch.lower() if ch.isalnum() or ch in (" ", "-") else "" for ch in title)
    return "-".join(cleaned.split())


def _live_long_arms(result: dict[str, Any]) -> list[str]:
    arms = result.get("arms") or {}
    order = list(result.get("arms_order") or arms)
    return [arm for arm in order if isinstance(arms.get(arm), dict)]


def _live_long_label(result: dict[str, Any], arm: str, *, bold_ours: bool = True) -> str:
    arms = result.get("arms") or {}
    baseline = str(result.get("baseline") or "")
    text = str((arms.get(arm) or {}).get("label") or arm)
    return f"**{text}**" if bold_ours and arm != baseline else text


def _live_long_rel(result: dict[str, Any], arm: str, rel_key: str, arm_val: float, base_val: float) -> float | None:
    entry = ((result.get("vs_stock") or {}).get(arm)) or {}
    if rel_key in entry and entry[rel_key] is not None:
        return float(entry[rel_key])
    if base_val:
        return (arm_val - base_val) / base_val
    return None


def _live_long_pct_change(rel: float | None) -> str:
    return "-" if rel is None else pilot_report._signed(100 * rel, 0, "%")


def _live_long_heading(result: dict[str, Any]) -> str:
    client_name = str((result.get("client") or {}).get("name") or "Claude Code")
    return f"Live {client_name} long-task case study"


def _live_long_summary_core(result: dict[str, Any], *, include_no_interval: bool = False) -> tuple[str, str, str]:
    """Return ``(title_prefix, summary_body, anchor)`` for the live long-task case study."""
    arms_order = _live_long_arms(result)
    arms = result["arms"]
    baseline = str(result.get("baseline") or arms_order[0])
    client = result.get("client") or {}
    client_name = str(client.get("name") or "Claude Code")
    subsystems = list(result.get("subsystems") or [])
    n_runs = int(result.get("n_runs") or 1)
    engine_ver = str(result.get("engine_version") or "")
    checks_total = int(result.get("checks_total") or 0)
    invocation = str(client.get("invocation") or "")
    pure_mcp = ", pure MCP" if '--tools ""' in invocation else ""

    scope_parts = []
    if subsystems:
        scope_parts.append(f"{len(subsystems)}-subsystem task")
    scope_parts.append(f"N = {n_runs} per setup")
    if engine_ver:
        scope_parts.append(f"UE `{engine_ver}`")
    if pure_mcp:
        scope_parts.append("pure MCP")
    if include_no_interval:
        scope_parts.append("no statistical interval")
    title = f"**Live {client_name} case study** ({', '.join(scope_parts)}):"

    all_passed = bool(arms_order) and all((arms[arm].get("grade") or {}).get("passed_all") for arm in arms_order)
    if all_passed and checks_total:
        grade_text = f"all {len(arms_order)} setups passed {checks_total}/{checks_total} checks"
    else:
        grade_text = "; ".join(
            f"{_live_long_label(result, arm, bold_ours=False)} "
            f"{int((arms[arm].get('grade') or {}).get('checks_passed') or 0)}/"
            f"{int((arms[arm].get('grade') or {}).get('checks_total') or checks_total)}"
            for arm in arms_order
        )

    anchor = _heading_anchor(_live_long_heading(result))
    if baseline not in arms:
        return title, grade_text, anchor

    base_arm = arms[baseline]
    base_label = _live_long_label(result, baseline, bold_ours=False)
    base_cost = float((base_arm.get("cost_usd") or {}).get("claude_reported_usd") or 0.0)
    base_ctx = float((base_arm.get("tokens") or {}).get("task_context_added_tokens") or 0.0)
    base_wall = float((base_arm.get("timing") or {}).get("wall_seconds") or 0.0)

    def arm_metrics(arm: str, *, with_dollars: bool) -> str:
        data = arms[arm]
        ctx_rel = _live_long_rel(result, arm, "task_context_added_tokens_rel", float((data.get("tokens") or {}).get("task_context_added_tokens") or 0.0), base_ctx)
        cost_val = float((data.get("cost_usd") or {}).get("claude_reported_usd") or 0.0)
        cost_rel = _live_long_rel(result, arm, "cost_reported_rel", cost_val, base_cost)
        wall_rel = _live_long_rel(result, arm, "wall_seconds_rel", float((data.get("timing") or {}).get("wall_seconds") or 0.0), base_wall)
        cost_str = f"{_live_long_pct_change(cost_rel)} cost"
        if with_dollars and base_cost:
            cost_str += f" ({pilot_report._usd(base_cost)} -> {pilot_report._usd(cost_val)})"
        return f"{_live_long_pct_change(ctx_rel)} context added, {cost_str}, {_live_long_pct_change(wall_rel)} wall time"

    non_base = [arm for arm in arms_order if arm != baseline]
    if not non_base:
        return title, grade_text, anchor

    primary = "gateway_hook" if "gateway_hook" in non_base else non_base[-1]
    others = [arm for arm in non_base if arm != primary]
    primary_label = (
        f"default `ucli setup` ({_live_long_label(result, primary, bold_ours=False)})"
        if primary == "gateway_hook"
        else _live_long_label(result, primary, bold_ours=False)
    )
    body = f"{grade_text}; {primary_label} vs {base_label}: {arm_metrics(primary, with_dollars=True)}"
    if others:
        other_text = "; ".join(f"{_live_long_label(result, arm, bold_ours=False)}: {arm_metrics(arm, with_dollars=False)}" for arm in others)
        body += f" ({other_text})"
    return title, body, anchor


def _live_long_summary_point(result: dict[str, Any] | None) -> str:
    if not _has_live_long(result):
        return ""
    assert result is not None
    title, body, anchor = _live_long_summary_core(result, include_no_interval=True)
    return f"{title} {body}; see [{_live_long_heading(result)}](#{anchor})."


def live_long_section(
    result: dict[str, Any] | None,
    *,
    catalog: dict[str, Any] | None = None,
    pilot_test: dict[str, Any] | None = None,
    source: str = "",
) -> list[str]:
    """The live Claude Code long-horizon case study subsection under End to end; empty when absent."""
    if not _has_live_long(result):
        return []
    assert result is not None
    arms_order = _live_long_arms(result)
    arms = result["arms"]
    baseline = str(result.get("baseline") or arms_order[0])
    client = result.get("client") or {}
    client_name = str(client.get("name") or "Claude Code")
    client_ver = str(client.get("version") or "")
    invocation = str(client.get("invocation") or "")
    cat = result.get("catalog") or {}
    controls = result.get("controls") or {}
    subsystems = list(result.get("subsystems") or [])
    n_runs = int(result.get("n_runs") or 1)
    checks_total = int(result.get("checks_total") or 0)
    engine_ver = str(result.get("engine_version") or "unknown")
    model_id = str(result.get("model") or "")
    model_label = pilot_report.model_name(result)
    effort = str(result.get("effort") or "")
    task_path = str(result.get("task_path") or "").rstrip("/")
    task_id = str(result.get("task_id") or "")
    benchmark_name = str(result.get("benchmark") or task_id)
    floor_tokens = int(result.get("shared_start_floor_tokens") or 0)
    price_source = str(result.get("price_source") or "")

    cat_clause = ""
    if cat.get("indexed_toolsets") and cat.get("indexed_tools"):
        stock_part = (
            f"{cat['stock_toolsets']} stock toolsets / {cat['stock_tools']:,} tools; "
            if cat.get("stock_toolsets") and cat.get("stock_tools")
            else ""
        )
        cat_clause = f" ({stock_part}{cat['indexed_toolsets']} toolsets / {cat['indexed_tools']:,} tools indexed)"
    mode_bits = [f"{model_label}" + (f" (`{model_id}`)" if model_id else "")]
    if effort:
        mode_bits.append(f"`--effort {effort}`")
    if '--tools ""' in invocation:
        mode_bits.append('pure MCP (`--tools ""`)')
    controls_clause = ""
    noop, ref = controls.get("noop") or {}, controls.get("reference") or {}
    if noop.get("checks_total") and ref.get("checks_total"):
        controls_clause = (
            f" validated at {int(noop.get('checks_passed') or 0)}/{int(noop['checks_total'])} (noop) "
            f"and {int(ref.get('checks_passed') or 0)}/{int(ref['checks_total'])} (reference)"
        )
    task_ref = f" (`{task_path}/`)" if task_path else (f" (`{task_id}`)" if task_id else "")
    sub_clause = f" spanning {len(subsystems)} subsystems and" if subsystems else ""

    lines = [
        f"### {_live_long_heading(result)}",
        "",
        f"The multi-task pilots above drove editors through a command-line lane client and ran the gateway and prompt hook separately. "
        f"This case study runs live {client_name}" + (f" `{client_ver}`" if client_ver else "")
        + f" directly against a headless Unreal Engine `{engine_ver}` editor over native MCP{cat_clause}, comparing Unreal's HTTP tool search "
        f"against the stdio gateway (`ucli mcp`) and the default `ucli setup` stack (`ucli mcp` plus the exec-form `UserPromptSubmit` hook `ucli hook`). "
        f"Model: {', '.join(mode_bits)}. "
        f"Task: {benchmark_name}{task_ref},{sub_clause} graded by a {checks_total}-check headless reload script{controls_clause}, "
        f"with `N = {n_runs}` run per setup." + (f" The result file is `{source}`." if source else ""),
        "",
    ]

    def fmt_cell(arm: str, text: str, rel_key: str, arm_val: float, base_val: float) -> str:
        if arm == baseline or baseline not in arms:
            return text
        rel = _live_long_rel(result, arm, rel_key, arm_val, base_val)
        return f"{text} ({_live_long_pct_change(rel)})"

    def arm_num(arm: str, section: str, key: str) -> float:
        return float(((arms[arm].get(section) or {}).get(key)) or 0.0)

    def arm_int(arm: str, section: str, key: str) -> int:
        return int(((arms[arm].get(section) or {}).get(key)) or 0)

    lines += [
        "| Metric | " + " | ".join(_live_long_label(result, arm) for arm in arms_order) + " |",
        "|---|" + "---:|" * len(arms_order),
    ]

    grade_cells = []
    for arm in arms_order:
        grade = arms[arm].get("grade") or {}
        cell = f"{int(grade.get('checks_passed') or 0)}/{int(grade.get('checks_total') or checks_total)}"
        delta = ((result.get("vs_stock") or {}).get(arm) or {}).get("checks_delta")
        if arm != baseline and delta:
            cell += f" ({int(delta):+d})"
        grade_cells.append(cell)
    lines.append("| Grade (checks passed) | " + " | ".join(grade_cells) + " |")

    metric_rows = [
        ("Wall time", "timing", "wall_seconds", "wall_seconds_rel", lambda v: f"{pilot_report._one(v)} s"),
        ("API turns", "turns", "api_turns", "api_turns_rel", lambda v: f"{int(v):,}"),
    ]
    for label_text, sec, key, rel_key, formatter in metric_rows:
        base_val = arm_num(baseline, sec, key) if baseline in arms else 0.0
        cells = [fmt_cell(arm, formatter(arm_num(arm, sec, key)), rel_key, arm_num(arm, sec, key), base_val) for arm in arms_order]
        lines.append(f"| {label_text} | " + " | ".join(cells) + " |")

    base_calls = arm_num(baseline, "tool_calls", "total") if baseline in arms else 0.0
    call_cells = []
    for arm in arms_order:
        total_calls = arm_int(arm, "tool_calls", "total")
        errs = arm_int(arm, "tool_calls", "errors")
        if arm == baseline or baseline not in arms:
            call_cells.append(f"{total_calls:,} ({errs:,})")
        else:
            rel = _live_long_rel(result, arm, "tool_calls_rel", float(total_calls), base_calls)
            call_cells.append(f"{total_calls:,} ({errs:,}; {_live_long_pct_change(rel)})")
    lines.append("| MCP calls (errors) | " + " | ".join(call_cells) + " |")

    more_rows = [
        ("Discovery chars", "result_chars", "total_discovery_chars", "total_discovery_chars_rel", lambda v: f"{int(v):,}"),
        ("Total result chars", "result_chars", "total_result_chars", "total_result_chars_rel", lambda v: f"{int(v):,}"),
        ("Peak prompt tokens", "tokens", "peak_prompt_tokens", "peak_prompt_tokens_rel", lambda v: f"{int(v):,}"),
        ("Context added (tokens)", "tokens", "task_context_added_tokens", "task_context_added_tokens_rel", lambda v: f"{int(v):,}"),
        ("Total processed prompt tokens", "tokens", "prompt_tokens_processed", "prompt_tokens_processed_rel", lambda v: f"{int(v):,}"),
        ("Output tokens", "tokens", "output_tokens", "output_tokens_rel", lambda v: f"{int(v):,}"),
        ("Claude reported cost (1h cache)", "cost_usd", "claude_reported_usd", "cost_reported_rel", pilot_report._usd),
        ("List-price cost (5m cache)", "cost_usd", "list_price_5m_cache_usd", "cost_5m_list_rel", pilot_report._usd),
    ]
    for label_text, sec, key, rel_key, formatter in more_rows:
        base_val = arm_num(baseline, sec, key) if baseline in arms else 0.0
        cells = [fmt_cell(arm, formatter(arm_num(arm, sec, key)), rel_key, arm_num(arm, sec, key), base_val) for arm in arms_order]
        lines.append(f"| {label_text} | " + " | ".join(cells) + " |")

    upfront_bits = [
        f"{_live_long_label(result, arm, bold_ours=False)} +{arm_int(arm, 'tokens', 'setup_upfront_tokens'):,}"
        for arm in arms_order
        if arm != baseline and arm_int(arm, "tokens", "setup_upfront_tokens")
    ]
    upfront_clause = f" ({'; '.join(upfront_bits)} up-front tokens)" if upfront_bits else ""
    price_clause = f" List-price cost uses {price_source} (five-minute cache writes, matching the pilot tables above)." if price_source else ""
    lines += [
        "",
        f"Context added is each setup's last prompt minus the run's shared starting floor ({floor_tokens:,} tokens), "
        f"so setup overhead counts against each arm{upfront_clause}.{price_clause}",
        "",
        "**MCP tool calls and live prompt hook.** Breakdown of MCP calls and discovery reply characters by setup:",
        "",
        "| Setup | `list_toolsets` | `describe_toolsets` | `describe_tools` | `route` | `find_tools` | `call_tool` (Python / native) | Engine discovery chars | UnrealCLI discovery chars | Discovery share |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in arms_order:
        tc = arms[arm].get("tool_calls") or {}
        by = tc.get("by_mcp_tool") or {}
        rc = arms[arm].get("result_chars") or {}
        py_calls = int(tc.get("call_tool_python_calls") or 0)
        native_calls = int(tc.get("call_tool_native_calls") or 0)
        lines.append(
            f"| {_live_long_label(result, arm)} | {int(by.get('list_toolsets') or 0)} | {int(by.get('describe_toolsets') or 0)} | "
            f"{int(by.get('describe_tools') or 0)} | {int(by.get('route') or 0)} | {int(by.get('find_tools') or 0)} | "
            f"{int(by.get('call_tool') or 0)} ({py_calls} / {native_calls}) | {int(rc.get('engine_discovery_chars') or 0):,} | "
            f"{int(rc.get('ucli_discovery_chars') or 0):,} | {_pct(rc.get('discovery_share'))} |"
        )

    hook_notes = []
    for arm in arms_order:
        hook = arms[arm].get("hook") or {}
        if not hook.get("fired"):
            continue
        by = (arms[arm].get("tool_calls") or {}).get("by_mcp_tool") or {}
        elapsed = hook.get("elapsed_ms")
        elapsed_text = f" in {float(elapsed):.0f} ms" if elapsed is not None else ""
        route_count = int(by.get("route") or 0)
        list_count = int(by.get("list_toolsets") or 0)
        route_note = (
            f"; with that pack already in the prompt, the agent made {route_count} `route` calls and {list_count} `list_toolsets` calls"
            if route_count == 0
            else f"; the agent still made {route_count} `route` call{'' if route_count == 1 else 's'} and {list_count} `list_toolsets` calls"
        )
        hook_notes.append(
            f"Live `UserPromptSubmit` hook (`UCLI_HOOK_LOG`) under {_live_long_label(result, arm, bold_ours=False)}: "
            f"fired once (exit `{hook.get('exit_code')}`, `{hook.get('outcome')}`){elapsed_text}, injecting "
            f"{int(hook.get('additional_context_chars') or 0):,} characters of `additionalContext` "
            f"({int(hook.get('stdout_chars') or 0):,} stdout characters) covering {int(hook.get('tools_injected') or 0)} tools "
            f"({int(hook.get('new_tools_injected') or 0)} new){route_note}."
        )
    cuts = sum(int((arms[arm].get("result_chars") or {}).get("gateway_budget_cuts") or 0) for arm in arms_order)
    drops = sum(int((arms[arm].get("turns") or {}).get("context_drops") or 0) for arm in arms_order)
    if hook_notes:
        lines += ["", " ".join(hook_notes) + f" Gateway result budget cuts: {cuts}; context drops across all setups: {drops}."]
    else:
        lines += ["", f"Gateway result budget cuts: {cuts}; context drops across all setups: {drops}."]

    # Explicit, honest limits of this case study.
    error_bits = [f"{_live_long_label(result, arm, bold_ours=False)} hit {arm_int(arm, 'tool_calls', 'errors')} tool errors" for arm in arms_order]
    cat_diff = ""
    if catalog and _engine(catalog) != engine_ver:
        cat_diff = f", whereas the catalog and pilot runs above used Unreal Engine `{_engine(catalog)}` ({catalog['toolsets']} toolsets / {catalog['tools']:,} tools)"
    pilot_floor = pilot_report.smallest_first_request([pilot_test]) if _has_arms(pilot_test) else 0
    pilot_floor_clause = f" vs {pilot_floor:,} tokens in the multi-task pilot" if pilot_floor else ""
    assets_clause = (
        f" ({int(cat['assets']):,} assets, {int(cat['level_actors']):,} level actors)"
        if cat.get("assets") and cat.get("level_actors")
        else ""
    )
    effort_clause = f" at {effort} effort" if effort else ""

    lines += [
        "",
        "**Limits of this case study**",
        "",
        f"- **Single run per setup (`N = {n_runs}`).** There is no statistical interval. Multi-step agent trajectories are stochastic, "
        f"and debugging retries contributed to the turn and call-count differences ({'; '.join(error_bits)}). "
        "Treat this as a concrete live-client case study, not a replacement for the multi-task intervals above.",
        f"- **Newer engine build and larger catalog.** Measured on Unreal Engine `{engine_ver}`{cat_clause}{cat_diff}. "
        "Absolute payload sizes are therefore not directly comparable across builds.",
        f'- **Pure MCP (`--tools ""`) and smaller starting prefix.** {client_name} ran with built-in coding tools disabled so only the MCP server\'s tools were exposed. '
        f"That leaves a much smaller shared starting prefix ({floor_tokens:,} tokens here{pilot_floor_clause}), which makes relative context and cost reductions larger "
        "than in a full coding session carrying built-in tools, repo instructions, and other context.",
        f"- **Single AI-written task, one model, one small project.** `{task_id}` is a single AI-written task on the sandbox project{assets_clause}, "
        f"run with {model_label}{effort_clause}. It verifies live stdio gateway and exec-form `UserPromptSubmit` hook wiring in {client_name}"
        + (f" `{client_ver}`" if client_ver else "")
        + ", not generalization across projects, models, or other MCP clients.",
    ]

    prov = result.get("provenance") or {}
    if prov.get("ucli_version"):
        prov_bits = [f"ucli {prov['ucli_version']}"]
        if prov.get("lexicon_version") is not None:
            prov_bits.append(f"vocabulary version {prov['lexicon_version']}" + (f" (sha256 `{prov['lexicon_sha256_16']}`)" if prov.get("lexicon_sha256_16") else ""))
        if prov.get("git_commit"):
            prov_bits.append(f"commit `{prov['git_commit']}`")
        lines += ["", f"Provenance: {', '.join(prov_bits)}."]

    lines.append("")
    return lines


def end_to_end_section(inputs: ReportInputs, figures: dict[str, dict[str, Any]] | None = None) -> list[str]:
    figures = figures or {}
    test_name = pilot_report.task_noun(inputs.pilot_test) if pilot_report.held_out(inputs.pilot_test) else "test tasks"
    named = ((test_name, inputs.pilot_test), ("dev tasks before the fixes", inputs.pilot_dev_before), ("dev tasks after the fixes", inputs.pilot_dev))
    runs = [(name, result or {}) for name, result in named if _has_arms(result)]
    test_path = inputs.source("pilot_test", "evals/results/pilot_test.json")
    lines = ["## End to end", ""]
    if not runs:
        if _has_live_long(inputs.live_long):
            lines += [f"No multi-task pilot run has been scored yet (`{test_path}` and the dev runs are missing).", ""]
            lines += live_long_section(
                inputs.live_long,
                catalog=inputs.catalog,
                pilot_test=inputs.pilot_test,
                source=inputs.source("live_long", DEFAULT_PILOT_FILES["live_long"]),
            )
            return lines
        return lines + [f"No end-to-end run has been scored yet (`{test_path}` and the dev runs are missing).", ""]
    arms: list[str] = []
    for _name, result in runs:
        arms += [arm for arm in pilot_report.present_arms(result) if arm not in arms]
    lines += [
        "Agents did editor tasks in fresh headless editors under several setups. A check script inside the editor graded each task, and the token "
        "counts are the API's own. [Method](#method) says how it was run and what it cannot show. The setups:",
        "",
    ]
    lines += pilot_report.setups_list(arms, [result for result in (inputs.pilot_test, inputs.pilot_dev, inputs.pilot_dev_before) if result]) + ["", f"### {test_name[0].upper()}{test_name[1:]}", ""]
    if _has_arms(inputs.pilot_test):
        lines += _test_tasks_pilot(inputs.pilot_test or {}, figures, name_tasks=inputs.name_tasks())
    else:
        lines += [f"Not run yet: there is no scored run on the test tasks (`{test_path}`).", ""]
    lines += pilot_long_report.section(
        inputs.pilot_long_test,
        inputs.pilot_test,
        figure=_figure(figures, "pilot_long_context"),
        source=inputs.source("pilot_long_test", DEFAULT_PILOT_FILES["pilot_long_test"]),
    )
    lines += live_long_section(
        inputs.live_long,
        catalog=inputs.catalog,
        pilot_test=inputs.pilot_test,
        source=inputs.source("live_long", DEFAULT_PILOT_FILES["live_long"]),
    )
    lines += _dev_pilot(inputs, figures)
    controls, page_chars = _pilot_harness()
    lines += pilot_report.method_lines(
        runs,
        controls=controls,
        page_chars=page_chars,
        project_assets=int((inputs.catalog or {}).get("project_assets") or 0),
        tuned_on_dev=_has_arms(inputs.pilot_dev) or _has_arms(inputs.pilot_dev_before),
        long_sessions=pilot_long_report.method_note(inputs.pilot_long_test),
    )
    return lines


# -- retrieval --------------------------------------------------------------------------------------


def retrieval_table(splits: list[tuple[str, dict[str, Any]]], compact: bool = False) -> list[str]:
    """One table for every split given: pack hit, pack complete and pack size for the router and
    its baselines, with the router's paired difference from BM25 plus the generic tools. A
    ``compact`` table keeps only the router, that baseline and the paired difference."""
    splits = [(split, result) for split, result in splits if _has_router(result)]
    if not splits:
        return []
    names = VARIANT_LABELS
    shown = (FULL, BM25_PLUS_GENERIC) if compact else (FULL, BM25_PLUS_GENERIC, BM25, GENERIC_ONLY)
    paired_column = "Router minus that baseline, paired (95% interval)"
    columns = [names[FULL], names[BM25_PLUS_GENERIC], paired_column] + [names[variant] for variant in shown[2:]]
    lines = ["| | " + " | ".join(columns) + " |", "|---|" + "---:|" * len(columns)]

    def rate(result: dict[str, Any], variant: str, key: str) -> str:
        return _pct((result["variants"].get(variant) or {}).get(key))

    def size(result: dict[str, Any], variant: str) -> str:
        # The result file stores the mean tool count to two decimals: print it as stored, not rounded again.
        row = result["variants"].get(variant)
        return f"{row['pack_chars_mean']:,} / {row['pack_tools_mean']:.2f}" if row else "-"

    for key, name in (("pack_hit", "Pack hit"), ("pack_complete", "Pack complete")):
        for split, result in splits:
            cells = [rate(result, FULL, key), rate(result, BM25_PLUS_GENERIC, key), _paired_cell(versus_baseline(result, key))]
            cells += [rate(result, variant, key) for variant in shown[2:]]
            lines.append(f"| {name}, {split} ({result['variants'][FULL]['n']} requests) | " + " | ".join(cells) + " |")
    if not compact:
        for split, result in splits:
            lines.append(f"| Mean pack, {split}: characters / tools | {size(result, FULL)} | {size(result, BM25_PLUS_GENERIC)} | | {size(result, BM25)} | {size(result, GENERIC_ONLY)} |")
    return lines


def _second_scoring_note(inputs: ReportInputs) -> str:
    """What the main retrieval table is: the current rules' second scoring of these splits."""
    if not inputs.first_scoring():
        return "These are the current rules' numbers: the second scoring of these splits. The first scoring is not on file."
    return (
        "These are the current rules' numbers: the second scoring of these splits. The rules and the vocabulary were changed after the first "
        "scoring, tuned on the dev split only, and the first scoring's aggregate results were known when they were changed."
    )


def _first_scoring_lines(inputs: ReportInputs) -> list[str]:
    """The first scoring, with the rules frozen, built like the main table; nothing when its files are not on hand."""
    first = inputs.first_scoring()
    if not first:
        return []
    lines = ["**As first scored, with the rules frozen**", ""] + retrieval_table(first, compact=True) + [""]
    readings = []
    for split, result in first:
        for key, name in (("pack_hit", "pack hit"), ("pack_complete", "pack complete")):
            comparison = versus_baseline(result, key)
            if comparison:
                readings.append((f"{name} on {split}", comparison))
    if readings and all(comparison["low"] <= 0 <= comparison["high"] for _name, comparison in readings):
        lines += ["As first scored, every paired interval includes zero: the data cannot tell the router from that baseline on either measure.", ""]
    elif readings:
        lines += ["As first scored, paired by request: " + "; ".join(f"{name}, {_what_it_rules_out(comparison).split(';')[0]}" for name, comparison in readings) + ".", ""]
    return lines + _baseline_in_both_scorings(first, inputs.untuned())


def _paired_bullets(splits: list[tuple[str, dict[str, Any]]]) -> list[str]:
    lines = []
    for split, result in splits:
        for key, name, what in (("pack_hit", "Pack hit", "a correct first tool"), ("pack_complete", "Pack complete", "everything the task needs")):
            comparison = versus_baseline(result, key)
            if comparison:
                lines.append(
                    f"- {name}, {split}: only the router's pack held {what} for {comparison['gained']} requests, only the baseline's for "
                    f"{comparison['lost']}. That is {_paired_cell(comparison)}: {_what_it_rules_out(comparison)}."
                )
    return lines


BASELINE_DEFINITION = "BM25 text search plus the generic tools the vocabulary file names outright"  # bench/routing.py: generic_tools()


def _generic_count(splits: list[tuple[str, dict[str, Any]]]) -> int | None:
    """How many generic tools the baseline added in these result files, when they record it and agree."""
    counts = {int((result.get("generic_tools") or {})["count"]) for _split, result in splits if (result.get("generic_tools") or {}).get("count") is not None}
    return counts.pop() if len(counts) == 1 else None


def _router_share(result: dict[str, Any] | None) -> float | None:
    """The router's mean pack as a share of the baseline's, in characters; None when either is missing."""
    variants = (result or {}).get("variants") or {}
    router, base = variants.get(FULL) or {}, variants.get(BM25_PLUS_GENERIC) or {}
    if not router.get("pack_chars_mean") or not base.get("pack_chars_mean"):
        return None
    return router["pack_chars_mean"] / base["pack_chars_mean"]


BASELINE_BUILT_FROM = "the baseline is built from the router's own text search and vocabulary"  # bench/routing.py: variants(), generic_tools()


def _why_the_share_moved(first: dict[str, Any], second: dict[str, Any]) -> str:
    """Why the router's share of the baseline's pack differs between the two scorings, in one
    clause: which way each pack moved, read from the two files, and why the baseline moved at
    all. Its text-search half is the router with every other part switched off and its generic
    tools are the ones the vocabulary names, so it changed when the rules were revised."""

    def moved(key: str) -> str | None:
        before = ((first.get("variants") or {}).get(key) or {}).get("pack_chars_mean")
        after = ((second.get("variants") or {}).get(key) or {}).get("pack_chars_mean")
        if not before or not after or before == after:
            return None
        return "smaller" if after < before else "larger"

    router, base = moved(FULL), moved(BM25_PLUS_GENERIC)
    if router and base:
        packs = f"both the router's packs and the baseline's got {router}" if router == base else f"the router's packs got {router} and the baseline's {base}"
        return f"since then {packs}: {BASELINE_BUILT_FROM}, and both were revised between the scorings"
    return f"{BASELINE_BUILT_FROM} of each scoring"


def _bm25_alone_sentence(first: list[tuple[str, dict[str, Any]]], second: list[tuple[str, dict[str, Any]]]) -> str:
    """The baseline's text-search half on its own, in both scorings. It is the router with every
    other part switched off (bench/routing.py: variants()), so it changed with the router's code;
    nothing when a scoring does not record it."""
    parts = []
    for split in ("test", "fresh"):
        then = ((dict(first).get(split) or {}).get("variants") or {}).get(BM25) or {}
        now = ((dict(second).get(split) or {}).get("variants") or {}).get(BM25) or {}
        if then.get("pack_hit") is None or now.get("pack_hit") is None or not then.get("pack_chars_mean") or not now.get("pack_chars_mean"):
            continue
        parts.append(
            f"on {split}, BM25 alone held a correct first tool for {_pct(then['pack_hit'])} of requests with a mean pack of {then['pack_chars_mean']:,} characters "
            f"as first scored, and for {_pct(now['pack_hit'])} with {now['pack_chars_mean']:,} in the second scoring"
        )
    if not parts:
        return ""
    return "The baseline's text-search half is the router with every other part switched off, so it changed with the router's code as well: " + "; ".join(parts) + "."


def _baseline_in_both_scorings(first: list[tuple[str, dict[str, Any]]], second: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """The baseline as each scoring built it: its generic tools, its mean pack and the router's
    pack as a share of it, split by split. Nothing when neither scoring records a pack size."""
    names = [split for split in ("test", "fresh") if split in dict(first) or split in dict(second)]
    rows, known = [], False
    for title, splits in (("As first scored", first), ("Second scoring", second)):
        by_split = dict(splits)
        count = _generic_count(splits)
        cells = [str(count) if count is not None else "-"]
        for split in names:
            base = ((by_split.get(split) or {}).get("variants") or {}).get(BM25_PLUS_GENERIC) or {}
            share = _router_share(by_split.get(split))
            cells += [f"{base['pack_chars_mean']:,}" if base.get("pack_chars_mean") else "-", _pct0(share) if share is not None else "-"]
        known = known or any(cell != "-" for cell in cells)
        rows.append(f"| {title} | " + " | ".join(cells) + " |")
    if not known:
        return []
    columns = ["Generic tools"] + [heading for split in names for heading in (f"Baseline's mean pack, {split} (characters)", "Router's pack, as a share of it")]
    lines = [
        f"The baseline has the same definition in both scorings, {BASELINE_DEFINITION}, and each scoring built it with the router code and the vocabulary of its time:",
        "",
        "| | " + " | ".join(columns) + " |",
        "|---|" + "---:|" * len(columns),
        *rows,
        "",
    ]
    alone = _bm25_alone_sentence(first, second)
    return lines + ([alone, ""] if alone else [])


def _size_sentence(splits: list[tuple[str, dict[str, Any]]]) -> str:
    parts = []
    for split, result in splits:
        router, base = result["variants"][FULL], result["variants"].get(BM25_PLUS_GENERIC) or {}
        if base.get("pack_chars_mean") and base.get("pack_tools_mean"):
            parts.append(f"{_pct0(router['pack_chars_mean'] / base['pack_chars_mean'])} of the characters and {_pct0(router['pack_tools_mean'] / base['pack_tools_mean'])} of the tools on {split}")
    return f"Against that baseline, the router's packs hold {' and '.join(parts)}." if parts else ""


def _exposure_sentence(result: dict[str, Any] | None, first: dict[str, Any] | None = None) -> str:
    """The accident that showed some test requests to the tuning session, with the scores
    without those requests: the second scoring's, and the first scoring's when on hand."""
    clean = (result or {}).get("without_exposed_items") or {}
    row, other = clean.get(FULL), clean.get(BM25_PLUS_GENERIC)
    if not clean.get("exposed_scored_items") or not row:
        return ""
    text = (
        f"While the router was tuned, the tuning session was shown the text (not the labels) of {clean['exposed_scored_items']} scored test requests "
        f"by accident, and nothing was changed because of them. Without them ({row['n']} requests), in the second scoring, the router's pack hit is {_pct(row['pack_hit'])}"
        + (f" and the baseline's {_pct(other['pack_hit'])}" if other else "")
    )
    earlier = ((first or {}).get("without_exposed_items") or {})
    first_row, first_other = earlier.get(FULL), earlier.get(BM25_PLUS_GENERIC)
    if first_row:
        text += f"; as first scored, {_pct(first_row['pack_hit'])}" + (f" and {_pct(first_other['pack_hit'])}" if first_other else "")
    return text + "."


def retrieval_section(inputs: ReportInputs, figures: dict[str, dict[str, Any]] | None = None) -> list[str]:
    lines = ["## Retrieval", ""]
    splits = inputs.untuned()
    if not splits and not _has_router(inputs.routing_dev):
        return lines + ["Retrieval has not been scored yet.", ""]
    generic = _generic_count(splits) if splits else _generic_count([("dev", inputs.routing_dev or {})])
    if generic is not None and splits:
        count = f"; in the second scoring, which the table below reports, that is {generic} tools"
    elif generic is not None:
        count = f"; in the dev split's result file, that is {generic} tools"
    else:
        count = ""
    lines += [
        "No language model was called for these numbers: each request's pack is scored against labels written by other agents. A pack **hits** "
        "when it holds a tool the labelers accepted as a correct first call, and it is **complete** when it holds everything the task needs. "
        f"The baseline to beat is {BASELINE_DEFINITION} (first-step tools such as asset search and what is selected, and the catch-all property "
        f"tools), added to every request{count}."
        + (" The rules were not tuned on the test or the fresh split; the fresh split was written by new authors after the rules were first frozen." if splits else ""),
        "",
    ]
    if not splits:
        return lines + ["Neither the test nor the fresh split has been scored yet; the dev split is in the [appendix](#appendix).", ""]
    lines += retrieval_table(splits) + ["", _second_scoring_note(inputs), ""]
    lines += _paired_bullets(splits)
    lines += [
        "",
        "The paired interval is a percentile bootstrap over requests, worked out exactly from those two counts (no random draws). " + _size_sentence(splits),
        "",
    ]
    lines += _first_scoring_lines(inputs)
    exposure = _exposure_sentence(inputs.routing_test, inputs.routing_test_first if _has_router(inputs.routing_test_first) else None)
    if exposure:
        lines += [exposure, ""]
    lines += _figure(figures, "pack_quality_test", SECOND_SCORING) + _figure(figures, "pack_size_vs_hit_test", SECOND_SCORING)
    return lines


# -- the catalog -------------------------------------------------------------------------------------


def catalog_section(catalog: dict[str, Any] | None, figures: dict[str, dict[str, Any]] | None = None) -> list[str]:
    lines = ["## What the catalog costs", ""]
    if not catalog:
        return lines + ["The catalog has not been measured yet.", ""]
    ratio = catalog.get("chars_per_token")
    lines += [
        f"Unreal Engine `{_engine(catalog)}` with its default All Toolsets plugin, on a project with {catalog.get('project_assets')} assets. "
        f"Sizes were read from the running editor's MCP server at {catalog.get('measured_at')}. Characters are exact"
        + (f"; tokens are characters divided by {ratio:g}." if ratio else "."),
        "",
        "| What the model is shown | Characters |",
        "|---|---:|",
        f"| Toolsets / tools | {catalog['toolsets']} / {catalog['tools']:,} |",
        f"| Every tool definition (name, description, input schema) | {catalog['eager_definitions_chars']:,} |",
        f"| ... as a share of a 1M-token context (estimated) | {_pct0(catalog['eager_share_of_1m_context'])} |",
        f"| `tools/list` in tool-search mode (the meta-tools only) | {catalog.get('tool_search_tools_list_chars') or 0:,} |",
        f"| `list_toolsets` | {catalog.get('list_toolsets_chars') or 0:,} |",
        f"| `describe_toolsets`: mean / largest / all toolsets | {catalog.get('describe_toolsets_mean_chars') or 0:,} / {catalog.get('describe_toolsets_max_chars') or 0:,} / {catalog.get('describe_toolsets_total_chars') or 0:,} |",
        f"| `describe_tools`: mean / largest / all tools | {catalog.get('describe_tools_mean_chars') or 0:,} / {catalog.get('describe_tools_max_chars') or 0:,} / {catalog.get('describe_tools_total_chars') or 0:,} |",
        f"| Name-only map of every tool (`ucli map`) | {catalog['static_name_map_chars']:,} |",
        f"| Every tool as a compact signature with its description | {catalog['compact_signatures_chars']:,} |",
        "",
        f"Compact signatures are {catalog['compact_vs_definitions']}x smaller than the definitions they stand for and {catalog.get('compact_vs_describe_tools')}x smaller than what `describe_tools` returns.",
    ]
    trip = catalog.get("signature_round_trip")
    if trip:
        raw = int(trip.get("parameters_printed_as_exact_json", 0))
        lines.append(
            f"The notation is checked, not trusted: all {trip['tools']:,} tools were printed and read back by a parser, and "
            f"{trip['signature_text_mismatches']} came back with a different call shape. On the way through the intermediate type tree, "
            f"{trip['schema_tree_mismatches']} schemas changed. The notation does not model a schema feature that {raw} top-level "
            f"parameter{' uses' if raw == 1 else 's use'}, so {'it is' if raw == 1 else 'they are'} printed as exact JSON instead."
        )
    return lines + [""] + _figure(figures, "catalog_sizes")


# -- appendix: retrieval ---------------------------------------------------------------------------


def _ablation_section(splits: list[tuple[str, dict[str, Any]]], figures: dict[str, dict[str, Any]]) -> list[str]:
    lines = ["### Ablations", ""]
    if not splits:
        return lines + ["Neither the test nor the fresh split has been scored yet.", ""]
    names: list[str] = [FULL]
    for _split, result in splits:
        names += [name for name in result["variants"] if name not in names and name not in BASELINES]
    columns = [(split, key) for key in ("pack_hit", "pack_complete") for split, _result in splits]
    headings = {"pack_hit": "Hit", "pack_complete": "Complete"}
    lines += [
        "The router with one part added to plain BM25 (`+ ...`) or taken away from the full router (`full - ...`), on the splits the rules were "
        "not tuned on (second scoring). The pack size is the mean in characters.",
        "",
        "| Router variant | " + " | ".join(f"{headings[key]}, {split}" for split, key in columns) + " | " + " | ".join(f"Size, {split}" for split, _result in splits) + " |",
        "|---|" + "---:|" * (len(columns) + len(splits)),
    ]
    by_split = dict(splits)
    for name in names:
        cells = [_pct((by_split[split]["variants"].get(name) or {}).get(key)) for split, key in columns]
        for _split, result in splits:
            chars = (result["variants"].get(name) or {}).get("pack_chars_mean")
            cells.append("-" if chars is None else f"{chars:,}")
        lines.append(f"| {'**' + name + '**' if name == FULL else name} | " + " | ".join(cells) + " |")
    lines.append("")
    for split, _result in splits:
        if split != "test":
            lines += _figure(figures, f"pack_quality_{split}", SECOND_SCORING) + _figure(figures, f"pack_size_vs_hit_{split}", SECOND_SCORING)
        lines += _figure(figures, f"recall_at_k_{split}", SECOND_SCORING)
    return lines


def _routing_titles(inputs: ReportInputs) -> list[tuple[str, dict[str, Any]]]:
    """The splits under the titles ``_headline`` reads (it treats a title starting "Dev" as tuned,
    and shows a title up to its first comma or parenthesis)."""
    titled = (
        ("Test split (second scoring)", inputs.routing_test),
        ("Fresh requests (second scoring)", inputs.routing_fresh),
        ("Dev split (the rules were tuned on it; shown for comparison)", inputs.routing_dev),
    )
    return [(title, result or {}) for title, result in titled if _has_router(result) and BM25_PLUS_GENERIC in (result or {})["variants"]]


def _dev_split_section(inputs: ReportInputs) -> list[str]:
    lines = ["### Dev split (tuned on)", ""]
    if not _has_router(inputs.routing_dev):
        return lines + ["The dev split has not been scored yet.", ""]
    dev = inputs.routing_dev or {}
    lines += [
        f"The vocabulary and the rules were tuned on these {dev['variants'][FULL]['n']} scored requests, and their misses were read, so these are the "
        "optimistic numbers. Below, the test and fresh rows are the second scoring, as in the main table.",
        "",
    ]
    lines += retrieval_table([("dev", dev)]) + [""]
    return lines + _headline(_routing_titles(inputs))


def _strata_section(splits: list[tuple[str, dict[str, Any]]]) -> list[str]:
    lines = ["### Groups of requests", ""]
    if not any(result.get("strata") for _split, result in splits):
        return lines + ["Neither the test nor the fresh split records groups.", ""]
    rows, dropped = [], 0
    for key, name in STRATA:
        groups: list[str] = []
        for _split, result in splits:
            groups += [group for group in (result.get("strata") or {}).get(key) or {} if group not in groups]
        for group in groups:
            cells, big = [], False
            for _split, result in splits:
                row = ((result.get("strata") or {}).get(key) or {}).get(group)
                if not row:
                    cells += ["-", "-", "-"]
                    continue
                if row["n"] >= MIN_GROUP:
                    big = True
                    cells += [str(row["n"]), _pct(row.get("pack_hit")), _pct(row.get("bm25_generic_pack_hit"))]
                else:
                    cells += [str(row["n"]), "-", "-"]
            if big:
                rows.append(f"| {name}: {group.replace('_', ' ')} | " + " | ".join(cells) + " |")
            else:
                dropped += 1
    lines += [
        f"Pack hit for the router and for BM25 plus the generic tools, by group (second scoring). Rates are shown only for a group of at least {MIN_GROUP} requests; "
        f"{dropped} smaller group{' is' if dropped == 1 else 's are'} left out.",
        "",
        "| Group | " + " | ".join(f"{split.capitalize()}: requests | Router | Baseline" for split, _result in splits) + " |",
        "|---|" + "---:|" * (3 * len(splits)),
    ]
    return lines + rows + [""]


def _retrieval_details(inputs: ReportInputs) -> list[str]:
    splits = inputs.untuned()
    lines = ["### Retrieval details", ""]
    if not splits:
        return lines + ["Neither the test nor the fresh split has been scored yet.", ""]
    lines += [
        "- **Pack complete** means: every tool the label lists, for a request that needs several; any accepted first call, for one that needs one. "
        "The modeled cost uses the same rule.",
        "- Intervals on a single rate are 95% bootstrap intervals over requests. Requests cluster by author, so read them as \"more requests from the same authors\".",
    ]
    a = (inputs.agreement or {}).get("agreement") or {}
    if all(a.get(key) is not None for key in ("double_labeled", "route_agreement", "tool_items", "any_gold_overlap", "b_first_choice_in_a_gold", "a_first_choice_in_b_gold")):
        lines.append(
            f"- Requests were written by language-model agents that never saw the tool catalog, and labeled afterward by other agents (see `evals/README.md`). "
            f"A second annotator labeled {a['double_labeled']} requests again: the two agreed on the route for {_pct(a['route_agreement'])}, and on the "
            f"{a['tool_items']} that need a tool their lists of correct first calls shared a tool for {_pct(a['any_gold_overlap'])}. "
            "A pack hit rate near that overlap is at the ceiling this eval can measure."
        )
    lines += [
        "",
        "What the router does with each kind of request (graph answers are not checked here: the labels name tools, not answers):",
        "",
        "| Labeled as | " + " | ".join(f"{split.capitalize()}: requests | Got a pack or an answer | Answered from the graph" for split, _result in splits) + " |",
        "|---|" + "---:|" * (3 * len(splits)),
    ]
    names = {"tools": "needs a tool", "graph": "answerable from asset metadata", "none": "needs no tool"}
    for key, name in names.items():
        cells = []
        for _split, result in splits:
            row = (result.get("routes") or {}).get(key)
            cells += [str(row["n"]), _pct(row.get("pack_or_answer")), _pct(row.get("answered_from_graph"))] if row else ["-", "-", "-"]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines.append("")
    for split, result in splits:
        acting, missing = result.get("acting_tools_on_read_requests") or {}, result.get("no_native_tool") or {}
        parts = []
        if acting.get("n"):
            parts.append(
                f"on the {acting['n']} read-only requests, a write or execute tool the labelers did not accept came first in the pack for {_pct(acting.get('first_in_pack'))} "
                f"and appeared in it for {_pct(acting.get('anywhere_in_pack'))}"
            )
        if missing.get("n"):
            parts.append(f"on the {missing['n']} requests with no specialized tool, the router stayed silent or offered generic tools for {_pct(missing.get('offered_fallback_or_silent'))}")
        if result.get("lexical_overlap_mean") is not None:
            parts.append(f"a request shares {_pct(result['lexical_overlap_mean'])} of its words with its gold tool's own name and description, on average")
        if parts:
            lines.append(f"- {split.capitalize()}, second scoring: " + "; ".join(parts) + ".")
    second, first = _produced_record(splits), _produced_record(inputs.first_scoring())
    hashes = "each file records hashes of the code that produced it."
    if second:
        lines.append(f"- Second scoring: produced by {_produced_by(second)}; {hashes}")
    if first:
        # The version labels were not raised for the revision, so when both scorings carry the
        # same ones the page names the first by what it was, and says that only the hashes differ.
        if second and all(first.get(key) == second.get(key) for key in ("ucli_version", "lexicon_version")):
            lines.append(
                f"- First scoring: produced by the rules as they were frozen, before they were revised (vocabulary sha256 `{first.get('lexicon_sha256_16')}`). "
                f"Its files carry the same version labels as the second scoring's, ucli {first['ucli_version']} and vocabulary version {first.get('lexicon_version')}, "
                f"so only the hashes tell the two apart; {hashes}"
            )
        else:
            lines.append(f"- First scoring: produced by the rules as they were frozen, before they were revised: {_produced_by(first)}; {hashes}")
    return lines + [""]


def _produced_record(splits: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """What produced a scoring (``meta.produced_by``) when all its files agree and name a ucli version, else empty."""
    records = {json.dumps((result.get("meta") or {}).get("produced_by") or {}, sort_keys=True) for _split, result in splits}
    if not splits or len(records) != 1:
        return {}
    made = (splits[0][1].get("meta") or {}).get("produced_by") or {}
    return made if made.get("ucli_version") else {}


def _produced_by(made: dict[str, Any]) -> str:
    """A ``produced_by`` record in words: "ucli 0.3.0, vocabulary version 3 (sha256 `...`)"."""
    return f"ucli {made['ucli_version']}, vocabulary version {made.get('lexicon_version')} (sha256 `{made.get('lexicon_sha256_16')}`)"


# -- appendix: modeled discovery cost --------------------------------------------------------------


def _assumption_title(assumptions: dict[str, Any]) -> str:
    parts = ["harness prefix already cached when a session starts" if assumptions.get("warm_prefix") else "every session writes the harness prefix to the cache"]
    error = float(assumptions.get("selection_error") or 0.0)
    parts.append(f"unaided tool choice goes wrong first on {100 * error:.0f}% of tasks" if error else "unaided tool choice never wrong")
    return "; ".join(parts)


def _delta(row: dict[str, Any], other: dict[str, Any]) -> str:
    mine = row["usd_per_task"]["claude-opus-5-5"]["cached"]
    theirs = other["usd_per_task"]["claude-opus-5-5"]["cached"]
    if not theirs:
        return "n/a"
    change = 100.0 * (mine - theirs) / theirs
    if abs(change) < 1.0:
        return "about the same"
    return f"{abs(change):.0f}% {'cheaper' if change < 0 else 'more expensive'}"


def _versus(row: dict[str, Any], other: dict[str, Any]) -> str:
    """``_delta`` as a phrase that a name can follow: "16% cheaper than", "about the same price as"."""
    delta = _delta(row, other)
    return "about the same price as" if delta == "about the same" else f"{delta} than"


SHARED_ASSUMPTIONS = (
    ("chars_per_token", "tokens are characters divided by {:g}"),
    ("prefix_tokens", "a {:,}-token harness prefix"),
    ("output_tokens_per_turn", "{} output tokens per model turn"),
    ("result_tokens", "{} tokens per tool result"),
    ("scripted_batch", "the keyword-matching agent describes {} toolsets per turn"),
    ("scripted_rounds", "for up to {} rounds"),
)


def _modeled_cost_table(cost: dict[str, Any], index: int, shared: set[str]) -> list[str]:
    meta, pool = cost["meta"], cost.get("pool", {})
    assumptions = meta.get("assumptions") or {}
    own = [text.format(assumptions[key]) for key, text in SHARED_ASSUMPTIONS if key not in shared and key in assumptions]
    arms = cost["arms"]
    sizes = sorted(next(iter(arms.values())).keys(), key=int)
    lines = [
        f"#### Run {index + 1}: {meta.get('split')} split; {_assumption_title(assumptions)}",
        "",
        f"`{meta['eval_file']}` (hash `{meta['eval_hash']}`): {pool.get('tool_tasks')} requests that need a tool ({pool.get('multi_step')} need several), "
        f"{pool.get('no_tool_requests')} that need none." + (f" Here {', '.join(own)}." if own else ""),
        "",
        "| Setup | " + " | ".join(f"Sessions of {size}" for size in sizes) + f" | Still lacks something ({' / '.join(sizes)}) |",
        "|---|" + "---:|" * (len(sizes) + 1),
    ]
    for arm, by_size in arms.items():
        name = f"**{arm}**" if arm.startswith("router-hook") or arm == "router-tool" else arm
        dollars = " | ".join(f"${by_size[size]['usd_per_task']['claude-opus-5-5']['cached']:.4f}" for size in sizes)
        miss = " / ".join(_pct(by_size[size]["miss_rate"]) for size in sizes) if arm.startswith(("router", "bm25")) else "assumed 0"
        lines.append(f"| {name} | {dollars} | {miss} |")
    middle = sizes[len(sizes) // 2]
    if all(arm in arms for arm in ("router-hook", "epic-oracle", "static-map")):
        hook = arms["router-hook"][middle]
        lines += [
            "",
            f"Sessions of {middle}: the hook is {_versus(hook, arms['epic-oracle'][middle])} the best case of Unreal's tool search and {_versus(hook, arms['static-map'][middle])} the pinned name map.",
        ]
    return lines + [""]


def _modeled_cost_section(costs: list[dict[str, Any]]) -> list[str]:
    lines = ["### Modeled discovery cost", ""]
    if not costs:
        return lines + ["The cost model has not been run yet.", ""]
    first = costs[0]["meta"].get("assumptions") or {}
    shared = {key for key, _text in SHARED_ASSUMPTIONS if key in first and all((cost["meta"].get("assumptions") or {}).get(key) == first[key] for cost in costs)}
    stated = [text.format(first[key]) for key, text in SHARED_ASSUMPTIONS if key in shared]
    sampling = costs[0].get("sessions") or {}
    lines += [
        "No language model was called for this: each setup is a scripted discovery conversation, and the text it would put in the model's context is "
        "sized from the payloads in [What the catalog costs](#what-the-catalog-costs). It models discovery only, not the work that follows. "
        "A pack that lacks what the task needs is charged the pack, a wasted call if nothing in it was useful, and discovery for what is missing; "
        "a request that needs no tool still pays for whatever was injected into it. It prices the packs the current rules build, as in the second scoring.",
        "",
        "Assumptions, the same for every run below unless its title says otherwise: " + ", ".join(stated) + ". Dollars are per request at Opus 5.5 "
        "list prices, with prompt caching and five-minute cache writes."
        + (
            f" Sessions longer than one request are {sampling.get('sampled_per_size')} random draws from the pool (seed {sampling.get('seed')}): discovery an "
            "earlier request already did is not paid again, and a pack is charged only when it brings a tool the session has not seen. "
            f"The hook adds at most {int(sampling.get('hook_session_cap_chars') or 0):,} characters to one session."
            if sampling
            else ""
        ),
        "",
        "**`epic-oracle`, `listing-pinned` and `static-map` assume the model never picks a wrong toolset or tool; the router setups are charged their measured misses.** "
        "The runs titled with an error rate charge one wrong pick, one wasted call and then the right one wherever a model chooses unaided, "
        "including a router setup recovering from a miss.",
        "",
        "| Setup | What it is |",
        "|---|---|",
    ]
    lines += [f"| {arm} | {note} |" for arm, note in ARM_NOTES.items()] + [""]
    for index, cost in enumerate(costs):
        lines += _modeled_cost_table(cost, index, shared)
    return lines


def _cost_section(cost: dict[str, Any], index: int) -> list[str]:
    """Every session size of one cost run as its own table, with the run's assumptions.

    The page shows the shorter ``_modeled_cost_table``; this long form is kept for a full dump
    and because ``tests/test_routing_rules.py`` checks it."""
    meta = cost["meta"]
    assumptions = meta["assumptions"]
    pool = cost.get("pool", {})
    lines = [
        f"### Run {index + 1} ({os.path.basename(str(meta['eval_file']))}): {_assumption_title(assumptions)}",
        "",
        f"`{meta['eval_file']}` (hash `{meta['eval_hash']}`): {pool.get('tool_tasks')} requests that need a tool ({pool.get('multi_step')} need several), "
        f"{pool.get('no_tool_requests')} that need none, {len(pool.get('skipped_no_scorable_label', []))} left out because no label could be scored. "
        f"{assumptions['chars_per_token']:g} characters per token, a {assumptions['prefix_tokens']:,}-token harness prefix, {assumptions['output_tokens_per_turn']} output tokens per model turn, "
        f"{assumptions['result_tokens']} tokens per tool result, 5-minute cache writes. The keyword-matching agent describes {assumptions['scripted_batch']} toolsets per turn for up to "
        f"{assumptions['scripted_rounds']} rounds before it finds the right one.",
        "",
    ]
    arms = cost["arms"]
    sizes = sorted(next(iter(arms.values())).keys(), key=int)
    sampling = cost.get("sessions") or {}
    if sampling:
        lines += [
            f"One-request sessions price every request of the pool once. Longer sessions are {sampling.get('sampled_per_size')} random draws from the pool (seed {sampling.get('seed')}); "
            "discovery an earlier request already did is not paid for again, and a pack is charged only when it brings at least one tool the session has not seen (then whole). "
            "The column \"still lacks something\" counts the requests that needed discovery after the pack and the session so far. "
            f"The hook adds at most {int(sampling.get('hook_session_cap_chars') or 0):,} characters to one session: a pack that would pass that is not sent, and the request is recovered like any other miss.",
            "",
        ]
    for size in sizes:
        lacks = "Pack lacks something" if size == "1" else "Still lacks something"
        lines += [
            f"**Sessions of {size} request{'s' if size != '1' else ''}** (per request)",
            "",
            f"| Arm | Characters added | Tokens (est.) | Discovery turns | {lacks} | " + " | ".join(label for _model, label, _digits in MODEL_COLUMNS) + " | Opus 5.5, no caching |",
            "|---|---:|---:|---:|---:|" + "---:|" * (len(MODEL_COLUMNS) + 1),
        ]
        for arm, by_size in arms.items():
            row = by_size[size]
            usd = row["usd_per_task"]
            name = f"**{arm}**" if arm.startswith("router-hook") or arm == "router-tool" else arm
            miss = _pct(row["miss_rate"]) if arm.startswith(("router", "bm25")) else "assumed 0"
            dollars = " | ".join(f"${usd[model]['cached']:.{digits}f}" for model, _label, digits in MODEL_COLUMNS)
            lines.append(f"| {name} | {row['added_chars_per_task']:,} | {row['added_tokens_per_task_est']:,} | {row['discovery_turns_per_task']:.2f} | {miss} | {dollars} | ${usd['claude-opus-5-5']['uncached']:.4f} |")
        hook = arms["router-hook"][size]
        lines += [
            "",
            f"Reading this table (Opus 5.5, cached): the router is {_versus(hook, arms['epic-oracle'][size])} the best case of Unreal's tool search and "
            f"{_versus(arms['router-hook-scripted'][size], arms['epic-scripted'][size])} the keyword-matching one when both recover the same way. "
            f"It is {_versus(hook, arms['static-map'][size])} the pinned name map. The router with the map is {_versus(arms['router-hook+map'][size], arms['static-map'][size])} "
            f"the map alone. A perfect pack would be {_versus(arms['oracle-pack'][size], hook)} the router's.",
            "",
        ]
    return lines


# -- appendix: the rest --------------------------------------------------------------------------------


def _against_baseline(result: dict[str, Any]) -> dict[str, Any]:
    """The full router next to the baseline it has to beat, for one split."""
    full, base = result["variants"][FULL], result["variants"][BM25_PLUS_GENERIC]
    versus = next((value for label, value in result.get("comparisons", {}).items() if label.endswith(BM25_PLUS_GENERIC)), {})
    return {
        "full": full,
        "base": base,
        "size": full["pack_chars_mean"] / base["pack_chars_mean"] if base["pack_chars_mean"] else 0.0,
        "p": {key: versus.get(key, {}).get("mcnemar_p") for key in ("pack_hit", "pack_complete")},
    }


def _headline(routing: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Each split against the baseline with its exact McNemar tests, and whether a lead on the tuned split held up."""
    lines = ["**In short.** Against the baseline to beat (BM25 plus the generic tools on every request):", ""]
    tuned_shown = tuned_leads = False
    held_out: list[dict[str, Any]] = []
    for title, result in routing:
        row = _against_baseline(result)
        tuned = title.startswith("Dev")
        tested = all(value is not None for value in row["p"].values())
        # A lead: a difference the test can tell from noise, in the router's favor.
        leads = tested and any(row["p"][key] < 0.05 and row["full"][key] > row["base"][key] for key in ("pack_hit", "pack_complete"))
        differs = tested and any(value < 0.05 for value in row["p"].values())
        if tuned:
            tuned_shown, tuned_leads = True, leads
        else:
            held_out.append({"tested": tested, "differs": differs, "size": row["size"]})
        tests = f" Exact McNemar p {_p_value(row['p']['pack_hit'])} and p {_p_value(row['p']['pack_complete'])}." if tested else ""
        size = f" The router's packs are {100 * row['size']:.0f}% the size of the baseline's." if row["size"] > 0 else ""
        lines.append(
            f"- {title.split(',')[0].split(' (')[0]} (n = {row['full']['n']}): a correct first tool is in the router's pack for {_pct(row['full']['pack_hit'])} of requests and in the baseline's for "
            f"{_pct(row['base']['pack_hit'])}; everything the task needs for {_pct(row['full']['pack_complete'])} against {_pct(row['base']['pack_complete'])}.{tests}{size}"
        )
    # Say the lead was lost only when every held-out split was tested and none shows a difference.
    if tuned_leads and held_out and all(split["tested"] and not split["differs"] for split in held_out):
        smaller = " What holds up is the smaller pack." if all(0 < split["size"] < 1 for split in held_out) else ""
        lines.append(
            "- The dev split is the one the rules and the vocabulary were tuned on. The router's lead over the baseline there is not reproduced on the requests "
            f"it was not tuned on, where neither difference can be told from noise.{smaller}"
        )
    elif tuned_shown:
        lines.append("- The dev split is the one the rules and the vocabulary were tuned on: read its numbers as the optimistic ones.")
    lines.append("")
    return lines


def _graph_check_section(check: dict[str, Any]) -> list[str]:
    stale = check.get("stale_references") or {}
    lines = [
        "### Export integrity: the graph against the live editor",
        "",
        "Lookups such as \"what uses this texture?\" are answered from the graph, and the labels above cannot say whether those answers are right.",
        f"`ucli bench verify-graph` can: for each of the {check['assets_checked']} project assets it asked the running editor's own `GetReferencers` and",
        f"`GetDependencies` tools and compared the replies with the graph's edges ({check['scope']}; graph built {check.get('graph_built')}, checked {check['measured_at']}).",
        "",
        "| | Assets that match exactly | Live edges | Missing from the graph | Only in the graph |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, label in (("referencers", "What references an asset"), ("dependencies", "What an asset depends on")):
        row = check[key]
        lines.append(f"| {label} | {row['assets_exact']} of {check['assets_checked']} | {row['live_edges']:,} | {row['missing_in_graph']} | {row['extra_in_graph']} |")
    lines += [
        "",
        f"- {check.get('level_own_placed_actors_left_out', 0)} of the live referencers are a level's own placed actors. The engine's tool lists them; lookups here leave them out",
        "  on purpose (they are the level's contents, not users of it), so they are not counted as missing.",
    ]
    if stale.get("targets"):
        listed, found = int(stale.get("listed_by_the_live_tool") or 0), int(stale.get("found_to_exist") or 0)
        if listed or found:
            lines += [
                f"- **Disagreement.** The graph marks {stale['edges']} reference{'' if stale['edges'] == 1 else 's'} to {stale['targets']} package{'' if stale['targets'] == 1 else 's'} "
                f"as stale (nothing saved there), but the engine's tool lists {listed} of",
                f"  the references and its `Exists` tool finds {found} of the packages. Those labels are wrong, and the assets holding them are counted as not matching above.",
            ]
        else:
            confirmed = (
                f"The engine's `Exists` tool confirmed {stale['confirmed_absent']} of the {stale['targets']} as absent."
                if stale.get("checked_with_exists")
                else "They could not be confirmed with the engine's `Exists` tool in this run."
            )
            lines += [
                f"- The graph also holds {stale['edges']} references to {stale['targets']} packages that are not saved in the project: assets deleted or moved without fixing",
                f"  what pointed at them. The engine's tool leaves these out; answers here report them apart, as stale references. {confirmed}",
            ]
    if check.get("calls_that_failed"):
        lines.append(f"- {check['calls_that_failed']} assets could not be compared because a live call failed.")
    lines += ["- This covers reference edges on one small project. Counts, class relations and the wording of answers are covered by unit tests only.", ""]
    return lines


def _hook_latency_section(inputs: ReportInputs) -> list[str]:
    lines = ["### Hook latency", ""]
    rows = []
    for split, result in (("test", inputs.routing_test), ("fresh", inputs.routing_fresh), ("dev", inputs.routing_dev)):
        if not result:
            continue
        inside, hook = result.get("latency_ms") or {}, result.get("hook_latency_ms") or {}
        if not inside and not hook:
            continue
        emitted = hook.get("packs_emitted")
        rows.append(
            f"| {split} | {inside.get('p50', '-')} / {inside.get('p95', '-')} | {hook.get('p50', '-')} / {hook.get('max', '-')} | "
            f"{hook.get('samples', '-')} | {'-' if emitted is None else emitted} |"
        )
    if not rows:
        return lines + ["Not measured yet.", ""]
    lines += [
        "Milliseconds. In one process: the router alone, over a split's requests. End to end: the prompt hook as Claude Code runs it, a new Python process "
        "and a new session per prompt, on the machine that ran the benchmark.",
        "",
        "| Split | In one process: median / 95th percentile | Prompt hook end to end: median / slowest | Hook runs | Runs that printed a pack |",
        "|---|---:|---:|---:|---:|",
    ]
    return lines + rows + [""]


def _reproduce_section(inputs: ReportInputs) -> list[str]:
    hook_runs = ((inputs.routing_test or {}).get("hook_latency_ms") or {}).get("samples")
    errors = sorted({float((cost["meta"].get("assumptions") or {}).get("selection_error") or 0.0) for cost in inputs.costs} - {0.0})
    arms = ",".join((inputs.pilot_test or inputs.pilot_dev or inputs.pilot_dev_before or {}).get("arms_order") or []) or "<setups>"
    long = inputs.pilot_long_test if pilot_long_report.has_sessions(inputs.pilot_long_test) else {}
    long_size = str(pilot_long_report.longest(long or {}) or "<tasks per session>")
    long_arms = ",".join((long or {}).get("arms_order") or []) or "<setups>"
    lines = [
        "### Reproduce",
        "",
        "```",
        "# from the repository root; the bench commands read ./.ucli/graph.db unless --db or UCLI_DB names another graph",
        "ucli sandbox --engine <engine root> --out C:/ue/Sandbox",
        "ucli index --project C:/ue/Sandbox/Sandbox.uproject --exclude unrealcli. --db .ucli/graph.db",
        "ucli bench capture --out evals/results/payload_sizes_ue59.json      # with the editor running",
        "ucli bench verify-graph --out evals/results/graph_check_ue59.json   # with the editor running",
        "ucli bench catalog --capture evals/results/payload_sizes_ue59.json --out evals/results/catalog_ue59.json",
        "ucli bench routing --eval evals/routing/test.jsonl --split test" + (f" --hook-latency {hook_runs}" if hook_runs else "") + " --out evals/results/routing_test.json    # likewise dev and fresh",
        "# evals/results/first/ holds the first scoring of test and fresh, rerun with the frozen copy of the code that first scored them",
        "ucli bench cost --eval evals/routing/test.jsonl --split test --capture evals/results/payload_sizes_ue59.json --out evals/results/cost_test.json",
    ]
    lines += [f"ucli bench cost ... --selection-error {error:g} --out evals/results/cost_test_error{100 * error:.0f}.json" for error in errors]
    lines += [
        "ucli bench cost ... --warm-prefix --out evals/results/cost_test_warm.json",
        "# end to end; how the agents themselves are run is under \"Running the agents\" in evals/README.md",
        "ucli bench pilot templates --root C:/ucli_pilot --engine <engine root>    # add --earlier-plugin-dir <an older plugin/UnrealCLI> for the route0 setup",
        "ucli bench pilot validate --root C:/ucli_pilot --tasks evals/tasks/test --counts-only --out evals/results/validation_test.json    # every control, on fresh editors",
        f"ucli bench pilot prepare --root C:/ucli_pilot --name <run> --tasks evals/tasks/test --arms {arms}    # writes the prompts, the client and workflow.js",
        "ucli bench pilot serve --root C:/ucli_pilot --name <run> --tasks evals/tasks/test         # then run workflow.js with Claude Code's Workflow tool",
        "ucli bench pilot stop    # once every agent is done: checks any trial still open and shuts the editors down",
        "ucli bench pilot score --root C:/ucli_pilot --name <run> --transcripts <folder> --split test --out evals/results/pilot_test.json",
        "# long sessions: the same serve, workflow and stop steps, with a plan of several tasks per agent",
        f"ucli bench pilot sessions --root C:/ucli_pilot --name <run> --tasks evals/tasks/test --size {long_size} --arms {long_arms}",
        "ucli bench pilot score-sessions --root C:/ucli_pilot --name <run> --transcripts <folder> --split test --out evals/results/pilot_long_test.json",
    ]
    if _has_live_long(inputs.live_long):
        assert inputs.live_long is not None
        live_task = str(inputs.live_long.get("task_path") or "").rstrip("/")
        if live_task:
            lines.append(f"# live long-task case study: see {live_task}/README.md")
    lines += [
        "ucli bench report --out docs/benchmarks.md --readme README.md    # --figures docs/figures embeds figures; --name-held-out-tasks names the test tasks",
        "```",
        "",
    ]
    return lines


def appendix(inputs: ReportInputs, figures: dict[str, dict[str, Any]] | None = None) -> list[str]:
    figures = figures or {}
    splits = inputs.untuned()
    lines = ["## Appendix", ""]
    lines += _ablation_section(splits, figures)
    lines += _dev_split_section(inputs)
    lines += _strata_section(splits)
    lines += _retrieval_details(inputs)
    lines += _modeled_cost_section(inputs.costs)
    lines += _graph_check_section(inputs.graph_check) if inputs.graph_check else ["### Export integrity: the graph against the live editor", "", "Not checked yet.", ""]
    lines += _hook_latency_section(inputs)
    lines += _reproduce_section(inputs)
    return lines


# -- the page ------------------------------------------------------------------------------------------


def render(inputs: ReportInputs, figures: dict[str, dict[str, Any]] | None = None) -> str:
    """The whole page. ``figures`` (from ``draw_figures``) are embedded next to their sections."""
    figures = figures or {}
    lines = [
        "# Benchmarks",
        "",
        "Generated by `ucli bench report` from the result files in `evals/results/`. No number on this page is typed by hand.",
        "",
    ]
    lines += summary_lines(inputs)
    lines += ["[End to end](#end-to-end) · [Retrieval](#retrieval) · [What the catalog costs](#what-the-catalog-costs) · [Appendix](#appendix)", ""]
    lines += end_to_end_section(inputs, figures)
    lines += retrieval_section(inputs, figures)
    lines += catalog_section(inputs.catalog, figures)
    lines += appendix(inputs, figures)
    return "\n".join(lines)


# -- README blocks ------------------------------------------------------------------------------------
#
# The README quotes a handful of numbers. They are generated too: the text between
# "<!-- NAME:BEGIN -->" and "<!-- NAME:END -->" markers is replaced from the result files.


def readme_catalog_block(catalog: dict[str, Any]) -> str:
    engine = _engine(catalog)
    return "\n".join(
        [
            f"Measured on Unreal Engine `{engine}` with the default All Toolsets plugin: **{catalog['toolsets']} toolsets, {catalog['tools']:,} tools**.",
            "",
            "| | Characters | |",
            "|---|---:|---|",
            f"| Every tool's definition, registered up front | {catalog['eager_definitions_chars']:,} | about {100 * catalog['eager_share_of_1m_context']:.0f}% of a 1M-token context, estimated |",
            f"| `list_toolsets` (Epic's tool search, step 1) | {catalog.get('list_toolsets_chars') or 0:,} | once per conversation |",
            f"| `describe_toolsets` (step 2) | {catalog.get('describe_toolsets_mean_chars') or 0:,} mean, {catalog.get('describe_toolsets_max_chars') or 0:,} max | per toolset looked at |",
            f"| `describe_tools` (step 3) | {catalog.get('describe_tools_mean_chars') or 0:,} mean, {catalog.get('describe_tools_max_chars') or 0:,} max | per tool used |",
        ]
    )


def _modeled_cost_sentences(cost: dict[str, Any]) -> str:
    """What the cost model says about the hook, in two sentences that say it is modeled."""
    arms = cost["arms"]
    sizes = sorted(arms["router-hook"].keys(), key=int)
    middle = sizes[len(sizes) // 2]
    hook = arms["router-hook"][middle]
    once = arms["router-hook"].get("1")
    pool = cost.get("pool", {})
    split = str(cost.get("meta", {}).get("split") or "eval")
    sampling = cost.get("sessions") or {}
    drawn = f"{sampling.get('sampled_per_size')} random sessions" if sampling else "random sessions"
    versus = ""
    if "epic-oracle" in arms and "static-map" in arms:
        versus = f", and the hook came out {_versus(hook, arms['epic-oracle'][middle])} the best case of Unreal's tool search and {_versus(hook, arms['static-map'][middle])} a pinned name map"
    first = (
        f"**Modeled, not measured:** a cost model, run with the current rules, priced all {pool.get('tool_tasks')} requests of the {split} split "
        "that need a tool, at Opus 5.5 list prices with prompt caching."
    )
    if once:
        second = (
            f"For {_pct(once['miss_rate'])} of them the router's pack lacked something the task needed; in averages over {drawn} of {middle} requests, "
            f"where earlier requests can help, there {_pct(hook['miss_rate'])} of requests still needed discovery{versus}."
        )
    else:
        second = f"In {drawn} of {middle} requests from the {split} split, {_pct(hook['miss_rate'])} of the requests that need a tool still needed discovery after the pack{versus}."
    return f"{first} {second}"


def readme_results_block(
    catalog: dict[str, Any] | None,
    routing_test: dict[str, Any] | None,
    routing_fresh: dict[str, Any] | None,
    cost: dict[str, Any] | None,
    cost_with_errors: dict[str, Any] | None = None,
    *,
    first_scoring: list[tuple[str, dict[str, Any]]] | None = None,
) -> str:
    """The README's RESULTS block: the retrieval table with the paired difference (the current
    rules' second scoring), the first scoring's paired pack hit when ``first_scoring`` holds it,
    and the modeled cost in brief.

    ``catalog`` and ``cost_with_errors`` are accepted for the callers that pass them; the page has
    the catalog table and the runs with an error rate."""
    splits = [(split, result) for split, result in (("test", routing_test), ("fresh", routing_fresh)) if _has_router(result)]
    lines: list[str] = []
    if splits:
        lines += [
            "Second scoring, with the current rules, of requests they were not tuned on. No language model was called for this table: each "
            "request's pack is scored against labels. The paired column is the router minus BM25 plus the generic tools on the same requests.",
            "",
        ]
        lines += retrieval_table(splits) + [""]
        comparisons = [versus_baseline(result, key) for _split, result in splits for key in ("pack_hit", "pack_complete")]
        comparisons = [comparison for comparison in comparisons if comparison]
        if comparisons and all(comparison["low"] <= 0 <= comparison["high"] for comparison in comparisons):
            lines += ["Every paired interval includes zero: the data cannot tell the router from that baseline on either measure.", ""]
        earlier = [(split, versus_baseline(result, "pack_hit")) for split, result in first_scoring or [] if _has_router(result)]
        earlier = [(split, comparison) for split, comparison in earlier if comparison]
        if earlier:
            listed = pilot_report.join_names([f"{_paired_cell(comparison)} on {split}" for split, comparison in earlier])
            then, now = _generic_count([(split, result) for split, result in first_scoring or [] if _has_router(result)]), _generic_count(splits)
            counts = f" ({then} generic tools, against {now} in the second scoring)" if then is not None and now is not None else ""
            lines += [
                f"As first scored, with the rules frozen and the baseline built with the router code and the vocabulary of that time{counts}, the paired pack hit difference was {listed}.",
                "",
            ]
        else:
            lines += ["The first scoring, with the rules frozen, is not on file.", ""]
    if cost:
        lines += [_modeled_cost_sentences(cost), ""]
    if not lines:
        return "Retrieval has not been scored and the cost model has not been run yet."
    lines.append(f"Tables, baselines and caveats: [{PAGE.rsplit('/', 1)[-1]}]({PAGE}#retrieval).")
    return "\n".join(lines)


HEADLINE_ARM_ORDER = ("gateway", "hook", "route")


def _headline_pilot_arms(pilot: dict[str, Any]) -> list[str]:
    """The setups shown in the README headline table: UnrealCLI's current setups (gateway first), else paired arms."""
    paired = pilot.get("paired_vs_baseline") or {}
    arms = [arm for arm in pilot_report._summary_arms(pilot) if arm in paired]
    ordered = [arm for arm in HEADLINE_ARM_ORDER if arm in arms]
    return ordered + [arm for arm in arms if arm not in ordered]


def _headline_retrieval_line(inputs: ReportInputs) -> str:
    """One concise, honest line for offline retrieval on the first untuned split."""
    untuned = inputs.untuned()
    if not untuned:
        return ""
    split, result = untuned[0]
    variants = result["variants"]
    router, base = variants[FULL], variants.get(BM25_PLUS_GENERIC) or {}
    comparison = versus_baseline(result, "pack_hit")
    split_word = SPLIT_WORDS.get(split, split)
    lead = f"**Offline retrieval** ({router['n']} untuned {split_word} requests, second scoring):"
    if comparison and base.get("pack_hit") is not None:
        if comparison["low"] > 0:
            verdict = "beat BM25 + generic tools on pack hit"
        elif comparison["high"] < 0:
            verdict = "trailed BM25 + generic tools on pack hit"
        else:
            verdict = "tied BM25 + generic tools on pack hit"
        body = (
            f" {verdict} ({_pct(router['pack_hit'])} vs {_pct(base['pack_hit'])}, "
            f"paired {_points(comparison['difference'], ' pts')}, 95% CI {_points(comparison['low'])} to {_points(comparison['high'])})"
        )
    else:
        body = f" pack hit {_pct(router['pack_hit'])}"
        if base.get("pack_hit") is not None:
            body += f" vs {_pct(base['pack_hit'])} for BM25 + generic tools"
    share = _router_share(result)
    if share is not None:
        first = dict(inputs.first_scoring()).get(split)
        first_share = _router_share(first) if _has_router(first) else None
        body += f" at {_pct0(share)} of the pack size"
        if first_share is not None:
            body += f" ({_pct0(first_share)} as first scored)"
    return f"{lead}{body}."


def _headline_live_long_line(inputs: ReportInputs) -> str:
    """One crisp, clearly N = 1-labeled line for the live Claude Code long-task case study."""
    if not _has_live_long(inputs.live_long):
        return ""
    assert inputs.live_long is not None
    title, body, anchor = _live_long_summary_core(inputs.live_long, include_no_interval=False)
    detail_link = f"[details]({PAGE}#{anchor})"
    if body.endswith(")"):
        body = f"{body[:-1]}; {detail_link})"
    else:
        body = f"{body} ({detail_link})"
    return f"{title} {body}."


def readme_headline_block(inputs: ReportInputs) -> str:
    """The README's top HEADLINE block: a compact scannable table when the held-out pilot exists,
    else the retrieval bullets and an honest note that the pilot has not been run yet."""
    page_link = f"[{PAGE.rsplit('/', 1)[-1]}]({PAGE})"
    if not _has_arms(inputs.pilot_test):
        points = headline_points(inputs)
        if not points:
            return "Nothing has been measured yet."
        lines = [f"- {point}" for point in points]
        lines.append("- **End to end:** the pilot on the test tasks has not been run yet.")
        return "\n".join(lines + ["", f"How these were measured, with every table: {page_link}."])

    pilot = inputs.pilot_test or {}
    baseline = str(pilot.get("baseline") or "")
    compared = _headline_pilot_arms(pilot) if baseline else []
    if not compared:
        points = headline_points(inputs)
        lines = [f"- {point}" for point in points]
        return "\n".join(lines + ["", f"How these were measured, with every table: {page_link}."])

    baseline_label = pilot_report.label(baseline)
    base_data = (pilot.get("arms") or {}).get(baseline) or {}
    base_passed = f"{base_data.get('passed', 0)}/{base_data.get('trials', 0)}"
    tasks = len(pilot_report.task_ids(pilot))
    tasks_word = pilot_report.task_noun(pilot)
    reps = pilot_report.repeats(pilot)
    scope = f"{tasks} {tasks_word}" + (f" ({reps} runs)" if reps > 1 else "")
    paired = pilot.get("paired_vs_baseline") or {}

    def fmt_paired(arm: str, key: str) -> tuple[str, bool]:
        entry = (paired[arm].get("metrics") or {}).get(key) or {}
        text = pilot_report.relative_cell(entry, interval=False)
        ns = bool(entry.get("interval")) and pilot_report._direction(paired[arm], key) == 0
        return (f"{text} (n.s.)" if ns else text), ns

    any_ns = False
    passed_cells = []
    for arm in compared:
        data = (pilot.get("arms") or {}).get(arm) or {}
        passed_cells.append(f"{data.get('passed', 0)}/{data.get('trials', 0)}")

    metric = pilot_report.context_metric(pilot)
    means = pilot_report.last_request_means(pilot) if metric == "task_context_tokens" else {}
    base_last = means.get(baseline)
    show_total = False
    ctx_cells = []
    for arm in compared:
        cell, ns = fmt_paired(arm, metric)
        any_ns = any_ns or ns
        if base_last and arm in means:
            total_change = pilot_report._signed(100 * (means[arm] - base_last) / base_last, 0, "%")
            cell = f"{cell} ({total_change} total)"
            show_total = True
        ctx_cells.append(cell)

    cost_cells = []
    for arm in compared:
        cell, ns = fmt_paired(arm, "cost_usd")
        any_ns = any_ns or ns
        cost_cells.append(cell)

    ctx_label = "context added" if metric == "task_context_tokens" else "last request"
    header = f"| Against {baseline_label} ({pilot_report.model_name(pilot)}, {base_passed} passed) | " + " | ".join(pilot_report.shown(arm) for arm in compared) + " |"
    lines = [
        header,
        "|---|" + "---:|" * len(compared),
        f"| **{scope}: passed** | " + " | ".join(passed_cells) + " |",
        f"| **{scope}: {ctx_label}** | " + " | ".join(ctx_cells) + " |",
        f"| **{scope}: cost (list prices)** | " + " | ".join(cost_cells) + " |",
    ]

    long_sessions = inputs.pilot_long_test if pilot_long_report.has_sessions(inputs.pilot_long_test) else None
    long_compared = pilot_long_report.compared_arms(long_sessions) if long_sessions and long_sessions.get("baseline") == baseline else []
    long_each = 0
    if long_sessions and any(arm in long_compared for arm in compared):
        long_sizes = pilot_long_report._sizes(long_sessions)
        long_each = pilot_long_report.sessions_per_setup(long_sessions)
        runs_word = "run" if long_each == 1 else "runs"
        long_cells = []
        for arm in compared:
            if arm in long_compared:
                lctx = pilot_long_report._change(pilot_long_report._session_change(long_sessions, arm, "session_context_tokens").get("relative", 0.0))
                lcost = pilot_long_report._change(pilot_long_report._session_change(long_sessions, arm, "cost_usd").get("relative", 0.0))
                long_cells.append(f"{lctx} / {lcost}")
            else:
                long_cells.append("-")
        lines.append(f"| **{long_sizes}-task session ({long_each} {runs_word}): context / cost** | " + " | ".join(long_cells) + " |")

    notes = [f"Paired change against {baseline_label}."]
    if show_total and base_last:
        notes.append(f'Context added excludes the shared fixed start; "total" is the full last request including it (vs {pilot_report._int(base_last)} tokens).')
    if any_ns:
        notes.append("(n.s.) = 95% bootstrap interval includes zero.")
    if long_each:
        notes.append(f"Long-session figures are means over {long_each} session{'' if long_each == 1 else 's'} per setup (no interval).")
    lines += ["", "*" + " ".join(notes) + "*"]

    live_line = _headline_live_long_line(inputs)
    if live_line:
        lines += ["", live_line]

    retrieval = _headline_retrieval_line(inputs)
    link_sentence = f"Every 95% interval, table and limit: {page_link}."
    if retrieval:
        lines += ["", f"{retrieval} {link_sentence}"]
    else:
        lines += ["", link_sentence]
    return "\n".join(lines)


def readme_blocks(inputs: ReportInputs) -> dict[str, str]:
    """Every generated README block by marker name."""
    costs = inputs.costs

    def assumes(cost: dict[str, Any], key: str) -> Any:
        return (cost.get("meta", {}).get("assumptions") or {}).get(key)

    plain = next((cost for cost in costs if not assumes(cost, "selection_error") and not assumes(cost, "warm_prefix")), None)
    with_errors = next((cost for cost in costs if assumes(cost, "selection_error") and not assumes(cost, "warm_prefix")), None)
    dev_runs = sum(1 for result in (inputs.pilot_dev, inputs.pilot_dev_before) if _has_arms(result))
    return {
        "HEADLINE": readme_headline_block(inputs),
        "PILOT": "\n".join(
            [pilot_report.readme_block(inputs.pilot_test, PAGE, dev_runs)]
            + ([""] + pilot_long_report.readme_lines(inputs.pilot_long_test, PAGE) if _has_arms(inputs.pilot_test) and pilot_long_report.has_sessions(inputs.pilot_long_test) else [])
        ),
        "CATALOG": readme_catalog_block(inputs.catalog) if inputs.catalog else "The catalog has not been measured yet.",
        "RESULTS": readme_results_block(inputs.catalog, inputs.routing_test, inputs.routing_fresh, plain, with_errors, first_scoring=inputs.first_scoring()),
    }


def replace_block(text: str, name: str, body: str, newline: str = "\n") -> str:
    """Replace what stands between the ``<!-- NAME:BEGIN -->`` and ``<!-- NAME:END -->`` markers."""
    begin, end = f"<!-- {name}:BEGIN -->", f"<!-- {name}:END -->"
    if begin not in text or end not in text:
        raise ValueError(f"markers for {name} not found")
    head, rest = text.split(begin, 1)
    if end not in rest:
        raise ValueError(f"the END marker for {name} comes before its BEGIN marker")
    _old, tail = rest.split(end, 1)
    return f"{head}{begin}{newline}{body}{newline}{end}{tail}"


def update_readme(path: str, inputs: ReportInputs) -> tuple[list[str], list[str]]:
    """Rewrite the generated blocks of a README in place; returns the blocks replaced and the
    blocks skipped because their markers are missing. Text outside the markers, line endings
    included, is left exactly as it was."""
    with open(path, encoding="utf-8", newline="") as handle:
        original = handle.read()
    newline = "\r\n" if "\r\n" in original else "\n"
    text, replaced, skipped = original, [], []
    for name, body in readme_blocks(inputs).items():
        try:
            text = replace_block(text, name, body.replace("\n", newline), newline)
        except ValueError:
            skipped.append(name)
            continue
        replaced.append(name)
    if text != original:
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
    return replaced, skipped


# -- the command --------------------------------------------------------------------------------------

DEFAULT_COST_FILES = (
    "evals/results/cost_test.json",
    "evals/results/cost_test_error25.json",
    "evals/results/cost_test_warm.json",
    "evals/results/cost_fresh.json",
    "evals/results/cost_fresh_error25.json",
)
DEFAULT_PILOT_FILES = {
    "pilot_test": "evals/results/pilot_test.json",
    "pilot_dev": "evals/results/pilot_dev.json",
    "pilot_dev_before": "evals/results/pilot_dev_before.json",
    "pilot_long_test": "evals/results/pilot_long_test.json",
    "live_long": "evals/results/live_long_task_ue59.json",
}
DEFAULT_FIRST_SCORING_FILES = {
    "routing_test_first": "evals/results/first/routing_test.json",
    "routing_fresh_first": "evals/results/first/routing_fresh.json",
}


def load_inputs(args: argparse.Namespace) -> ReportInputs:
    """Read every result file the arguments name; a missing file is reported and left out."""
    # Without --cost the published runs are read, in the order the page shows them. The
    # README quotes the first run without errors.
    sources: dict[str, str] = {}

    def read(name: str, default: str | None = None) -> dict[str, Any] | None:
        path = getattr(args, name, default)
        sources[name] = path or ""
        return _load(path)

    live_long_default = DEFAULT_PILOT_FILES["live_long"]
    if not hasattr(args, "live_long"):
        pilot_dir = os.path.dirname(getattr(args, "pilot_test", "") or "")
        if pilot_dir:
            live_long_default = os.path.join(pilot_dir, os.path.basename(DEFAULT_PILOT_FILES["live_long"])).replace("\\", "/")

    inputs = ReportInputs(
        catalog=read("catalog"),
        routing_test=read("routing_test"),
        routing_fresh=read("routing_fresh"),
        routing_dev=read("routing_dev"),
        routing_test_first=read("routing_test_first", DEFAULT_FIRST_SCORING_FILES["routing_test_first"]),
        routing_fresh_first=read("routing_fresh_first", DEFAULT_FIRST_SCORING_FILES["routing_fresh_first"]),
        agreement=read("agreement"),
        graph_check=read("graph_check"),
        pilot_test=read("pilot_test", DEFAULT_PILOT_FILES["pilot_test"]),
        pilot_dev=read("pilot_dev", DEFAULT_PILOT_FILES["pilot_dev"]),
        pilot_dev_before=read("pilot_dev_before", DEFAULT_PILOT_FILES["pilot_dev_before"]),
        pilot_long_test=read("pilot_long_test", DEFAULT_PILOT_FILES["pilot_long_test"]),
        live_long=read("live_long", live_long_default),
        name_held_out_tasks=bool(getattr(args, "name_held_out_tasks", False)),
    )
    inputs.costs = [data for data in (_load(path) for path in getattr(args, "cost", None) or DEFAULT_COST_FILES) if data]
    inputs.sources = sources
    return inputs


def run_report_command(args: argparse.Namespace) -> int:
    inputs = load_inputs(args)
    for problem in check_inputs(inputs):
        print(f"warning: {problem}")
    figures: dict[str, dict[str, Any]] = {}
    if getattr(args, "figures", None):
        figures = draw_figures(inputs, args.figures, args.out)
        print(f"drew {len(figures)} figures in {args.figures}")
    text = render(inputs, figures)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(f"wrote {args.out} ({len(text):,} characters, {text.count(chr(10)) + 1} lines)")
    if getattr(args, "readme", None):
        replaced, skipped = update_readme(args.readme, inputs)
        print(f"updated the generated blocks in {args.readme}: {', '.join(replaced) or 'none'}")
        if skipped:
            print(f"skipped blocks whose markers are not in {args.readme}: {', '.join(skipped)}")
    return 0
