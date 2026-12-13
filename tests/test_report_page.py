"""The benchmark page and the README's generated blocks (``ucli.bench.report``).

Every input here is invented and shaped like the real result files. Two input sets that differ
in every number are rendered side by side, so a number the generator typed by hand (one that
does not move when the inputs move) is caught.
"""

from __future__ import annotations

import contextlib
import html
import io
import json
import math
import os
import re
import shutil
import tempfile
import unittest
from typing import Any
from unittest import mock

from tests.test_pilot_report import SHAPES, TASKS, synthetic_run
from ucli.bench import pilot_report, report
from ucli.bench.costmodel import ARMS as COST_ARMS
from ucli.bench.routing import BM25, BM25_PLUS_GENERIC, FULL, GENERIC_ONLY


# -- invented inputs, two versions that share no number ---------------------------------------


def catalog(v: int = 0) -> dict[str, Any]:
    return {
        "engine_version": f"9.{1 + v}.0-4242{v}+++Invented+Release-9.{1 + v}",
        "toolsets": 12 + v,
        "tools": 345 + 7 * v,
        "project_assets": 41 + 2 * v,
        "chars_per_token": 2.5 + 0.5 * v,
        "eager_definitions_chars": 456789 + 1111 * v,
        "eager_share_of_1m_context": 0.183 + 0.1 * v,
        "tool_search_tools_list_chars": 2001 + 3 * v,
        "list_toolsets_chars": 12345 + 3 * v,
        "describe_toolsets_mean_chars": 2345 + 3 * v,
        "describe_toolsets_max_chars": 9876 + 3 * v,
        "describe_toolsets_total_chars": 99991 + 3 * v,
        "describe_tools_mean_chars": 987 + 3 * v,
        "describe_tools_max_chars": 5432 + 3 * v,
        "describe_tools_total_chars": 77773 + 3 * v,
        "static_name_map_chars": 11113 + 3 * v,
        "compact_signatures_chars": 222227 + 3 * v,
        "compact_vs_definitions": 2.06 + v,
        "compact_vs_describe_tools": 4.17 + v,
        "signature_round_trip": {"tools": 345 + 7 * v, "schema_tree_mismatches": 3 + v, "signature_text_mismatches": 2 + v, "parameters_printed_as_exact_json": 4 + v},
        "measured_at": f"2026-0{1 + v}-02T03:04:05+00:00",
    }


def row(hit: float, complete: float, chars: int, tools: float, n: int, *, intervals: bool = True) -> dict[str, Any]:
    return {
        "n": n,
        "pack_hit": round(hit, 4),
        "pack_complete": round(complete, 4),
        "pack_hit_ci95": [round(hit - 0.083, 4), round(hit + 0.081, 4)] if intervals else None,
        "pack_complete_ci95": [round(complete - 0.071, 4), round(complete + 0.077, 4)] if intervals else None,
        "pack_chars_mean": chars,
        "pack_tools_mean": tools,
        "recall@5": round(hit * 0.7, 4),
        "mrr": 0.3,
    }


def routing(split: str, v: int = 0) -> dict[str, Any]:
    """A routing result whose discordant counts agree with its rates, as the real ones do."""
    n = {"test": 120, "fresh": 66, "dev": 118}[split] + 4 * v
    hit_gained, hit_lost, complete_gained, complete_lost = 15 + v, 12 + 3 * v, 7 + 2 * v, 9 + v
    base_hit, base_complete = 0.6167 - 0.03 * v, 0.3333 + 0.02 * v
    result: dict[str, Any] = {
        "variants": {
            GENERIC_ONLY: row(0.3667 + 0.01 * v, 0.1583 + 0.01 * v, 4009 + 7 * v, 15.0 + v, n, intervals=False),
            BM25: row(0.3 + 0.02 * v, 0.1417 + 0.01 * v, 4085 + 7 * v, 8.21 + v, n),
            BM25_PLUS_GENERIC: row(base_hit, base_complete, 7155 + 7 * v, 21.38 + v, n),
            "+ lexicon": row(0.3667 + 0.03 * v, 0.1333 + 0.02 * v, 3224 + 7 * v, 6.18 + v, n, intervals=False),
            FULL: row(base_hit + (hit_gained - hit_lost) / n, base_complete + (complete_gained - complete_lost) / n, 3890 + 7 * v, 8.44 + v, n),
            "full - verbs": row(0.5833 + 0.01 * v, 0.275 + 0.01 * v, 3845 + 7 * v, 8.3 + v, n, intervals=False),
        },
        "generic_tools": {"count": 15 + v, "chars": 3486 + v},
        "comparisons": {
            f"{FULL} vs {BM25}": {"pack_hit": {"gained": 44 + v, "lost": 3 + v, "mcnemar_p": 2.5e-10}, "pack_complete": {"gained": 22 + v, "lost": 1, "mcnemar_p": 5.7e-06}},
            f"{FULL} vs {BM25_PLUS_GENERIC}": {
                "pack_hit": {"gained": hit_gained, "lost": hit_lost, "mcnemar_p": 0.7011 - 0.1 * v},
                "pack_complete": {"gained": complete_gained, "lost": complete_lost, "mcnemar_p": 0.8036 - 0.1 * v},
            },
        },
        "strata": {
            "slice": {"single": {"n": 59 + v, "pack_hit": 0.61 + 0.01 * v, "bm25_generic_pack_hit": 0.6 + 0.02 * v}, "multi": {"n": 19, "pack_hit": 0.4, "bm25_generic_pack_hit": 0.3}},
            "writer": {"w1": {"n": 33 + v, "pack_hit": 0.576 + 0.01 * v, "bm25_generic_pack_hit": 0.55 + 0.02 * v}},
        },
        "routes": {
            "tools": {"n": 122 + v, "pack_or_answer": 0.8852 - 0.01 * v, "answered_from_graph": 0.0164 + 0.01 * v},
            "graph": {"n": 16 + v, "pack_or_answer": 0.93 - 0.01 * v, "answered_from_graph": 0.5625 + 0.01 * v},
            "none": {"n": 12 + v, "pack_or_answer": 0.4167 + 0.01 * v, "answered_from_graph": 0.03 + 0.01 * v},
        },
        "acting_tools_on_read_requests": {"n": 36 + v, "first_in_pack": 0.0833 + 0.01 * v, "anywhere_in_pack": 0.2222 + 0.01 * v},
        "no_native_tool": {"n": 21 + v, "offered_fallback_or_silent": 0.9 - 0.01 * v},
        "lexical_overlap_mean": 0.1799 + 0.01 * v,
        "latency_ms": {"p50": 18.7 + v, "p95": 80.5 + v},
        "hook_latency_ms": {"samples": 15 + v, "p50": 148.0 + v, "max": 152.5 + v, "packs_emitted": 13 + v},
        "meta": {"split": split, "eval_file": f"{split}.jsonl", "eval_hash": f"abc{v}", "produced_by": {"ucli_version": f"0.3.{v}", "lexicon_version": 3 + v, "lexicon_sha256_16": f"feed{v}"}},
    }
    if v:
        result["strata"]["slice"]["negation"] = {"n": 5, "pack_hit": 0.2, "bm25_generic_pack_hit": 0.4}  # one more group too small to show
    if split == "test":
        result["without_exposed_items"] = {
            "exposed_scored_items": 11 + v,
            FULL: row(0.6606 + 0.01 * v, 0.3211, 3923, 8.48, n - 11 - v),
            BM25_PLUS_GENERIC: row(0.6239 + 0.01 * v, 0.3394, 7168, 21.43, n - 11 - v),
        }
    return result


