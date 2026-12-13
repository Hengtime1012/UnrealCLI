"""The "Long sessions" part of the benchmark page, from a synthetic scored run.

The run is made by the real scorer on stand-in editors (``tests.test_pilot_long``), so what is
checked here is that every sentence and table prints what the result holds, and says "lower"
or "higher" from the sign of the number.
"""

from __future__ import annotations

import copy
import shutil
import tempfile
import unittest
from typing import Any

from tests import test_report_page
from tests.test_pilot_long import synthetic_long_run
from ucli.bench import charts, pilot_long_report, report


class LongReportCase(unittest.TestCase):
    result: dict[str, Any]
    root: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = tempfile.mkdtemp(prefix="ucli_long_report_")
        cls.result = synthetic_long_run(cls.root)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root, ignore_errors=True)

    def hook(self, group: str, metric: str) -> dict[str, Any]:
        return self.result["paired_vs_baseline"]["hook"][group][metric]


class Tables(LongReportCase):
    def test_the_run_line_counts_sessions_and_requests(self) -> None:
        self.assertEqual(
            pilot_long_report.run_line(self.result),
            "Two sessions of 3 held-out tasks under each of 2 setups, one run of each: 4 sessions and 12 requests, 12 scored. Model: Claude Opus 5.5, max effort.",
        )
        dev = dict(self.result, split="dev")
        self.assertIn("sessions of 3 tasks under", pilot_long_report.run_line(dev))

    def test_the_sessions_table_has_a_row_per_setup_with_the_result_s_means(self) -> None:
        table = pilot_long_report.sessions_table(self.result)
        self.assertEqual(len(table), 4)
        stock, hook = table[2], table[3]
        self.assertTrue(stock.startswith("| Unreal tool search | 6 of 6 ("))
        self.assertTrue(hook.startswith("| **UnrealCLI prompt hook** | 5 of 6 ("))
        for arm, row in (("stock", stock), ("hook", hook)):
            mean = self.result["arms"][arm]["per_session"]["session_context_tokens"]["mean"]
            self.assertIn(f"| {mean:,.0f} |", row)

    def test_the_by_length_table_ends_at_the_change_per_session(self) -> None:
        table = pilot_long_report.by_length_table(self.result, "context")
        self.assertEqual([line.split("|")[1].strip() for line in table[2:]], ["1", "2", "3"])
        whole = self.hook("session_metrics", "session_context_tokens")["relative"]
        self.assertIn(f"({100 * whole:+.0f}%)", table[-1])
        # The stock agent pays for the listing in its first request only, so the hook's lead shrinks as the session goes on.
        by_length = self.result["paired_vs_baseline"]["hook"]["by_length"]
        self.assertLess(by_length[0]["context_relative"], by_length[-1]["context_relative"])
        self.assertLess(by_length[-1]["context_relative"], 0)
        cost = pilot_long_report.by_length_table(self.result, "cost")
        self.assertIn("cost so far", cost[0])
        self.assertIn("$", cost[-1])

    def test_requests_are_grouped_by_their_place_in_the_session(self) -> None:
        self.assertEqual([name for name, _places in pilot_long_report.place_groups(12)], ["First request", "Requests 2 to 6", "Requests 7 to 12"])
        self.assertEqual([name for name, _places in pilot_long_report.place_groups(3)], ["First request", "Request 2", "Request 3"])
        self.assertEqual([name for name, _places in pilot_long_report.place_groups(2)], ["First request", "Request 2"])
        self.assertEqual([list(places) for _name, places in pilot_long_report.place_groups(5)], [[1], [2, 3], [4, 5]])
        table = pilot_long_report.per_request_table(self.result)
        self.assertEqual(len(table), 5)
        self.assertIn("(3.0 calls)", table[2])  # the stock agent's first request: the listing and two tools described
        self.assertIn("(1.0 calls)", table[4])

    def test_the_discovery_table_shows_the_listing_read_once(self) -> None:
        table = pilot_long_report.discovery_table(self.result)
        self.assertEqual(table[2], "| Unreal tool search | 1.0 | 4,000 | 1,000 | 0 | 0 |")
        self.assertEqual(table[3], "| **UnrealCLI prompt hook** | 0.0 | 500 | 500 | 0 | 0 |")

    def test_a_request_that_failed_is_listed_with_its_place(self) -> None:
        notes = pilot_long_report.failure_notes(self.result)
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("- UnrealCLI prompt hook, session group 1, request 3 (`"))
        self.assertTrue(notes[0].endswith("the check failed: 41."))