def cost(split: str, v: int = 0, error: float = 0.0, warm: bool = False) -> dict[str, Any]:
    sizes = ("1", "5", "20") if v == 0 else ("1", "4", "16")
    arms = {}
    for index, arm in enumerate(COST_ARMS):
        arms[arm] = {}
        for depth, size in enumerate(sizes):
            dollars = 0.2 - 0.01 * index - 0.03 * depth + 0.013 * v + error / 10
            arms[arm][size] = {
                "usd_per_task": {model: {"cached": dollars, "uncached": dollars * 5} for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")},
                "miss_rate": 0.652 - 0.01 * depth - 0.02 * v,
                "added_chars_per_task": 1000 + index,
                "added_tokens_per_task_est": 400 + index,
                "discovery_turns_per_task": 1.5,
            }
    return {
        "arms": arms,
        "pool": {"tool_tasks": 138 + v, "multi_step": 74 + v, "no_tool_requests": 12 + v, "skipped_no_scorable_label": []},
        "sessions": {"sampled_per_size": 300 + 10 * v, "seed": 7 + v, "hook_session_cap_chars": 60000 + 1000 * v},
        "meta": {
            "eval_file": f"{split}.jsonl", "eval_hash": f"abc{v}", "split": split,
            "assumptions": {"chars_per_token": 2.5 + 0.5 * v, "prefix_tokens": 20000 + 1000 * v, "output_tokens_per_turn": 150 + v, "result_tokens": 151 + v,
                            "scripted_batch": 2 + v, "scripted_rounds": 3 + v, "warm_prefix": warm, "selection_error": error},
        },
    }


def graph_check(v: int = 0) -> dict[str, Any]:
    return {
        "assets_checked": 252 + v, "calls_that_failed": 0, "scope": "one-hop edges between packages under /Game/", "graph_built": f"then{v}", "measured_at": f"now{v}",
        "referencers": {"assets_exact": 252 + v, "live_edges": 613 + v, "missing_in_graph": 1 + v, "extra_in_graph": 2 + v},
        "dependencies": {"assets_exact": 251 + v, "live_edges": 526 + v, "missing_in_graph": 3 + v, "extra_in_graph": 4 + v},
        "level_own_placed_actors_left_out": 67 + v,
        "stale_references": {"edges": 16 + v, "targets": 10 + v, "listed_by_the_live_tool": 0, "checked_with_exists": True, "confirmed_absent": 10 + v, "found_to_exist": 0},
    }


_RUNS: dict[tuple[Any, ...], dict[str, Any]] = {}


def pilot(v: int, split: str, **options: Any) -> dict[str, Any]:
    """A scored run (cached: scoring writes and reads files)."""
    key = (v, split, tuple(sorted(options.items())))
    if key not in _RUNS:
        base = {"tasks": TASKS if v == 0 else TASKS[:5], "seed": 3 + 6 * v, "lift": 1.0 + 0.3 * v, "reps": 1 + v, "prefix": 1234 * v, "draws": 400 + 100 * v, "bootstrap_seed": 1 + v}
        base.update(options)
        _RUNS[key] = synthetic_run(split=split, **base)
        if v:
            # What the scorer records from the harness and the package, made to differ too.
            _RUNS[key]["price_source"] = "Invented list prices, cached 2027-01-01"
            _RUNS[key]["provenance"] = {"ucli_version": "9.8.7", "lexicon_version": 42, "lexicon_sha256_16": "0123456789abcdef"}
            _RUNS[key]["settings"].update(page_chars=31337, max_calls=91, max_trial_seconds=2460, controls=["noop", "reference", "wrong"])
    return json.loads(json.dumps(_RUNS[key]))


def first_scoring(split: str, v: int = 0) -> dict[str, Any]:
    """A first scoring of a split, made by older rules: numbers unlike either version of the current one."""
    return routing(split, v + 2)


def inputs(v: int = 0, **missing: bool) -> report.ReportInputs:
    """Every input present, unless named as missing (``catalog=True`` leaves the catalog out)."""
    made = report.ReportInputs(
        catalog=catalog(v),
        routing_test=routing("test", v),
        routing_fresh=routing("fresh", v),
        routing_dev=routing("dev", v),
        routing_test_first=first_scoring("test", v),
        routing_fresh_first=first_scoring("fresh", v),
        costs=[cost("test", v), cost("test", v, error=0.25 + 0.1 * v), cost("fresh", v, warm=True)],
        agreement={"agreement": {"double_labeled": 75 + v, "route_agreement": 0.97 - 0.01 * v, "tool_items": 66 + v, "any_gold_overlap": 0.848 - 0.01 * v,
                                 "b_first_choice_in_a_gold": 0.848, "a_first_choice_in_b_gold": 0.939}},
        graph_check=graph_check(v),
        pilot_test=pilot(v, "test"),
        pilot_dev=pilot(v, "dev", arms=("stock", "python", "map", "route", "hook", "gateway"), lift=0.8 + 0.3 * v),
        pilot_dev_before=pilot(v, "dev", arms=("stock", "python", "map", "route", "hook"), seed=11 + v),
    )
    for name, gone in missing.items():
        if gone:
            setattr(made, name, [] if name == "costs" else None)
    return made


def body(page: str) -> str:
    """The page up to the appendix: the part a reader is meant to read."""
    return page.split("\n## Appendix", 1)[0]


def share_of_baseline(result: dict[str, Any]) -> str:
    """The router's mean pack as a share of the baseline's, as the page prints it."""
    variants = result["variants"]
    return f"{100 * variants[FULL]['pack_chars_mean'] / variants[BM25_PLUS_GENERIC]['pack_chars_mean']:.0f}%"


def first_scoring_table(page: str) -> list[str]:
    """The rows of the "As first scored" table, or nothing when the page has none."""
    if "**As first scored, with the rules frozen**" not in page:
        return []
    rest = page.split("**As first scored, with the rules frozen**", 1)[1].lstrip("\n")
    return [line for line in rest.split("\n\n", 1)[0].splitlines() if line.startswith("|")]


# -- the paired difference ------------------------------------------------------------------


def exact_reference(gained: int, lost: int, n: int) -> tuple[int, int]:
    """The 2.5% and 97.5% quantiles of G* - L* by direct enumeration of the trinomial
    resampling distribution in integers (an independent way to the same distribution)."""
    rest = n - gained - lost
    weights: dict[int, int] = {}
    for g in range(n + 1):
        for m in range(n - g + 1):
            weight = math.comb(n, g) * math.comb(n - g, m) * gained**g * lost**m * rest ** (n - g - m)
            if weight:
                weights[g - m] = weights.get(g - m, 0) + weight
    total = n**n
    assert sum(weights.values()) == total
    cumulative, low, high = 0, None, None
    for k in sorted(weights):
        cumulative += weights[k]
        if low is None and 40 * cumulative >= total:
            low = k
        if high is None and 40 * cumulative >= 39 * total:
            high = k
    return low, high  # type: ignore[return-value]


class PairedDifferenceTests(unittest.TestCase):
    def test_small_cases_worked_by_hand(self) -> None:
        # n = 2, one request only the router got: resamples give 0, 1 or 2 such requests (1/4, 1/2, 1/4).
        self.assertEqual({k: round(p, 12) for k, p in report.bootstrap_distribution(1, 0, 2).items()}, {0: 0.25, 1: 0.5, 2: 0.25})
        result = report.paired_difference(1, 0, 2)
        self.assertEqual((result["difference"], result["low"], result["high"]), (0.5, 0.0, 1.0))
        # n = 3, one won each way: K = -3..3 with weights 1, 3, 6, 7, 6, 3, 1 (of 27).
        self.assertEqual({k: round(27 * p, 9) for k, p in report.bootstrap_distribution(1, 1, 3).items()}, {-3: 1, -2: 3, -1: 6, 0: 7, 1: 6, 2: 3, 3: 1})
        result = report.paired_difference(1, 1, 3)
        self.assertEqual((result["difference"], result["low"], result["high"]), (0.0, -1.0, 1.0))
        self.assertEqual((report.paired_difference(1, 0, 1)["low"], report.paired_difference(1, 0, 1)["high"]), (1.0, 1.0))
        agree = report.paired_difference(0, 0, 50)
        self.assertEqual((agree["difference"], agree["low"], agree["high"]), (0.0, 0.0, 0.0))

    def test_the_interval_matches_an_independent_exact_enumeration(self) -> None:
        # The review's held-out counts (test pack hit +15/-12 of 120, fresh +13/-10 of 66) and two lopsided ones.
        for gained, lost, n in ((15, 12, 120), (13, 10, 66), (7, 9, 120), (13, 2, 120), (0, 4, 40)):
            with self.subTest(gained=gained, lost=lost, n=n):
                low, high = exact_reference(gained, lost, n)
                result = report.paired_difference(gained, lost, n)
                self.assertEqual((round(result["low"] * n), round(result["high"] * n)), (low, high))
                self.assertAlmostEqual(sum(report.bootstrap_distribution(gained, lost, n).values()), 1.0, places=12)

    def test_the_reviews_case(self) -> None:
        result = report.paired_difference(15, 12, 120)
        self.assertEqual(result["difference"], 0.025)
        self.assertLess(result["low"], 0)
        self.assertGreater(result["high"], 0)
        # Close to the normal approximation, as it should be with 27 discordant requests.
        spread = 1.96 * math.sqrt((27 / 120 - 0.025**2) / 120)
        self.assertLess(abs(result["low"] - (0.025 - spread)), 2 / 120)
        self.assertLess(abs(result["high"] - (0.025 + spread)), 2 / 120)

    def test_symmetry_and_impossible_counts(self) -> None:
        result = report.paired_difference(10, 10, 100)
        self.assertEqual(result["low"], -result["high"])
        mirrored = report.paired_difference(12, 15, 120)
        original = report.paired_difference(15, 12, 120)
        self.assertEqual((mirrored["low"], mirrored["high"]), (-original["high"], -original["low"]))
        for counts in ((5, 6, 10), (-1, 2, 10), (1, 1, 0)):
            with self.assertRaises(ValueError):
                report.paired_difference(*counts)

    def test_the_counts_are_read_from_a_routing_result_and_checked_against_its_rates(self) -> None:
        result = routing("test")
        hit = report.versus_baseline(result, "pack_hit")
        self.assertEqual((hit["gained"], hit["lost"], hit["n"]), (15, 12, 120))
        self.assertTrue(hit["consistent"])
        self.assertEqual(report.check_inputs(inputs()), [])
        result["variants"][FULL]["pack_hit"] += 0.05
        self.assertFalse(report.versus_baseline(result, "pack_hit")["consistent"])
        broken = inputs()
        broken.routing_test = result
        self.assertIn("routing_test: the pack_hit counts (15 gained, 12 lost of 120)", report.check_inputs(broken)[0])
        del result["comparisons"]
        self.assertIsNone(report.versus_baseline(result, "pack_hit"))

    def test_what_an_interval_rules_out_is_said_from_its_numbers(self) -> None:
        self.assertIn("cannot tell the two apart; they rule out a router lead above 10.8 points and a router deficit above 5.8", report._what_it_rules_out(report.paired_difference(15, 12, 120)))
        self.assertIn("the router is ahead, by", report._what_it_rules_out(report.paired_difference(13, 2, 120)))
        self.assertIn("the baseline is ahead, by", report._what_it_rules_out(report.paired_difference(2, 13, 120)))
        self.assertEqual(report._what_it_rules_out(report.paired_difference(0, 0, 10)), "the two packs agree on every request")
        edge = {"gained": 15, "lost": 6, "n": 120, "difference": 0.075, "low": 0.0, "high": 0.15}
        self.assertIn("and any router deficit", report._what_it_rules_out(edge))


# -- the page ---------------------------------------------------------------------------------


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.full = inputs()
        cls.page = report.render(cls.full)

    def test_sections_come_in_order_and_the_body_stays_short(self) -> None:
        headings = [line for line in self.page.splitlines() if line.startswith("## ")]
        self.assertEqual(headings, ["## End to end", "## Retrieval", "## What the catalog costs", "## Appendix"])
        for heading in ("### Held-out tasks", "### Dev tasks, before and after the fixes", "### Method", "### Ablations", "### Dev split (tuned on)", "### Groups of requests",
                        "### Retrieval details", "### Modeled discovery cost", "### Export integrity: the graph against the live editor", "### Hook latency", "### Reproduce"):
            self.assertIn(f"\n{heading}\n", self.page)
        self.assertLess(len(body(self.page).splitlines()), 230)  # 220 before the table of the baseline in both scorings was added
        self.assertNotIn("—", self.page)  # no em dashes

    def test_the_summary_leads_with_the_held_out_pilot_and_gives_denominators_and_intervals(self) -> None:
        summary = self.page.split("\n## End to end", 1)[0]
        bullets = [line for line in summary.splitlines() if line.startswith("- ")]
        self.assertEqual(len(bullets), 4)
        self.assertTrue(bullets[0].startswith("- **Tasks passed** on 6 held-out tasks (95% interval)"))
        self.assertIn("**Tokens the task added (how far the agent's context grew beyond the bare request, counting what a setup adds up front)**", bullets[1])
        # What that change is not: the whole last request, with the fixed start every setup carries.
        self.assertIn(pilot_report.last_request_sentence(self.full.pilot_test, ["route", "hook", "gateway"]), bullets[1])
        self.assertIn("With the fixed start that every setup carries counted in, the agent's last request", bullets[1])
        self.assertIn("**Cost per trial at list prices**", bullets[2])
        self.assertTrue(bullets[3].startswith("- **Retrieval, second scoring, 120 test requests the rules were not tuned on** (the rules were revised on the dev split after a first scoring"))
        self.assertIn("+2.5 points (95% interval", bullets[3])
        first = report.versus_baseline(self.full.routing_test_first, "pack_hit")
        self.assertIn(f"As first scored, with the rules frozen: {100 * self.full.routing_test_first['variants'][FULL]['pack_hit']:.1f}%, paired {report._paired_cell(first)}.", bullets[3])
        # The router's share of the baseline's pack in both scorings, which way each pack moved, and why the baseline moved at all.
        self.assertIn(
            f"{share_of_baseline(self.full.routing_test)} of that baseline's ({share_of_baseline(self.full.routing_test_first)} as first scored; "
            "since then both the router's packs and the baseline's got smaller: the baseline is built from the router's own text search and vocabulary, "
            "and both were revised between the scorings).",
            bullets[3],
        )
        self.assertIn(f"agents doing {len(TASKS)} held-out editor tasks end to end under {len(SHAPES)} setups", summary)
        self.assertIn("requests the rules were not tuned on (second scoring)", summary)

    def test_without_the_held_out_pilot_the_summary_says_so_and_leads_with_retrieval(self) -> None:
        page = report.render(inputs(pilot_test=True))
        summary = page.split("\n## End to end", 1)[0]
        self.assertIn("The end-to-end pilot on the test tasks has not been run yet, so the numbers below are about retrieval.", summary)
        bullets = [line for line in summary.splitlines() if line.startswith("- ")]
        self.assertTrue(bullets[0].startswith("- **Retrieval, second scoring, 120 test requests the rules were not tuned on** (the rules were revised on the dev split after a first scoring"))
        self.assertTrue(bullets[1].startswith("- **Retrieval, second scoring, 66 fresh requests the rules were not tuned on** (new authors):"))
        self.assertTrue(bullets[-1].startswith("- **Catalog:**"))
        self.assertIn("Not run yet: there is no scored run on the test tasks", page)
        self.assertIn("\n### Test tasks\n", page)

    def test_the_retrieval_numbers_are_called_a_second_scoring_and_the_first_is_shown_beside_them(self) -> None:
        section = self.page.split("\n## Retrieval\n", 1)[1].split("\n## What the catalog costs\n", 1)[0]
        self.assertNotIn("held-out", section.lower())
        self.assertIn("These are the current rules' numbers: the second scoring of these splits. The rules and the vocabulary were changed after the first scoring, "
                      "tuned on the dev split only, and the first scoring's aggregate results were known when they were changed.", section)
        # The note follows the main table at once; the first scoring comes after, built by the same code, compact.
        self.assertLess(section.index("| Mean pack, fresh"), section.index("These are the current rules' numbers"))
        first = section.split("**As first scored, with the rules frozen**", 1)[1]
        table = first_scoring_table(self.page)  # its first table; the baseline of both scorings follows in a table of its own
        self.assertEqual(table[0], "| | UnrealCLI router | BM25 plus generic tools | Router minus that baseline, paired (95% interval) |")
        self.assertEqual(table, report.retrieval_table(self.full.first_scoring(), compact=True))
        self.assertEqual(len(table), 2 + 4)  # pack hit and pack complete on both splits
        router = self.full.routing_fresh_first["variants"][FULL]
        comparison = report.versus_baseline(self.full.routing_fresh_first, "pack_complete")
        self.assertIn(f"| Pack complete, fresh ({router['n']} requests) | {100 * router['pack_complete']:.1f}% |", first)
        self.assertIn(report._paired_cell(comparison), first)
        appendix = self.page.split("\n## Appendix\n", 1)[1]
        self.assertIn("- Second scoring: produced by ucli 0.3.0,", appendix)
        self.assertIn("- First scoring: produced by the rules as they were frozen, before they were revised: ucli 0.3.2,", appendix)
        self.assertIn("(second scoring)", appendix.split("### Ablations", 1)[1].split("###", 1)[0])

    def test_a_first_scoring_with_the_same_version_labels_is_named_by_what_it_was(self) -> None:
        # The version labels were not raised for the revision: then only the hashes tell the scorings apart, and the page says so.
        made = inputs()
        for result in (made.routing_test_first, made.routing_fresh_first):
            result["meta"]["produced_by"].update(ucli_version="0.3.0", lexicon_version=3)
        appendix = report.render(made).split("\n## Appendix\n", 1)[1]
        self.assertIn("- Second scoring: produced by ucli 0.3.0, vocabulary version 3 (sha256 `feed0`);", appendix)
        self.assertIn(
            "- First scoring: produced by the rules as they were frozen, before they were revised (vocabulary sha256 `feed2`). Its files carry the same "
            "version labels as the second scoring's, ucli 0.3.0 and vocabulary version 3, so only the hashes tell the two apart;",
            appendix,
        )
        self.assertNotIn("- First scoring: produced by ucli", appendix)

    def test_the_baseline_is_described_by_its_definition_and_its_change_between_scorings_is_said(self) -> None:
        made = inputs()
        for result in (made.routing_test_first, made.routing_fresh_first):
            result["generic_tools"]["count"] = 11  # as in the real files: the vocabulary grew, and the baseline's generic tools with it
            result["variants"][BM25_PLUS_GENERIC]["pack_chars_mean"] = 5000  # so the baseline's pack was smaller then, and the router's a little larger
        page = report.render(made)
        section = page.split("\n## Retrieval\n", 1)[1].split("\n## What the catalog costs\n", 1)[0]
        now = made.routing_test["generic_tools"]["count"]
        self.assertIn(
            "The baseline to beat is BM25 text search plus the generic tools the vocabulary file names outright (first-step tools such as asset "
            f"search and what is selected, and the catch-all property tools), added to every request; in the second scoring, which the table below reports, that is {now} tools.",
            section,
        )
        # Where the first scoring is shown: the same definition on the router code and vocabulary of that time, its generic tools, its pack and the router's share of it.
        first = section.split("**As first scored, with the rules frozen**", 1)[1]
        self.assertIn(
            "The baseline has the same definition in both scorings, BM25 text search plus the generic tools the vocabulary file names outright, "
            "and each scoring built it with the router code and the vocabulary of its time:",
            first,
        )
        # Its text-search half on its own, in both scorings: that half is the router with the rest switched off, so it moved too.
        then, now_alone = made.routing_test_first["variants"][BM25], made.routing_test["variants"][BM25]
        self.assertIn(
            "The baseline's text-search half is the router with every other part switched off, so it changed with the router's code as well: "
            f"on test, BM25 alone held a correct first tool for {100 * then['pack_hit']:.1f}% of requests with a mean pack of {then['pack_chars_mean']:,} characters "
            f"as first scored, and for {100 * now_alone['pack_hit']:.1f}% with {now_alone['pack_chars_mean']:,} in the second scoring; on fresh, BM25 alone held",
            first,
        )
        rows = [line for line in first.splitlines() if line.startswith(("| As first scored |", "| Second scoring |"))]
        expected = []
        for title, test, fresh in (("As first scored", made.routing_test_first, made.routing_fresh_first), ("Second scoring", made.routing_test, made.routing_fresh)):
            cells = [str(test["generic_tools"]["count"])]
            for result in (test, fresh):
                cells += [f"{result['variants'][BM25_PLUS_GENERIC]['pack_chars_mean']:,}", share_of_baseline(result)]
            expected.append(f"| {title} | " + " | ".join(cells) + " |")
        self.assertEqual(rows, expected)
        self.assertEqual(first_scoring_table(page), report.retrieval_table(made.first_scoring(), compact=True))  # the first table is still the first scoring's
        # The benchmark page says it in full; the README's compact headline quotes both shares,
        # its pilot-less fallback says it in full, and RESULTS names the generic tool counts.
        self.assertIn(
            f"{share_of_baseline(made.routing_test)} of that baseline's ({share_of_baseline(made.routing_test_first)} as first scored; "
            "since then the router's packs got smaller and the baseline's larger: the baseline is built from the router's own text search and vocabulary, "
            "and both were revised between the scorings).",
            page,
        )
        blocks = report.readme_blocks(made)
        self.assertIn(
            f"at {share_of_baseline(made.routing_test)} of the pack size ({share_of_baseline(made.routing_test_first)} as first scored).",
            blocks["HEADLINE"],
        )
        self.assertIn(
            f"As first scored, with the rules frozen and the baseline built with the router code and the vocabulary of that time (11 generic tools, against {now} in the second scoring), "
            "the paired pack hit difference was",
            blocks["RESULTS"],
        )
        # Result files that do not record the generic tools: the counts are left out, never guessed.
        for result in (made.routing_test_first, made.routing_fresh_first):
            del result["generic_tools"]
        page = report.render(made)
        self.assertIn("| As first scored | - | ", page)
        self.assertIn(
            "As first scored, with the rules frozen and the baseline built with the router code and the vocabulary of that time, the paired pack hit difference was",
            report.readme_blocks(made)["RESULTS"],
        )
        # Packs of the same size in both scorings: no direction is claimed, only how the baseline is built.
        for earlier, current in ((made.routing_test_first, made.routing_test), (made.routing_fresh_first, made.routing_fresh)):
            for key in (FULL, BM25_PLUS_GENERIC):
                earlier["variants"][key]["pack_chars_mean"] = current["variants"][key]["pack_chars_mean"]
        self.assertIn("as first scored; the baseline is built from the router's own text search and vocabulary of each scoring).", report.render(made))
        # A scoring that does not record BM25 alone: the sentence about the text-search half is left out.
        for result in (made.routing_test_first, made.routing_fresh_first):
            del result["variants"][BM25]
        self.assertNotIn("The baseline's text-search half", report.render(made))

    def test_without_the_first_scoring_the_page_says_only_that_it_is_not_on_file(self) -> None:
        page = report.render(inputs(routing_test_first=True, routing_fresh_first=True))
        self.assertIn("These are the current rules' numbers: the second scoring of these splits. The first scoring is not on file.", page)
        self.assertNotIn("As first scored", page)
        self.assertNotIn("were known when they were changed", page)
        self.assertNotIn("First scoring:", page)
        self.assertIn("The first scoring, with the rules frozen, is not on file.", report.readme_blocks(inputs(routing_test_first=True, routing_fresh_first=True))["RESULTS"])
        # One file is enough to show what is on hand.
        rows = first_scoring_table(report.render(inputs(routing_fresh_first=True)))
        self.assertTrue(any(row.startswith("| Pack hit, test (") for row in rows))
        self.assertFalse(any(row.startswith("| Pack hit, fresh (") for row in rows))

    def test_held_out_is_said_of_the_end_to_end_tasks_only_when_the_run_is_on_the_test_split(self) -> None:
        made = inputs()
        made.pilot_test["split"] = "dev"
        page = report.render(made)
        self.assertNotIn("held-out", page.split("\n## Retrieval\n", 1)[0].lower())
        self.assertIn("\n### Test tasks\n", page)
        self.assertIn(f"agents doing {len(TASKS)} editor tasks end to end", page)
        self.assertNotIn("held-out", report.readme_blocks(made)["PILOT"].lower())
        self.assertIn("\n### Held-out tasks\n", self.page)

    def test_the_before_and_after_comparison_on_the_same_tasks(self) -> None:
        section = self.page.split("\n### Held-out tasks\n", 1)[1].split("\n### Dev tasks", 1)[0]
        rows = [line for line in section.splitlines() if line.startswith("| Same held-out tasks") or line.startswith("| Before:") or line.startswith("| After:")]
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[1].startswith("| Before: **UnrealCLI route call (before the fixes)**, mean per trial |"))
        self.assertTrue(rows[2].startswith("| After: **UnrealCLI route call**, change against before |"))
        self.assertIn("UnrealCLI route call (before the fixes)** (`route0`): the route call setup as it was before the fixes: the plugin's earlier code and its earlier project instruction", self.page)
        made = inputs()
        made.pilot_test["arms"]["route0"]["trials"] = 0  # the old plugin did not run: no comparison
        self.assertNotIn("| Before:", report.render(made))

    def test_the_pilot_method_reads_its_limits_from_the_runs_settings_and_names_what_scored_each(self) -> None:
        made = inputs()
        made.pilot_test["settings"].update(page_chars=12345, max_calls=77, max_trial_seconds=1500)
        for run in (made.pilot_dev, made.pilot_dev_before):
            run["settings"].update(page_chars=12345, max_calls=77, max_trial_seconds=1500)
        method = report.render(made).split("\n### Method\n", 1)[1].split("\n## Retrieval\n", 1)[0]
        self.assertIn("longer than 12,345 characters arrives in pages", method)
        self.assertIn("A trial is cut off after 77 tool calls or 25 minutes.", method)
        self.assertIn(f"({made.pilot_test['settings']['bootstrap_draws']:,} draws, seed {made.pilot_test['settings']['bootstrap_seed']})", method)
        self.assertIn(f"- held-out tasks: ucli {made.pilot_test['provenance']['ucli_version']}", method)
        # A file scored before results carried settings or provenance: the harness's code stands in, and the page says what is missing.
        for run in (made.pilot_test, made.pilot_dev, made.pilot_dev_before):
            run.pop("settings")
            run.pop("provenance")
        with mock.patch("ucli.bench.pilot.PAGE_CHARS", 23456):
            method = report.render(made).split("\n### Method\n", 1)[1].split("\n## Retrieval\n", 1)[0]
        self.assertIn("longer than 23,456 characters arrives in pages", method)
        self.assertNotIn("cut off after", method)
        self.assertNotIn("draws, seed", method)
        self.assertIn("- held-out tasks: not recorded in the file", method)

    def test_task_names_need_the_flag_and_a_run_on_the_test_split(self) -> None:
        made = inputs()
        self.assertFalse(made.name_tasks())
        made.name_held_out_tasks = True
        self.assertTrue(made.name_tasks())
        page = report.render(made)
        for task in TASKS:
            self.assertIn(f"`{task}`", page.split("\n### Dev tasks", 1)[0])
        made.pilot_test["split"] = "dev"
        self.assertFalse(made.name_tasks())
        for task in TASKS:
            self.assertNotIn(task, report.render(made))

    def test_numbers_in_the_text_match_the_inputs(self) -> None:
        test = self.full.routing_test
        router, base = test["variants"][FULL], test["variants"][BM25_PLUS_GENERIC]
        self.assertIn(f"| Pack hit, test (120 requests) | {100 * router['pack_hit']:.1f}% | {100 * base['pack_hit']:.1f}% | +2.5 points (", self.page)
        # Mean tool counts are printed with the two decimals the result file stores, never rounded again.
        self.assertIn(
            f"| Mean pack, test: characters / tools | {router['pack_chars_mean']:,} / {router['pack_tools_mean']:.2f} | {base['pack_chars_mean']:,} / {base['pack_tools_mean']:.2f} |",
            self.page,
        )
        made = inputs()
        made.routing_fresh["variants"][BM25_PLUS_GENERIC]["pack_tools_mean"] = 26.95
        self.assertIn(" / 26.95 |", report.render(made))
        self.assertIn('how the agents themselves are run is under "Running the agents" in evals/README.md', self.page)
        self.assertIn("--counts-only --out evals/results/validation_test.json", self.page)
        self.assertIn("only the router's pack held a correct first tool for 15 requests, only the baseline's for 12", self.page)
        self.assertIn("all 345 tools were printed and read back by a parser, and 2 came back with a different call shape", self.page)
        self.assertIn(f"| Every tool definition (name, description, input schema) | {catalog()['eager_definitions_chars']:,} |", self.page)
        hook = self.full.pilot_test["arms"]["hook"]
        self.assertIn(f"| **UnrealCLI prompt hook** | {hook['passed']} of {hook['trials']} (", self.page)
        self.assertIn("| 252 of 252 | 613 | 1 | 2 |", self.page)
        self.assertIn("| test | 18.7 / 80.5 | 148.0 / 152.5 | 15 | 13 |", self.page)
        first = self.full.routing_test_first["without_exposed_items"]
        self.assertIn(
            f"Without them (109 requests), in the second scoring, the router's pack hit is 66.1% and the baseline's 62.4%; as first scored, "
            f"{100 * first[FULL]['pack_hit']:.1f}% and {100 * first[BM25_PLUS_GENERIC]['pack_hit']:.1f}%.",
            self.page,
        )

    def test_changing_an_input_number_changes_the_text(self) -> None:
        changes = (
            ("catalog", lambda made: made.catalog.update(tools=999)),
            ("routing", lambda made: made.routing_test["comparisons"][f"{FULL} vs {BM25_PLUS_GENERIC}"]["pack_hit"].update(gained=30)),
            ("pilot", lambda made: made.pilot_test["arms"]["stock"].update(passed=1)),
            ("cost", lambda made: made.costs[0]["arms"]["router-hook"]["5"]["usd_per_task"]["claude-opus-5-5"].update(cached=0.987)),
            ("graph", lambda made: made.graph_check["referencers"].update(live_edges=4321)),
            ("latency", lambda made: made.routing_fresh["hook_latency_ms"].update(p50=333.3)),
            ("strata", lambda made: made.routing_test["strata"]["slice"]["single"].update(pack_hit=0.123)),
        )
        for name, change in changes:
            with self.subTest(name=name):
                made = inputs()
                change(made)
                self.assertNotEqual(report.render(made), self.page)

    def test_no_number_on_the_page_is_typed_by_hand(self) -> None:
        """A line that holds a number but reads the same when every input number differs was typed."""
        with mock.patch("ucli.bench.pilot.PAGE_CHARS", 31337), mock.patch("ucli.gateway.DEFAULT_MAX_RESULT_CHARS", 23456):
            other = set(report.render(inputs(1)).splitlines())
        self.assertIn("**As first scored, with the rules frozen**", self.page)  # every part of the page is checked
        self.assertIn("| Before: ", self.page)
        # Names with digits, and the few numbers the page states as conventions, not results.
        fixed = re.compile(r"(?i:bm25)|95%|95th percentile|1M-token|Opus 5\.5|^#### Run \d+:|\bTask \d+\b|at least \d+ requests")
        typed, in_code = [], False
        for line in self.page.splitlines():
            if line.startswith("```"):
                in_code = not in_code
                continue
            if in_code or line.startswith("| Setup | 1 |"):  # the strip numbers the held-out tasks
                continue
            rest = fixed.sub("", re.sub(r"`[^`]*`", "", line))
            if re.search(r"\d", rest) and line in other:
                typed.append(line)
        self.assertEqual(typed, [])

    def test_every_section_renders_when_its_input_is_missing(self) -> None:
        expectations = {
            "pilot_test": "Not run yet: there is no scored run on the test tasks",
            "routing_test_first": "**As first scored, with the rules frozen**",
            "pilot_dev": "There is no run after the fixes yet",
            "pilot_dev_before": "There is no run from before the fixes to compare with.",
            "routing_test": "| Pack hit, fresh (66 requests) |",
            "routing_dev": "The dev split has not been scored yet.",
            "catalog": "The catalog has not been measured yet.",
            "costs": "The cost model has not been run yet.",
            "graph_check": "### Export integrity: the graph against the live editor\n\nNot checked yet.",
            "agreement": "### Retrieval details",
        }
        for name, expected in expectations.items():
            with self.subTest(missing=name):
                page = report.render(inputs(**{name: True}))
                self.assertIn(expected, page)
                self.assertEqual([line for line in page.splitlines() if line.startswith("## ")], ["## End to end", "## Retrieval", "## What the catalog costs", "## Appendix"])
        self.assertNotIn("Held-out test split", report.render(inputs(routing_test=True)))  # only a split that exists is named
        self.assertIn("No end-to-end run has been scored yet", report.render(inputs(pilot_test=True, pilot_dev=True, pilot_dev_before=True)))
        both_dev_gone = report.render(inputs(pilot_dev=True, pilot_dev_before=True))
        self.assertIn("No run on dev tasks has been scored yet", both_dev_gone)
        self.assertNotIn("developed on the dev tasks", both_dev_gone)

    def test_nothing_at_all_still_renders_honest_lines(self) -> None:
        page = report.render(report.ReportInputs())
        for line in ("No end-to-end run has been scored yet", "Retrieval has not been scored yet.", "The catalog has not been measured yet.", "The cost model has not been run yet.", "Not checked yet.", "Not measured yet."):
            self.assertIn(line, page)
        self.assertIn("nothing yet", page.split("\n## End to end", 1)[0])

    def test_task_ids_are_numbered_by_default(self) -> None:
        for task in TASKS:
            self.assertNotIn(task, self.page)
        strip = [line for line in self.page.splitlines() if line.startswith("| **UnrealCLI prompt hook** | ✓") or line.startswith("| **UnrealCLI prompt hook** | ✗")]
        self.assertEqual(len(strip), 1)
        self.assertEqual(strip[0].count("|") - 2, len(TASKS))