class Sentences(LongReportCase):
    def test_a_sentence_says_lower_or_higher_from_the_sign(self) -> None:
        text = pilot_long_report.paired_sentence(self.result)
        whole = self.hook("session_metrics", "session_context_tokens")
        self.assertIn(f"under UnrealCLI prompt hook a session added {-100 * whole['relative']:.0f}% fewer tokens (lower in both sessions)", text)
        self.assertIn("two sessions per setup, too few for an interval", text)
        flipped = copy.deepcopy(self.result)
        for metric in flipped["paired_vs_baseline"]["hook"]["session_metrics"].values():
            metric.update(relative=0.25, sessions_lower=0, sessions_higher=2)
        text = pilot_long_report.paired_sentence(flipped)
        self.assertIn("a session added 25% more tokens (higher in both sessions), cost 25% more (higher in both sessions) and made 25% more tool calls", text)
        mixed = copy.deepcopy(self.result)
        mixed["paired_vs_baseline"]["hook"]["session_metrics"]["cost_usd"].update(relative=-0.001, sessions_lower=1, sessions_higher=1)
        self.assertIn("cost the same (lower in 1 of 2 sessions)", pilot_long_report.paired_sentence(mixed))

    def test_the_per_request_sentence_carries_the_interval_and_its_caveat(self) -> None:
        text = pilot_long_report.per_request_sentence(self.result)
        entry = self.hook("part_metrics", "context_added_tokens")
        self.assertIn(f"{entry['mean_difference']:+,.0f} tokens per request", text)
        self.assertIn(f"lower on {entry['parts_lower']} of 6 requests", text)
        self.assertIn("narrower than the truth", text)

    def test_the_summary_point_gives_the_session_and_the_first_task(self) -> None:
        point = pilot_long_report.summary_point(self.result)
        self.assertTrue(point.startswith("**In one session of 3 held-out tasks** (one agent doing them in order; two sessions per setup, so no interval)"))
        whole = self.hook("session_metrics", "session_context_tokens")["relative"]
        first = self.result["paired_vs_baseline"]["hook"]["by_length"][0]["context_relative"]
        self.assertIn(f"tokens the session added: UnrealCLI prompt hook {100 * whole:+.0f}%", point)
        self.assertIn(f"After the first task alone, the tokens added had changed by UnrealCLI prompt hook {100 * first:+.0f}%.", point)
        self.assertEqual(pilot_long_report.summary_point({}), "")

    def test_limits_name_the_hook_s_packs_the_digests_and_the_largest_request(self) -> None:
        lines = pilot_long_report.limits(self.result)
        text = "\n".join(lines)
        self.assertIn("**Two sessions per setup, one run of each.**", text)
        self.assertIn("a mean of 9,000 characters per session", text)
        self.assertIn("It stayed silent for 2 requests.", text)
        self.assertNotIn("a second time", text)
        peak = max(row["peak_prompt_tokens"] for row in self.result["sessions"])
        self.assertIn(f"the largest request was {peak:,} tokens", text)
        made = self.result["provenance"]
        single: dict[str, Any] = {"provenance": {key: copy.deepcopy(made[key]) for key in ("pilot_sha256_16", "rules_sha256_16", "lexicon_sha256_16")}}
        text = "\n".join(pilot_long_report.limits(self.result, single))
        self.assertIn("**The same tasks, a second time.**", text)
        self.assertIn("Every file whose digest both result files record is the same in both.", text)
        self.assertNotIn("do not compare across", text)  # that single-task result records no request sizes
        single["provenance"]["pilot_sha256_16"]["gateway.py"] = "0" * 16
        single["provenance"]["pilot_sha256_16"]["bench/pilot.py"] = "1" * 16
        text = "\n".join(pilot_long_report.limits(self.result, single))
        self.assertIn("`bench/pilot.py` and `gateway.py` changed between the two runs; the router's rules and the vocabulary did not.", text)
        single["provenance"]["lexicon_sha256_16"] = "2" * 16
        self.assertNotIn("the vocabulary did not", "\n".join(pilot_long_report.limits(self.result, single)))
        # A single-task run whose harness prefix was another size: request sizes do not compare, tokens added do.
        own = min(row["first_prompt_tokens"] for row in self.result["sessions"])
        single["trials"] = [{"ran": True, "check_error": False, "first_prompt_tokens": own + 500}, {"ran": True, "check_error": False, "first_prompt_tokens": own + 900}]
        text = "\n".join(pilot_long_report.limits(self.result, single))
        self.assertIn(f"The smallest first request was {own:,} tokens in this run and {own + 500:,} in the single-task run", text)
        dropped = copy.deepcopy(self.result)
        dropped["arms"]["stock"]["context_drops"] = 1
        self.assertIn("In 1 place a request was much smaller than the one before it", "\n".join(pilot_long_report.limits(dropped)))

    def test_no_result_means_no_section(self) -> None:
        self.assertEqual(pilot_long_report.section(None), [])
        self.assertEqual(pilot_long_report.section({"kind": "sessions", "arms": {}}), [])
        self.assertEqual(pilot_long_report.readme_lines(None), [])
        self.assertEqual(pilot_long_report.method_note(None), "")
        self.assertFalse(pilot_long_report.has_sessions({"arms": {"stock": {"sessions": 2}}}))  # a single-task result is not one


class OnThePage(LongReportCase):
    def inputs(self, long: bool = True) -> report.ReportInputs:
        made = test_report_page.inputs()
        made.pilot_long_test = copy.deepcopy(self.result) if long else None
        return made

    def test_the_section_sits_between_the_test_tasks_and_the_dev_tasks(self) -> None:
        page = report.render(self.inputs())
        self.assertEqual(page.count("### Long sessions"), 1)
        self.assertLess(page.index("### Held-out tasks"), page.index("### Long sessions"))
        self.assertLess(page.index("### Long sessions"), page.index("### Dev tasks"))
        section = page.split("### Long sessions", 1)[1].split("\n### ", 1)[0]
        for part in ("**By session length.**", "**Request by request.**", "**Where the looking-up went.**", "**Limits of this run**", "Provenance: ucli "):
            self.assertIn(part, section)
        self.assertIn("The result file is `evals/results/pilot_long_test.json`.", section)
        self.assertNotIn("### Long sessions", report.render(self.inputs(long=False)))

    def test_the_method_s_limit_points_at_the_measurement_once_there_is_one(self) -> None:
        with_run, without = report.render(self.inputs()), report.render(self.inputs(long=False))
        self.assertIn("Sessions of 3 tasks were measured separately, with two sessions per setup: see [Long sessions](#long-sessions).", with_run)
        self.assertNotIn("and not measured", with_run.split("### Method", 1)[1].split("**Provenance**", 1)[0])
        self.assertIn("Sessions of several requests were modeled (see the modeled discovery cost) and not measured.", without)

    def test_the_summary_puts_long_sessions_right_after_the_single_task_context(self) -> None:
        points = report.headline_points(self.inputs())
        self.assertEqual(len(points), 5)
        self.assertTrue(points[1].startswith("**Tokens the task added"))
        self.assertTrue(points[2].startswith("**In one session of 3 held-out tasks**"))
        self.assertEqual(len(report.headline_points(self.inputs(long=False))), 4)

    def test_the_readme_s_pilot_block_gets_the_by_length_table(self) -> None:
        block = report.readme_blocks(self.inputs())["PILOT"]
        self.assertIn("Long sessions: one agent did 3 of the same held-out tasks in order in one session (two sessions per setup).", block)
        self.assertIn("| Tasks done | Unreal tool search: tokens added so far | **UnrealCLI prompt hook** |", block)
        self.assertIn("(docs/benchmarks.md#long-sessions)", block)
        self.assertNotIn("Long sessions", report.readme_blocks(self.inputs(long=False))["PILOT"])

    def test_the_figure_draws_one_line_per_setup_and_fits_its_frame(self) -> None:
        figure = charts.pilot_long_context_figure(self.result, theme="light")
        self.assertEqual(figure.name, "pilot_long_context")
        self.assertEqual(charts.check_layout(figure.svg), [])
        self.assertIn("After task 3:", figure.caption)
        for arm in ("stock", "hook"):
            last = self.result["arms"][arm]["by_part"][-1]["context_after_tokens"]
            self.assertIn(f"{last:,.0f}", figure.caption)
        with self.assertRaises(ValueError):
            charts.pilot_long_context_figure({"kind": "sessions", "arms": {}})


if __name__ == "__main__":
    unittest.main()