# -- figures and the command ----------------------------------------------------------------------


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ucli_report_page_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        made = inputs()
        files = {
            "catalog_ue91.json": made.catalog, "routing_test.json": made.routing_test, "routing_fresh.json": made.routing_fresh, "routing_dev.json": made.routing_dev,
            "first_test.json": made.routing_test_first, "first_fresh.json": made.routing_fresh_first,
            "cost_a.json": made.costs[0], "graph.json": made.graph_check, "agreement.json": made.agreement,
            "pilot_test.json": made.pilot_test, "pilot_dev.json": made.pilot_dev, "pilot_dev_before.json": made.pilot_dev_before,
        }
        self.results = os.path.join(self.dir, "results")
        os.makedirs(self.results)
        for name, data in files.items():
            with open(os.path.join(self.results, name), "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        os.makedirs(os.path.join(self.dir, "docs"))
        self.page = os.path.join(self.dir, "docs", "benchmarks.md")

    def run_report(self, *extra: str) -> str:
        from ucli import cli

        def path(name: str) -> str:
            return os.path.join(self.results, name)

        argv = [
            "bench", "report", "--catalog", path("catalog_ue91.json"), "--routing-test", path("routing_test.json"), "--routing-fresh", path("routing_fresh.json"),
            "--routing-dev", path("routing_dev.json"), "--routing-test-first", path("first_test.json"), "--routing-fresh-first", path("first_fresh.json"),
            "--cost", path("cost_a.json"), "--agreement", path("agreement.json"), "--graph-check", path("graph.json"),
            "--pilot-test", path("pilot_test.json"), "--pilot-dev", path("pilot_dev.json"), "--pilot-dev-before", path("pilot_dev_before.json"),
            # Not written by setUp: without this the command would read the repository's own long-session result.
            "--pilot-long-test", path("pilot_long_test.json"), "--out", self.page, *extra,
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(argv), 0)
        return out.getvalue()

    def read(self, path: str) -> str:
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()

    def test_without_figures_the_page_has_no_images(self) -> None:
        printed = self.run_report()
        page = self.read(self.page)
        self.assertNotIn("<img", page)
        self.assertNotIn("\r\n", page)
        self.assertIn(f"wrote {self.page}", printed)
        self.assertEqual(first_scoring_table(page), report.retrieval_table(inputs().first_scoring(), compact=True))  # read through the new arguments

    def test_missing_first_scoring_files_are_named_and_left_out(self) -> None:
        printed = self.run_report("--routing-test-first", os.path.join(self.dir, "absent_test.json"), "--routing-fresh-first", os.path.join(self.dir, "absent_fresh.json"))
        self.assertIn("skipped:", printed)
        self.assertIn("absent_test.json not found", printed)
        self.assertIn("The first scoring is not on file.", self.read(self.page))

    def test_held_out_task_names_are_shown_only_when_asked(self) -> None:
        figures = os.path.join(self.dir, "docs", "figures")
        self.run_report("--name-held-out-tasks", "--figures", figures)
        page = self.read(self.page)
        with open(os.path.join(figures, "pilot_test_tasks.svg"), encoding="utf-8") as handle:
            svg = handle.read()
        for task in TASKS:
            self.assertIn(f"`{task}`", page)
            self.assertIn(task, svg)

    def test_figures_are_drawn_and_embedded_next_to_their_sections_with_their_own_alt_text(self) -> None:
        printed = self.run_report("--figures", os.path.join(self.dir, "docs", "figures"))
        page = self.read(self.page)
        self.assertIn("figures in", printed)
        links = re.findall(r'<img src="([^"]+)" alt="([^"]*)">', page)
        self.assertTrue(links)
        for link, _alt in links:
            self.assertTrue(link.startswith("figures/") and link.endswith(".svg"), link)
            self.assertTrue(os.path.isfile(os.path.join(self.dir, "docs", *link.split("/"))), link)
        self.assertNotIn("figures/social_card.svg", page)  # drawn for the launch post, not part of the page
        sections = {
            "figures/pilot_test_arms.svg": "### Held-out tasks",
            "figures/pilot_dev_arms.svg": "### Dev tasks",
            "figures/pack_quality_test.svg": "## Retrieval",
            "figures/catalog_sizes.svg": "## What the catalog costs",
            "figures/recall_at_k_test.svg": "### Ablations",
        }
        for link, heading in sections.items():
            with self.subTest(link=link):
                before = page.split(f'<img src="{link}"', 1)[0]
                self.assertEqual(max((h for h in sections.values() if h in before), key=before.rfind), heading)
        # The held-out figures number their tasks; the alt text is the figure's own description.
        with open(os.path.join(self.dir, "docs", "figures", "pilot_test_tasks.svg"), encoding="utf-8") as handle:
            svg = handle.read()
        for task in TASKS:
            self.assertNotIn(task, svg)
        description = re.search(r"<desc[^>]*>(.*?)</desc>", svg, re.S).group(1)
        alt = dict((link, alt) for link, alt in links)["figures/pilot_test_tasks.svg"]
        self.assertEqual(html.unescape(" ".join(description.split())), html.unescape(alt))

    def test_the_readme_blocks_are_replaced_between_their_markers_only(self) -> None:
        readme = os.path.join(self.dir, "README.md")
        outside = ["# Title\r\n\r\nFirst paragraph, kept exactly.\r\n\r\n", "\r\n\r\nMiddle text 12345.\r\n", "\r\nAfter.\r\n", "\r\n", "\r\nThe end, no newline"]
        markers = [f"<!-- {name}:BEGIN -->\r\nold {name}\r\n<!-- {name}:END -->" for name in ("HEADLINE", "PILOT", "CATALOG", "RESULTS")]
        text = outside[0] + markers[0] + outside[1] + markers[1] + outside[2] + markers[2] + outside[3] + markers[3] + outside[4]
        with open(readme, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        printed = self.run_report("--readme", readme)
        self.assertIn("updated the generated blocks", printed)
        self.assertNotIn("skipped blocks", printed)
        after = self.read(readme)
        for piece in outside:
            self.assertIn(piece, after)
        for name in report.README_BLOCKS:
            self.assertNotIn(f"old {name}", after)
        self.assertEqual(after.count("\n"), after.count("\r\n"))  # the file's own line endings are kept
        self.assertTrue(after.startswith(outside[0]) and after.endswith(outside[4]))
        with contextlib.redirect_stdout(io.StringIO()):  # the folder has no long-session result, and the loader says so
            loaded = report.load_inputs(argparse_namespace(self.results))
        blocks = report.readme_blocks(loaded)
        self.assertIn(blocks["PILOT"].replace("\n", "\r\n"), after)

    def test_a_block_without_markers_is_skipped_and_named(self) -> None:
        readme = os.path.join(self.dir, "README.md")
        text = "Intro\n<!-- CATALOG:BEGIN -->\nold\n<!-- CATALOG:END -->\nOutro\n"
        with open(readme, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        printed = self.run_report("--readme", readme)
        self.assertIn("skipped blocks whose markers are not in", printed)
        self.assertIn("HEADLINE, PILOT, RESULTS", printed)
        after = self.read(readme)
        self.assertTrue(after.startswith("Intro\n<!-- CATALOG:BEGIN -->\nMeasured on Unreal Engine"))
        self.assertTrue(after.endswith("<!-- CATALOG:END -->\nOutro\n"))
        unchanged = os.path.join(self.dir, "plain.md")
        with open(unchanged, "w", encoding="utf-8", newline="") as handle:
            handle.write("no markers at all\n")
        self.assertEqual(report.update_readme(unchanged, inputs()), ([], list(report.README_BLOCKS)))
        self.assertEqual(self.read(unchanged), "no markers at all\n")

    def test_live_long_is_auto_loaded_from_results_folder_when_present_and_skipped_when_absent(self) -> None:
        self.run_report()
        self.assertNotIn("### Live Claude Code long-task case study", self.read(self.page))
        live_path = os.path.join(self.results, "live_long_task_ue59.json")
        with open(live_path, "w", encoding="utf-8") as handle:
            json.dump(live_long(0), handle)
        readme = os.path.join(self.dir, "README.md")
        with open(readme, "w", encoding="utf-8", newline="") as handle:
            handle.write("<!-- HEADLINE:BEGIN -->\nold\n<!-- HEADLINE:END -->\n")
        self.run_report("--readme", readme)
        page = self.read(self.page)
        self.assertIn("### Live Claude Code long-task case study", page)
        self.assertIn("`9.5.0-71000`", page)
        self.assertIn("**Live Claude Code case study**", self.read(readme))


def argparse_namespace(results: str) -> Any:
    """The arguments the command builds, for the inputs in a results folder."""
    import argparse

    def path(name: str) -> str:
        return os.path.join(results, name)

    return argparse.Namespace(
        catalog=path("catalog_ue91.json"), routing_test=path("routing_test.json"), routing_fresh=path("routing_fresh.json"), routing_dev=path("routing_dev.json"),
        routing_test_first=path("first_test.json"), routing_fresh_first=path("first_fresh.json"),
        cost=[path("cost_a.json")], agreement=path("agreement.json"), graph_check=path("graph.json"),
        pilot_test=path("pilot_test.json"), pilot_dev=path("pilot_dev.json"), pilot_dev_before=path("pilot_dev_before.json"),
        pilot_long_test=path("pilot_long_test.json"), name_held_out_tasks=False,
    )


def long_sessions(v: int = 0) -> dict[str, Any]:
    """Minimal scored long-session dict shaped like ``pilot_long.score_sessions`` (two versions share no number)."""
    runs = 2 + v
    size = 3 + v
    return {
        "kind": "sessions",
        "split": "test",
        "baseline": "stock",
        "arms_order": ["stock", "hook", "gateway"],
        "arms": {"stock": {"sessions": runs}, "hook": {"sessions": runs}, "gateway": {"sessions": runs}},
        "sessions": [{"parts": size}],
        "paired_vs_baseline": {
            "hook": {
                "sessions": runs,
                "session_metrics": {
                    "session_context_tokens": {"relative": -0.15 - 0.04 * v},
                    "cost_usd": {"relative": -0.24 + 0.05 * v},
                },
            },
            "gateway": {
                "sessions": runs,
                "session_metrics": {
                    "session_context_tokens": {"relative": -0.22 - 0.03 * v},
                    "cost_usd": {"relative": -0.12 - 0.05 * v},
                },
            },
        },
    }


def live_long(v: int = 0) -> dict[str, Any]:
    """Invented live Claude Code long-task case study shaped like ``live_long_task_ue59.json`` (v=0 and v=1 share no numbers)."""
    checks = 14 + 3 * v
    subsystems = [f"sub_{i}" for i in range(6 + v)]
    floor = 5100 + 700 * v
    return {
        "benchmark": f"Invented Stage {v}",
        "task_id": f"invented-stage-{v}",
        "task_path": f"evals/tasks/live_long/invented-stage-{v}",
        "kind": "live_long_case_study",
        "date": f"2026-1{1 + v}-0{2 + v}",
        "n_runs": 1 + v,
        "subsystems": subsystems,
        "checks_total": checks,
        "engine_version": f"9.{5 + v}.0-7100{v}",
        "engine_version_full": f"9.{5 + v}.0-7100{v}+++Invented+Release-9.{5 + v}",
        "catalog": {
            "stock_toolsets": 110 + 7 * v,
            "stock_tools": 2100 + 131 * v,
            "indexed_toolsets": 111 + 7 * v,
            "indexed_tools": 2102 + 131 * v,
            "assets": 211 + 19 * v,
            "level_actors": 53 + 11 * v,
            "skills": 71 + 9 * v,
        },
        "client": {
            "name": "Claude Code",
            "version": f"2.{1 + v}.{301 + 17 * v}",
            "invocation": f'claude -p --model claude-opus-5-5 --effort {"high" if v == 0 else "max"} --tools ""',
        },
        "model": "claude-opus-5-5",
        "effort": "high" if v == 0 else "max",
        "price_source": f"Invented list prices, cached 202{6 + v}-0{1 + v}-01",
        "arms_order": ["stock", "gateway", "gateway_hook"],
        "baseline": "stock",
        "shared_start_floor_tokens": floor,
        "controls": {
            "noop": {"passed_all": False, "checks_passed": v, "checks_total": checks},
            "reference": {"passed_all": True, "checks_passed": checks, "checks_total": checks},
        },
        "provenance": {
            "ucli_version": f"0.{3 + v}.{v}",
            "lexicon_version": 3 + v,
            "lexicon_sha256_16": f"aaaa0000bbbb000{v}",
            "git_commit": f"abc123{v}",
            "ucli_wheel_version": f"0.{3 + v}.{v}",
        },
        "arms": {
            "stock": {
                "arm": "stock",
                "label": "Unreal tool search (stock)",
                "transport": "http",
                "mcp_server_name": "unreal-mcp",
                "exposed_tool_count": 4 + v,
                "hook_enabled": False,
                "grade": {"passed_all": True, "checks_passed": checks, "checks_total": checks, "failed_checks": []},
                "timing": {"wall_seconds": 172.4 + 21.3 * v, "claude_duration_ms": 171000 + 21000 * v, "claude_api_ms": 168000 + 20000 * v, "ue_boot_seconds": 12.1 + v},
                "turns": {"api_turns": 38 + 5 * v, "claude_num_turns": 41 + 6 * v, "context_drops": v},
                "tool_calls": {
                    "total": 42 + 7 * v,
                    "errors": 9 + 3 * v,
                    "by_mcp_tool": {"list_toolsets": 1 + v, "describe_toolsets": 4 + v, "describe_tools": 2 + v, "route": 0, "find_tools": 0, "where_used": 0, "depends_on": 0, "more": 0, "call_tool": 35 + 4 * v},
                    "call_tool_python_calls": 28 + 3 * v,
                    "call_tool_native_calls": 7 + v,
                    "call_tool_ucli_plugin_calls": 0,
                },
                "result_chars": {
                    "engine_discovery_chars": 115200 + 13400 * v,
                    "ucli_discovery_chars": 0,
                    "total_discovery_chars": 115200 + 13400 * v,
                    "non_discovery_chars": 48100 + 4200 * v,
                    "total_result_chars": 163300 + 17600 * v,
                    "discovery_share": 0.7054 + 0.011 * v,
                    "gateway_budget_cuts": 0,
                    "gateway_budget_omitted_chars": 0,
                },
                "tokens": {
                    "prompt_tokens_processed": 2210000 + 310000 * v,
                    "output_tokens": 20400 + 3100 * v,
                    "first_prompt_tokens": floor,
                    "peak_prompt_tokens": 92500 + 11000 * v,
                    "last_prompt_tokens": 92500 + 11000 * v,
                    "shared_start_floor_tokens": floor,
                    "setup_upfront_tokens": 0,
                    "task_context_added_tokens": 87400 + 10300 * v,
                },
                "cost_usd": {"claude_reported_usd": 1.64 + 0.31 * v, "list_price_5m_cache_usd": 1.37 + 0.27 * v, "list_price_1h_cache_usd": 1.64 + 0.31 * v},
                "hook": {"fired": False, "elapsed_ms": None, "additional_context_chars": 0, "stdout_chars": 0, "tools_injected": 0, "new_tools_injected": 0, "exit_code": None, "outcome": None},
            },
            "gateway": {
                "arm": "gateway",
                "label": "UnrealCLI gateway",
                "transport": "stdio",
                "mcp_server_name": "unrealcli",
                "exposed_tool_count": 9 + v,
                "hook_enabled": False,
                "grade": {"passed_all": True, "checks_passed": checks, "checks_total": checks, "failed_checks": []},
                "timing": {"wall_seconds": 124.2 + 15.1 * v, "claude_duration_ms": 123000 + 15000 * v, "claude_api_ms": 120000 + 14000 * v, "ue_boot_seconds": 10.4 + v},
                "turns": {"api_turns": 24 + 4 * v, "claude_num_turns": 26 + 4 * v, "context_drops": 0},
                "tool_calls": {
                    "total": 25 + 4 * v,
                    "errors": 2 + v,
                    "by_mcp_tool": {"list_toolsets": 0, "describe_toolsets": 0, "describe_tools": 2 + v, "route": 1 + v, "find_tools": 3 + v, "where_used": 0, "depends_on": 0, "more": 0, "call_tool": 19 + v},
                    "call_tool_python_calls": 17 + v,
                    "call_tool_native_calls": 2,
                    "call_tool_ucli_plugin_calls": 0,
                },
                "result_chars": {
                    "engine_discovery_chars": 2610 + 410 * v,
                    "ucli_discovery_chars": 16200 + 2100 * v,
                    "total_discovery_chars": 18810 + 2510 * v,
                    "non_discovery_chars": 14900 + 1700 * v,
                    "total_result_chars": 33710 + 4210 * v,
                    "discovery_share": 0.558 + 0.013 * v,
                    "gateway_budget_cuts": v,
                    "gateway_budget_omitted_chars": 500 * v,
                },
                "tokens": {
                    "prompt_tokens_processed": 541000 + 82000 * v,
                    "output_tokens": 14700 + 1900 * v,
                    "first_prompt_tokens": floor + 1310 + 220 * v,
                    "peak_prompt_tokens": 37900 + 4900 * v,
                    "last_prompt_tokens": 37900 + 4900 * v,
                    "shared_start_floor_tokens": floor,
                    "setup_upfront_tokens": 1310 + 220 * v,
                    "task_context_added_tokens": 32800 + 4200 * v,
                },
                "cost_usd": {"claude_reported_usd": 0.71 + 0.14 * v, "list_price_5m_cache_usd": 0.59 + 0.12 * v, "list_price_1h_cache_usd": 0.71 + 0.14 * v},
                "hook": {"fired": False, "elapsed_ms": None, "additional_context_chars": 0, "stdout_chars": 0, "tools_injected": 0, "new_tools_injected": 0, "exit_code": None, "outcome": None},
            },
            "gateway_hook": {
                "arm": "gateway_hook",
                "label": "UnrealCLI gateway + prompt hook",
                "transport": "stdio",
                "mcp_server_name": "unrealcli",
                "exposed_tool_count": 9 + v,
                "hook_enabled": True,
                "grade": {"passed_all": True, "checks_passed": checks, "checks_total": checks, "failed_checks": []},
                "timing": {"wall_seconds": 116.8 + 14.7 * v, "claude_duration_ms": 116000 + 14000 * v, "claude_api_ms": 113000 + 13000 * v, "ue_boot_seconds": 10.9 + v},
                "turns": {"api_turns": 21 + 5 * v, "claude_num_turns": 22 + 5 * v, "context_drops": 0},
                "tool_calls": {
                    "total": 20 + 5 * v,
                    "errors": 3 + 2 * v,
                    "by_mcp_tool": {"list_toolsets": 0, "describe_toolsets": 1 + v, "describe_tools": 1 + v, "route": 0, "find_tools": 2 + v, "where_used": 0, "depends_on": 0, "more": 0, "call_tool": 16 + 2 * v},
                    "call_tool_python_calls": 15 + v,
                    "call_tool_native_calls": 1 + v,
                    "call_tool_ucli_plugin_calls": 0,
                },
                "result_chars": {
                    "engine_discovery_chars": 4910 + 730 * v,
                    "ucli_discovery_chars": 8410 + 1320 * v,
                    "total_discovery_chars": 13320 + 2050 * v,
                    "non_discovery_chars": 15900 + 2100 * v,
                    "total_result_chars": 29220 + 4150 * v,
                    "discovery_share": 0.4559 + 0.015 * v,
                    "gateway_budget_cuts": 0,
                    "gateway_budget_omitted_chars": 0,
                },
                "tokens": {
                    "prompt_tokens_processed": 512000 + 71000 * v,
                    "output_tokens": 13900 + 2300 * v,
                    "first_prompt_tokens": floor + 3720 + 510 * v,
                    "peak_prompt_tokens": 35800 + 4300 * v,
                    "last_prompt_tokens": 35800 + 4300 * v,
                    "shared_start_floor_tokens": floor,
                    "setup_upfront_tokens": 3720 + 510 * v,
                    "task_context_added_tokens": 30700 + 3600 * v,
                },
                "cost_usd": {"claude_reported_usd": 0.65 + 0.13 * v, "list_price_5m_cache_usd": 0.55 + 0.11 * v, "list_price_1h_cache_usd": 0.65 + 0.13 * v},
                "hook": {"fired": True, "elapsed_ms": 341.0 + 52.0 * v, "additional_context_chars": 5810 + 610 * v, "stdout_chars": 5990 + 610 * v, "tools_injected": 15 + 3 * v, "new_tools_injected": 15 + 2 * v, "exit_code": 0, "outcome": "success"},
            },
        },
        "vs_stock": {
            "gateway": {
                "checks_delta": 0,
                "wall_seconds_rel": -0.2796 - 0.03 * v,
                "api_turns_rel": -0.3684 - 0.03 * v,
                "claude_num_turns_rel": -0.3659 - 0.03 * v,
                "tool_calls_rel": -0.4048 - 0.03 * v,
                "total_discovery_chars_rel": -0.8367 - 0.02 * v,
                "total_result_chars_rel": -0.7936 - 0.02 * v,
                "peak_prompt_tokens_rel": -0.5903 - 0.02 * v,
                "task_context_added_tokens_rel": -0.6247 - 0.03 * v,
                "prompt_tokens_processed_rel": -0.7552 - 0.02 * v,
                "output_tokens_rel": -0.2794 - 0.03 * v,
                "cost_reported_rel": -0.5671 - 0.03 * v,
                "cost_5m_list_rel": -0.5693 - 0.03 * v,
            },
            "gateway_hook": {
                "checks_delta": 0,
                "wall_seconds_rel": -0.3225 - 0.03 * v,
                "api_turns_rel": -0.4474 - 0.03 * v,
                "claude_num_turns_rel": -0.4634 - 0.03 * v,
                "tool_calls_rel": -0.5238 - 0.03 * v,
                "total_discovery_chars_rel": -0.8844 - 0.02 * v,
                "total_result_chars_rel": -0.8211 - 0.02 * v,
                "peak_prompt_tokens_rel": -0.6130 - 0.02 * v,
                "task_context_added_tokens_rel": -0.6487 - 0.03 * v,
                "prompt_tokens_processed_rel": -0.7683 - 0.02 * v,
                "output_tokens_rel": -0.3186 - 0.03 * v,
                "cost_reported_rel": -0.6037 - 0.03 * v,
                "cost_5m_list_rel": -0.5985 - 0.03 * v,
            },
        },
    }


class ReadmeBlockTests(unittest.TestCase):
    def test_a_block_whose_data_is_missing_is_one_honest_line(self) -> None:
        blocks = report.readme_blocks(report.ReportInputs())
        self.assertEqual(set(blocks), set(report.README_BLOCKS))
        for name, text in blocks.items():
            with self.subTest(block=name):
                self.assertEqual(len(text.splitlines()), 1, text)
                self.assertRegex(text, r"not been|Nothing has been")

    def test_the_headline_comes_from_the_held_out_pilot_when_it_exists(self) -> None:
        made = inputs()
        with_pilot = report.readme_blocks(made)["HEADLINE"]
        self.assertTrue(with_pilot.startswith("| Against Unreal tool search (Claude Opus 5.5, "))
        self.assertIn("| **UnrealCLI gateway** | **UnrealCLI prompt hook** | **UnrealCLI route call** |", with_pilot)
        self.assertIn("| **6 held-out tasks: passed** |", with_pilot)
        self.assertIn("| **6 held-out tasks: context added** |", with_pilot)
        self.assertIn("| **6 held-out tasks: cost (list prices)** |", with_pilot)
        self.assertIn("total)", with_pilot)
        self.assertIn("**Offline retrieval** (120 untuned test requests, second scoring): tied BM25 + generic tools on pack hit", with_pilot)
        self.assertIn("[benchmarks.md](docs/benchmarks.md)", with_pilot)
        self.assertNotIn("—", with_pilot)
        self.assertNotIn("has not been run yet", with_pilot)
        without = report.readme_blocks(inputs(pilot_test=True))["HEADLINE"]
        self.assertTrue(without.startswith("- **Retrieval, second scoring, 120 test requests the rules were not tuned on** (the rules were revised on the dev split after a first scoring"))
        self.assertIn("- **End to end:** the pilot on the test tasks has not been run yet.", without)
        self.assertLessEqual(len([line for line in without.splitlines() if line.startswith("- ")]), 5)
        self.assertNotIn("held-out", without)

    def test_the_headline_table_shows_long_sessions_flags_ns_and_handles_missing_parts(self) -> None:
        made = inputs()
        made.pilot_long_test = long_sessions(0)
        # Force hook cost interval to straddle zero, and gateway cost interval to exclude zero.
        made.pilot_test["paired_vs_baseline"]["hook"]["metrics"]["cost_usd"]["interval"] = [-0.15, 0.04]
        made.pilot_test["paired_vs_baseline"]["gateway"]["metrics"]["cost_usd"]["interval"] = [-0.30, -0.10]
        made.pilot_test["paired_vs_baseline"]["route"]["metrics"]["cost_usd"]["interval"] = [-0.25, -0.05]
        for arm in ("gateway", "hook", "route"):
            made.pilot_test["paired_vs_baseline"][arm]["metrics"]["task_context_tokens"]["interval"] = [-12000, -4000]
        block = report.readme_blocks(made)["HEADLINE"]
        self.assertIn("| **3-task session (2 runs): context / cost** | -22% / -12% | -15% / -24% | - |", block)
        self.assertIn("(n.s.)", block)
        self.assertIn("(n.s.) = 95% bootstrap interval includes zero.", block)
        self.assertIn("Long-session figures are means over 2 sessions per setup (no interval).", block)
        # When every interval excludes zero, (n.s.) disappears from cells and footnote alike.
        made.pilot_test["paired_vs_baseline"]["hook"]["metrics"]["cost_usd"]["interval"] = [-0.20, -0.02]
        self.assertNotIn("(n.s.)", report.readme_blocks(made)["HEADLINE"])
        # Non-test pilot never claims "held-out".
        made.pilot_test["split"] = "dev"
        self.assertNotIn("held-out", report.readme_blocks(made)["HEADLINE"].lower())
        # Retrieval verdicts follow the paired interval (ahead / behind / missing retrieval).
        ahead = inputs()
        ahead.routing_test["comparisons"][f"{FULL} vs {BM25_PLUS_GENERIC}"]["pack_hit"].update(gained=30, lost=2)
        self.assertIn("beat BM25 + generic tools on pack hit", report.readme_blocks(ahead)["HEADLINE"])
        behind = inputs()
        behind.routing_test["comparisons"][f"{FULL} vs {BM25_PLUS_GENERIC}"]["pack_hit"].update(gained=2, lost=30)
        self.assertIn("trailed BM25 + generic tools on pack hit", report.readme_blocks(behind)["HEADLINE"])
        no_first = inputs(routing_test_first=True, routing_fresh_first=True)
        self.assertNotIn("as first scored", report.readme_blocks(no_first)["HEADLINE"])
        no_retrieval = inputs(routing_test=True, routing_fresh=True)
        self.assertNotIn("Offline retrieval", report.readme_blocks(no_retrieval)["HEADLINE"])
        self.assertIn("[benchmarks.md](docs/benchmarks.md)", report.readme_blocks(no_retrieval)["HEADLINE"])
        # Missing paired baseline falls back cleanly to summary bullets.
        no_paired = inputs()
        no_paired.pilot_test["paired_vs_baseline"] = {}
        self.assertTrue(report.readme_blocks(no_paired)["HEADLINE"].startswith("- **Tasks passed**"))

    def test_no_number_in_readme_headline_is_typed_by_hand(self) -> None:
        first_in, second_in = inputs(0), inputs(1)
        first_in.pilot_long_test = long_sessions(0)
        second_in.pilot_long_test = long_sessions(1)
        first = report.readme_blocks(first_in)["HEADLINE"]
        other = set(report.readme_blocks(second_in)["HEADLINE"].splitlines())
        fixed = re.compile(r"(?i:bm25)|95%|Opus 5\.5")
        typed = [line for line in first.splitlines() if re.search(r"\d", fixed.sub("", line)) and line in other]
        self.assertEqual(typed, [])

    def test_results_has_the_retrieval_table_and_says_the_cost_is_modeled(self) -> None:
        made = inputs()
        text = report.readme_blocks(made)["RESULTS"]
        self.assertTrue(text.startswith("Second scoring, with the current rules, of requests they were not tuned on."))
        self.assertNotIn("held-out", text)
        self.assertIn("| Pack hit, test (120 requests) |", text)
        self.assertIn("Router minus that baseline, paired (95% interval)", text)
        self.assertIn("Every paired interval includes zero", text)
        first = [report._paired_cell(report.versus_baseline(made.routing_test_first, "pack_hit")), report._paired_cell(report.versus_baseline(made.routing_fresh_first, "pack_hit"))]
        counts = f"({made.routing_test_first['generic_tools']['count']} generic tools, against {made.routing_test['generic_tools']['count']} in the second scoring)"
        self.assertIn(
            f"As first scored, with the rules frozen and the baseline built with the router code and the vocabulary of that time {counts}, the paired pack hit difference was "
            f"{first[0]} on test and {first[1]} on fresh.",
            text,
        )
        self.assertIn("**Modeled, not measured:** a cost model, run with the current rules, priced all", text)
        self.assertEqual(text.count("Modeled"), 1)
        made.routing_test["comparisons"][f"{FULL} vs {BM25_PLUS_GENERIC}"]["pack_hit"].update(gained=40, lost=2)
        self.assertNotIn("Every paired interval includes zero", report.readme_blocks(made)["RESULTS"])

    def test_the_pilot_block_is_the_held_out_table(self) -> None:
        made = inputs()
        block = report.readme_blocks(made)["PILOT"]
        self.assertTrue(block.startswith("| Setup | Tasks passed (95% interval) |"))
        self.assertIn("[benchmarks.md](docs/benchmarks.md#end-to-end)", block)
        self.assertEqual(report.readme_blocks(inputs(pilot_test=True))["PILOT"].count("\n"), 0)


class LiveLongCaseStudyTests(unittest.TestCase):
    def test_absent_live_long_renders_cleanly_without_the_subsection_or_headline_line(self) -> None:
        made = inputs()
        self.assertIsNone(made.live_long)
        self.assertEqual(report.live_long_section(None), [])
        self.assertEqual(report.live_long_section({}), [])
        self.assertNotIn("### Live Claude Code long-task case study", report.render(made))
        self.assertNotIn("Live Claude Code case study", report.readme_blocks(made)["HEADLINE"])

    def test_present_live_long_renders_subsection_in_order_with_all_metrics_and_limits(self) -> None:
        made = inputs()
        made.pilot_long_test = long_sessions(0)
        made.live_long = live_long(0)
        page = report.render(made)
        self.assertEqual(page.count("### Live Claude Code long-task case study"), 1)
        self.assertLess(page.index("### Held-out tasks"), page.index("### Live Claude Code long-task case study"))
        self.assertLess(page.index("### Live Claude Code long-task case study"), page.index("### Dev tasks"))
        self.assertNotIn("—", page)

        section = page.split("### Live Claude Code long-task case study", 1)[1].split("\n### ", 1)[0]
        for expected in (
            "`9.5.0-71000`",
            "111 toolsets / 2,102 tools indexed",
            "Claude Code `2.1.301`",
            "`claude-opus-5-5`",
            "`--effort high`",
            '`--tools ""`',
            "6 subsystems",
            "14-check headless reload script validated at 0/14 (noop) and 14/14 (reference)",
            "`N = 1`",
            "| Metric | Unreal tool search (stock) | **UnrealCLI gateway** | **UnrealCLI gateway + prompt hook** |",
            "| Grade (checks passed) | 14/14 | 14/14 | 14/14 |",
            "| Wall time | 172.4 s | 124.2 s (-28%) | 116.8 s (-32%) |",
            "| API turns | 38 | 24 (-37%) | 21 (-45%) |",
            "| MCP calls (errors) | 42 (9) | 25 (2; -40%) | 20 (3; -52%) |",
            "| Discovery chars | 115,200 | 18,810 (-84%) | 13,320 (-88%) |",
            "| Total result chars | 163,300 | 33,710 (-79%) | 29,220 (-82%) |",
            "| Peak prompt tokens | 92,500 | 37,900 (-59%) | 35,800 (-61%) |",
            "| Context added (tokens) | 87,400 | 32,800 (-62%) | 30,700 (-65%) |",
            "| Total processed prompt tokens | 2,210,000 | 541,000 (-76%) | 512,000 (-77%) |",
            "| Output tokens | 20,400 | 14,700 (-28%) | 13,900 (-32%) |",
            "| Claude reported cost (1h cache) | $1.64 | $0.71 (-57%) | $0.65 (-60%) |",
            "| List-price cost (5m cache) | $1.37 | $0.59 (-57%) | $0.55 (-60%) |",
            "| **UnrealCLI gateway + prompt hook** | 0 | 1 | 1 | 0 | 2 | 16 (15 / 1) | 4,910 | 8,410 | 45.6% |",
            "Live `UserPromptSubmit` hook (`UCLI_HOOK_LOG`) under UnrealCLI gateway + prompt hook: fired once (exit `0`, `success`) in 341 ms, injecting 5,810 characters of `additionalContext` (5,990 stdout characters) covering 15 tools (15 new)",
            "**Limits of this case study**",
            "**Single run per setup (`N = 1`).**",
            "Unreal tool search (stock) hit 9 tool errors",
            "whereas the catalog and pilot runs above used Unreal Engine `9.1.0-42420+++Invented+Release-9.1`",
            "5,100 tokens here vs ",
            "`invented-stage-0` is a single AI-written task",
            "Provenance: ucli 0.3.0, vocabulary version 3 (sha256 `aaaa0000bbbb0000`), commit `abc1230`.",
        ):
            self.assertIn(expected, section)

        # Headline block gets one crisp N=1 line below the table footnote.
        headline = report.readme_blocks(made)["HEADLINE"]
        self.assertIn("**Live Claude Code case study** (6-subsystem task, N = 1 per setup, UE `9.5.0-71000`, pure MCP):", headline)
        self.assertIn("all 3 setups passed 14/14 checks", headline)
        self.assertIn("-65% context added, -60% cost ($1.64 -> $0.65), -32% wall time", headline)
        self.assertIn("[details](docs/benchmarks.md#live-claude-code-long-task-case-study)", headline)
        self.assertLess(headline.index("*Paired change against"), headline.index("**Live Claude Code case study**"))
        self.assertLess(headline.index("**Live Claude Code case study**"), headline.index("**Offline retrieval**"))
        self.assertNotIn("—", headline)

        # Page top summary includes the live case study bullet without dropping retrieval.
        points = report.headline_points(made)
        self.assertTrue(any(p.startswith("**Live Claude Code case study**") for p in points))
        self.assertTrue(any(p.startswith("**Retrieval, second scoring") for p in points))

    def test_no_number_in_live_long_page_or_headline_is_typed_by_hand(self) -> None:
        first_in = inputs(0)
        first_in.live_long = live_long(0)
        with mock.patch("ucli.bench.pilot.PAGE_CHARS", 31337), mock.patch("ucli.gateway.DEFAULT_MAX_RESULT_CHARS", 23456):
            second_in = inputs(1)
            second_in.live_long = live_long(1)
            other_page = set(report.render(second_in).splitlines())
        first_page = report.render(first_in)
        fixed = re.compile(r"(?i:bm25)|95%|95th percentile|1M-token|Opus 5\.5|^#### Run \d+:|\bTask \d+\b|at least \d+ requests")
        typed_page, in_code = [], False
        for line in first_page.splitlines():
            if line.startswith("```"):
                in_code = not in_code
                continue
            if in_code or line.startswith("| Setup | 1 |"):
                continue
            rest = fixed.sub("", re.sub(r"`[^`]*`", "", line))
            if re.search(r"\d", rest) and line in other_page:
                typed_page.append(line)
        self.assertEqual(typed_page, [])

        first_in.pilot_long_test = long_sessions(0)
        second_in.pilot_long_test = long_sessions(1)
        first_head = report.readme_blocks(first_in)["HEADLINE"]
        other_head = set(report.readme_blocks(second_in)["HEADLINE"].splitlines())
        head_fixed = re.compile(r"(?i:bm25)|95%|Opus 5\.5")
        typed_head = [line for line in first_head.splitlines() if re.search(r"\d", head_fixed.sub("", re.sub(r"`[^`]*`", "", line))) and line in other_head]
        self.assertEqual(typed_head, [])

    def test_live_long_handles_partial_failures_missing_pilots_and_check_inputs(self) -> None:
        # Live long as the only end-to-end result, with one failing arm and no hook/controls/provenance.
        made = report.ReportInputs(live_long=live_long(0))
        made.live_long["arms"]["gateway"]["grade"].update(passed_all=False, checks_passed=12)
        made.live_long["vs_stock"]["gateway"]["checks_delta"] = -2
        made.live_long["arms"]["gateway_hook"]["hook"]["fired"] = False
        made.live_long.pop("controls")
        made.live_long.pop("provenance")
        page = report.render(made)
        self.assertIn("No multi-task pilot run has been scored yet", page)
        self.assertIn("### Live Claude Code long-task case study", page)
        self.assertIn("| Grade (checks passed) | 14/14 | 12/14 (-2) | 14/14 |", page)
        self.assertNotIn("all 3 setups passed", page)
        self.assertNotIn("Provenance:", page)
        # Missing baseline is caught by check_inputs.
        broken = report.ReportInputs(live_long=live_long(0))
        broken.live_long["baseline"] = "nonexistent"
        self.assertTrue(any("live_long: the baseline 'nonexistent'" in msg for msg in report.check_inputs(broken)))


if __name__ == "__main__":
    unittest.main()
