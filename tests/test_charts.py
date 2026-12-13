"""Tests for the SVG chart writer (``ucli.bench.charts``) and the figures it draws from result files.

The data here is invented. A pilot result is produced the way the real one is: a small run
folder and agent transcripts are written to disk and scored by ``pilot_score.score_run``.
"""

import argparse
import contextlib
import io
import itertools
import json
import os
import random
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET

from ucli.bench import charts
from ucli.bench.pilot_score import score_run

SVG = "{http://www.w3.org/2000/svg}"
ALLOWED_TAGS = {"svg", "title", "desc", "rect", "line", "path", "circle", "text"}
FORBIDDEN_ATTRIBUTES = {"href", "style", "class", "filter", "mask", "clip-path", "transform"}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# -- invented results, shaped like the real files -------------------------------------------

CATALOG = {
    "engine_version": "9.1.0-424242+++Invented+Release-9.1",
    "measured_on": {"name": "invented-mcp", "title": "", "version": "9.1.0-424242"},
    "toolsets": 12,
    "tools": 345,
    "project_assets": 40,
    "chars_per_token": 2.5,
    "eager_definitions_chars": 456789,
    "eager_definitions_tokens_est": 182716,
    "eager_share_of_1m_context": 0.183,
    "tool_search_tools_list_chars": 2001,
    "list_toolsets_chars": 12345,
    "describe_toolsets_mean_chars": 2345,
    "describe_toolsets_max_chars": 9876,
    "describe_tools_mean_chars": 987,
    "describe_tools_max_chars": 5432,
    "measured_at": "2026-01-01T00:00:00+00:00",
}

RECALL_KS = (1, 3, 5, 8, 10, 15)


def variant(hit, complete, chars, tools, *, recall=None, intervals=True, n=120):
    row = {
        "n": n,
        "n_multi": 70,
        "pack_hit": hit,
        "pack_first_choice": round(hit * 0.8, 4),
        "pack_complete": complete,
        "pack_complete_multi": round(complete / 2, 4),
        "pack_chars_mean": chars,
        "pack_tools_mean": tools,
        "silent": 0.1,
        "mrr": 0.3 if recall else None,
        "pack_hit_ci95": [round(hit - 0.083, 4), round(hit + 0.081, 4)] if intervals else None,
        "pack_complete_ci95": [round(complete - 0.071, 4), round(complete + 0.077, 4)] if intervals else None,
    }
    for k, value in zip(RECALL_KS, recall or [None] * len(RECALL_KS)):
        row[f"recall@{k}"] = value
    return row


def routing_result(split="test", router_hit=0.6417, n=120, exposed=True):
    result = {
        "variants": {
            charts.GENERIC_ONLY: variant(0.3667, 0.1583, 4009, 15.0, n=n),
            charts.BM25: variant(0.30, 0.1417, 4085, 8.21, recall=[0.1, 0.21, 0.28, 0.4, 0.43, 0.48], n=n),
            charts.BM25_PLUS_GENERIC: variant(0.6167, 0.3333, 7155, 21.38, n=n),
            "+ lexicon": variant(0.3667, 0.1333, 3224, 6.18, intervals=False, recall=[0.12, 0.25, 0.36, 0.41, 0.48, 0.57], n=n),
            charts.ROUTER: variant(router_hit, 0.3167, 3890, 8.44, recall=[0.18, 0.39, 0.43, 0.53, 0.54, 0.59], n=n),
        },
        "comparisons": {
            f"{charts.ROUTER} vs {charts.BM25}": {"pack_hit": {"gained": 44, "lost": 3, "mcnemar_p": 2.5e-10}, "pack_complete": {"gained": 22, "lost": 1, "mcnemar_p": 5.7e-06}},
            f"{charts.ROUTER} vs {charts.BM25_PLUS_GENERIC}": {"pack_hit": {"gained": 15, "lost": 12, "mcnemar_p": 0.7011}, "pack_complete": {"gained": 7, "lost": 9, "mcnemar_p": 0.8036}},
        },
        "meta": {"split": split, "eval_file": f"{split}.jsonl"},
    }
    if exposed:
        result["without_exposed_items"] = {"exposed_scored_items": 11, charts.ROUTER: variant(0.6606, 0.3211, 3923, 8.48, n=n - 11)}
    return result


LETTERS = "abcdefghijkmnpqrstuvwxyz"
# arm: first prompt tokens, context growth, tool calls, turns, chance the check passes
PILOT_SHAPE = {
    "stock": (20000, 30000, 11, 12, 0.55),
    "python": (20300, 33000, 12, 11, 0.6),
    "map": (26000, 26000, 10, 10, 0.6),
    "route": (20400, 18000, 7, 8, 0.75),
    "hook": (23000, 15000, 6, 7, 0.8),
    "gateway": (20500, 14000, 7, 9, 0.8),
    "route0": (20400, 24000, 9, 10, 0.7),
    "hook0": (23000, 20000, 8, 9, 0.7),
}
PILOT_TASKS = ("set_material_roughness", "spawn_point_lights", "rename_texture_assets", "add_audio_component", "make_niagara_burst")
# Every setup the pilot has run, in the published order, and task ids shaped like the real ones:
# hyphenated, and some too long for one line in a phone's label column.
ALL_SETUPS = tuple(PILOT_SHAPE)
PHONE_TASKS = ("world-quarter-cylinder-stack-count", "mat-glow-panel-instance", "light-key", "audio-door-cue-on-open-trigger", "mat-rough-stone")
PHONE_WIDTHS = (360, 400, 480)  # drawn for a phone: narrower than charts.NARROW_WIDTH


def write_pilot_run(root, tasks=PILOT_TASKS, arms=("stock", "route", "hook"), reps=2, seed=3):
    """A run folder and agent transcripts like the lane server and the harness write them."""
    run_dir, transcripts = os.path.join(root, "run"), os.path.join(root, "transcripts")
    os.makedirs(run_dir)
    os.makedirs(transcripts)
    rng = random.Random(seed)
    planned, checked, calls = [], [], []
    for index, (task_index, arm, rep) in enumerate(itertools.product(range(len(tasks)), arms, range(reps))):
        ident = f"{LETTERS[index % 24]}{LETTERS[(index // 24) % 24]}xyzw"
        first, growth, n_calls, n_turns, chance = PILOT_SHAPE[arm]
        stretch = 1.0 + 0.15 * task_index + 0.05 * rep
        growth, n_calls, n_turns = int(growth * stretch), n_calls + task_index, n_turns + task_index
        planned.append({"id": ident, "task": tasks[task_index], "arm": arm, "rep": rep, "prompt_chars": 300, "hook_chars": 2500 if arm == "hook" else 0})
        checked.append({"id": ident, "check": {"passed": rng.random() < chance}, "state": "done", "done_called": True, "calls": n_calls, "errors": 0, "result_chars": 900 * n_calls, "delivered_chars": 800 * n_calls, "first_call": 100.0, "finished": 100.0 + 9 * n_turns})
        for k in range(n_calls):
            calls.append({"trial": ident, "tool": "call_tool", "toolset_name": "unrealcli.Router" if arm == "route" and k == 0 else "InventedToolset"})
        lines = [{"message": {"role": "user", "content": f"Run python C:/pilot/t/{ident}.py to begin."}}]
        previous = 0
        for turn in range(n_turns):
            prompt = first + (growth * turn) // max(1, n_turns - 1)
            usage = {"input_tokens": 3, "cache_creation_input_tokens": prompt - previous - 3, "cache_read_input_tokens": previous, "output_tokens": 120}
            block = {"type": "tool_use", "name": "Bash", "input": {"command": f"python C:/pilot/t/{ident}.py call step{turn}"}}
            lines.append({"message": {"role": "assistant", "id": f"m{turn}", "model": "claude-opus-5-5", "usage": usage, "content": [block]}})
            previous = prompt
        with open(os.path.join(transcripts, f"agent-{ident}.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(line) for line in lines) + "\n")
    with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump({"run": "invented", "effort": "max", "reps": reps, "arms": list(arms), "trials": planned}, handle)
    for name, rows in (("trials.jsonl", checked), ("calls.jsonl", calls)):
        with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(row) for row in rows) + "\n")
    return run_dir, transcripts


def pilot_result(root, split="test", **options):
    run_dir, transcripts = write_pilot_run(root, **options)
    result = score_run(run_dir, transcripts, draws=300, seed=1)
    result["split"] = split
    return result


# -- assertions -----------------------------------------------------------------------------


class SvgCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_charts_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def assert_sound(self, svg, width=None, height=None):
        """Well-formed, sized as asked, accessible, self-contained, and no text collides."""
        root = ET.fromstring(svg)
        self.assertEqual(root.tag, SVG + "svg")
        w, h = root.get("width"), root.get("height")
        self.assertEqual(root.get("viewBox"), f"0 0 {w} {h}")
        if width is not None:
            self.assertEqual(int(w), width)
        if height is not None:
            self.assertEqual(int(h), height)
        title, desc = root.find(SVG + "title"), root.find(SVG + "desc")
        self.assertTrue(title is not None and (title.text or "").strip(), "no title")
        self.assertTrue(desc is not None and (desc.text or "").strip(), "no desc")
        self.assertEqual(root.get("role"), "img")
        self.assertEqual(root.get("aria-labelledby"), f"{title.get('id')} {desc.get('id')}")
        self.assertIn("sans-serif", root.get("font-family"))
        for element in root.iter():
            self.assertIn(element.tag.rsplit("}", 1)[-1], ALLOWED_TAGS)
            for name, value in element.attrib.items():
                self.assertNotIn(name.rsplit("}", 1)[-1], FORBIDDEN_ATTRIBUTES)
                self.assertNotIn("url(", value)
                self.assertNotIn("var(", value)
        self.assertEqual(svg.count("http"), 1, "the namespace is the only URL")
        self.assertEqual(charts.check_layout(svg), [])
        return root

    def texts(self, svg):
        return ["".join(element.itertext()) for element in ET.fromstring(svg).iter(SVG + "text")]

    def assert_uncut(self, svg, *phrases):
        """Nothing drawn is cut with an ellipsis, and each phrase is drawn whole: on one line, or
        wrapped onto lines drawn one after another (a long id broken after its hyphens)."""
        texts = self.texts(svg)
        self.assertEqual([text for text in texts if charts.ELLIPSIS in text], [])
        drawn = " ".join(texts)
        for phrase in phrases:
            self.assertTrue(phrase in drawn or phrase in drawn.replace("- ", "-"), f"not drawn whole: {phrase!r}")


def crossed_texts(svg):
    """Texts that a vertical line (a gridline, an axis) runs through, by the layout's own text width estimate."""
    root = ET.fromstring(svg)
    boxes = []
    for element in root.iter(SVG + "text"):
        content = "".join(element.itertext())
        size, left, baseline = float(element.get("font-size")), float(element.get("x")), float(element.get("y"))
        span = charts.text_width(content, size, element.get("font-weight") == "bold")
        left -= {"middle": span / 2, "end": span}.get(element.get("text-anchor") or "start", 0.0)
        boxes.append((left, baseline - charts.ASCENT * size, left + span, baseline + charts.DESCENT * size, content))
    crossed = []
    for line in root.iter(SVG + "line"):
        x1, x2, y1, y2 = (float(line.get(key)) for key in ("x1", "x2", "y1", "y2"))
        if x1 == x2:
            top, bottom = sorted((y1, y2))
            crossed += [content for left, upper, right, lower, content in boxes if left < x1 < right and top < lower and upper < bottom]
    return crossed


# -- formatting and measuring ---------------------------------------------------------------


class FormatTests(unittest.TestCase):
    def test_numbers_have_separators_and_a_true_minus(self):
        self.assertEqual(charts.fmt_int(1605392), "1,605,392")
        self.assertEqual(charts.fmt_number(-1234.56, 1), charts.MINUS + "1,234.6")
        self.assertEqual(charts.fmt_number(-0.001, 1), "0.0")
        self.assertEqual(charts.fmt_pct(0.6417), "64.2%")
        self.assertEqual(charts.fmt_points(-0.083), charts.MINUS + "8.3 pts")
        self.assertEqual(charts.fmt_signed("4.2"), "+4.2")
        self.assertEqual(charts.fmt_signed("0.0"), "0.0")
        self.assertEqual(charts.fmt_signed(charts.MINUS + "3"), charts.MINUS + "3")
        self.assertEqual(charts.auto_format([12345.6, 3.2])(12345.6), "12,346")

    def test_ticks_are_round_and_cover_the_data(self):
        self.assertEqual(charts.nice_ticks(0, 0.725), [0.0, 0.2, 0.4, 0.6, 0.8])
        self.assertEqual(charts.nice_ticks(0, 1), [0.0, 0.25, 0.5, 0.75, 1.0])
        self.assertEqual(charts.nice_ticks(0, 7155), [0.0, 2000.0, 4000.0, 6000.0, 8000.0])
        ticks = charts.nice_ticks(-3.2, 4.1)
        self.assertLessEqual(ticks[0], -3.2)
        self.assertGreaterEqual(ticks[-1], 4.1)
        self.assertIn(0.0, ticks)
        self.assertGreaterEqual(len(charts.nice_ticks(5, 5)), 2)

    def test_text_is_measured_wrapped_and_cut(self):
        self.assertGreater(charts.text_width("WWW", 12), charts.text_width("iii", 12))
        self.assertGreater(charts.text_width("Router", 12, bold=True), charts.text_width("Router", 12))
        lines = charts.wrap_text("one two three four five six seven eight nine ten", 12, 60, max_lines=2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith(charts.ELLIPSIS))
        for line in lines:
            self.assertLessEqual(charts.text_width(line, 12), 60)
        self.assertEqual(charts.wrap_text("", 12, 60), [])
        text, size = charts.fit_line("a fairly long subtitle line", 14, 10, 120)
        self.assertLessEqual(charts.text_width(text, size), 120)
        self.assertGreaterEqual(size, 10)

    def test_text_wraps_onto_as_many_lines_as_it_needs_and_is_never_cut(self):
        label = "UnrealCLI route call (before the fixes)"
        self.assertEqual(charts.wrap_lines(label, 13, 1000), [label])
        self.assertEqual(charts.wrap_lines(label, 13, 150, balance=True), ["UnrealCLI route call", "(before the fixes)"])  # even, not long then short
        # A word too wide for a line breaks after its hyphens; one without any, between characters.
        self.assertEqual(charts.wrap_lines("world-quarter-cylinder-count", 12.5, 140, balance=True), ["world-quarter-", "cylinder-count"])
        cases = [(label, 13), ("world-quarter-cylinder-count", 12.5), ("one two three four five six seven eight nine ten", 12), ("abcdefghijklmnopqrstuvwxyz", 12)]
        for text, size in cases:
            for width in (40, 60, 95, 150):
                for balance in (False, True):
                    with self.subTest(text=text, width=width, balance=balance):
                        lines = charts.wrap_lines(text, size, width, balance=balance)
                        self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))  # every character, in order
                        self.assertNotIn(charts.ELLIPSIS, "".join(lines))
                        for line in lines:
                            self.assertTrue(len(line) == 1 or charts.text_width(line, size) <= width, line)
        self.assertEqual(charts.wrap_lines("", 12, 60), [])
        self.assertEqual(charts.wrap_lines("   ", 12, 60), [])

    def test_inks_inside_bars_follow_the_fill(self):
        self.assertEqual(charts._ink_on("#13aff0"), "#0b0b0b")
        self.assertEqual(charts._ink_on("#6b6b75"), "#ffffff")

    def test_theme_inks_keep_their_contrast(self):
        dark = charts.THEMES["dark"]
        for color in (*dark.series, dark.neutral):
            self.assertGreaterEqual(charts.contrast(color, dark.background), 3.0)
        self.assertGreaterEqual(charts.contrast(dark.text, dark.background), 4.5)
        light = charts.THEMES["light"]
        for page in ("#ffffff", "#0d1117"):  # GitHub's light and dark pages
            for color in (*light.series, light.neutral):
                self.assertGreaterEqual(charts.contrast(color, page), 3.0)
            self.assertGreaterEqual(charts.contrast(light.text, page), 4.3)
        with self.assertRaises(ValueError):
            charts.get_theme("sepia")


# -- primitives -----------------------------------------------------------------------------

BARS = [
    {"label": "Every tool definition, up front", "value": 1605392},
    {"label": "Toolset listing", "value": 35337, "low": 30000, "high": 40000},
    {"label": "UnrealCLI pack (mean)", "value": 3890, "highlight": True},
]
CATEGORIES = [{"label": "UnrealCLI router", "bold": True}, "BM25 + generic tools", "BM25 (text only)"]
GROUPS = [
    {"name": "Pack hit", "values": [0.64, 0.62, 0.3], "lows": [0.56, 0.53, 0.23], "highs": [0.73, 0.71, 0.39]},
    {"name": "Pack complete", "values": [0.32, 0.33, 0.14], "lows": [0.24, 0.25, 0.08], "highs": [0.4, 0.43, 0.21]},
]
DUMBBELLS = [{"label": "set_material_roughness", "start": 52000, "end": 38000, "note": "-27%"}, {"label": "spawn_point_lights", "start": 41000, "end": 44000, "note": "+7%"}]
STACKS = [{"label": "Unreal tool search", "values": [20000, 31000]}, {"label": "UnrealCLI prompt hook", "values": [23000, 15000], "bold": True}]
LINES = [{"name": "UnrealCLI router", "points": [(1, 0.18), (5, 0.43), (15, 0.59)]}, {"name": "BM25 (text only)", "points": [(1, 0.1), (5, 0.28), (15, 0.48)]}]
POINTS = [
    {"label": "UnrealCLI router", "x": 3890, "y": 0.64, "low": 0.56, "high": 0.73, "bold": True},
    {"label": "BM25 + generic tools", "x": 7155, "y": 0.62, "low": 0.53, "high": 0.71},
    {"label": "Generic tools only", "x": 4009, "y": 0.37, "low": 0.28, "high": 0.46},
    {"label": "BM25 (text only)", "x": 4085, "y": 0.30, "low": 0.23, "high": 0.39},
]
PANELS = [
    {"title": "Tool calls per trial", "items": [("Unreal tool search", 11.2), ("UnrealCLI route call", 7.1)]},
    {"title": "Pass rate", "items": [{"label": "Unreal tool search", "value": 0.55, "low": 0.4, "high": 0.7}], "percent": True},
    {"title": "Difference", "items": [{"label": "UnrealCLI route call", "value": -4.1, "low": -6.0, "high": -2.2}], "value_labels": "column"},
]


def draw(kind, data, **options):
    """Every primitive behind one call, so each test can run over all of them."""
    options.setdefault("title", f"A {kind} chart")
    options.setdefault("subtitle", "Invented numbers for a test.")
    options.setdefault("source", "evals/results/invented.json")
    if kind == "hbar":
        return charts.hbar_chart(data, **options)
    if kind == "vbar":
        return charts.vbar_chart(data, **options)
    if kind == "log":
        return charts.log_bar_chart(data, **options)
    if kind == "grouped":
        return charts.grouped_bar_chart(data[0], data[1], **options)
    if kind == "grouped_vertical":
        return charts.grouped_bar_chart(data[0], data[1], orientation="vertical", **options)
    if kind == "dumbbell":
        return charts.dumbbell_chart(data, start_name="Before", end_name="After", **options)
    if kind == "stacked":
        return charts.stacked_bar_chart(data, ["At the first request", "Added while working"], **options)
    if kind == "line":
        return charts.line_chart(data, **options)
    if kind == "step":
        return charts.line_chart(data, step=True, **options)
    if kind == "scatter":
        return charts.scatter_chart(data, **options)
    if kind == "panels":
        return charts.small_multiples(data, **options)
    raise AssertionError(kind)


TYPICAL = {
    "hbar": BARS,
    "vbar": BARS,
    "log": BARS,
    "grouped": (CATEGORIES, GROUPS),
    "grouped_vertical": (CATEGORIES, GROUPS),
    "dumbbell": DUMBBELLS,
    "stacked": STACKS,
    "line": LINES,
    "step": LINES,
    "scatter": POINTS,
    "panels": PANELS,
}
EMPTY = {"grouped": ([], []), "grouped_vertical": ([], [])}
SINGLE = {
    "hbar": BARS[:1],
    "vbar": BARS[:1],
    "log": BARS[:1],
    "grouped": (CATEGORIES[:1], [{"name": "Pack hit", "values": [0.64]}]),
    "grouped_vertical": (CATEGORIES[:1], [{"name": "Pack hit", "values": [0.64]}]),
    "dumbbell": DUMBBELLS[:1],
    "stacked": STACKS[:1],
    "line": [{"name": "Only", "points": [(3, 7.0)]}],
    "step": [{"name": "Only", "points": [(3, 7.0)]}],
    "scatter": POINTS[:1],
    "panels": PANELS[:1],
}


class PrimitiveTests(SvgCase):
    def test_every_primitive_draws_sound_svg_in_both_themes(self):
        for kind, data in TYPICAL.items():
            for theme in ("dark", "light"):
                with self.subTest(kind=kind, theme=theme):
                    root = self.assert_sound(draw(kind, data, theme=theme))
                    full = [r for r in root.iter(SVG + "rect") if r.get("width") == root.get("width") and r.get("height") == root.get("height")]
                    if theme == "dark":
                        self.assertEqual(full[0].get("fill"), "#101014")
                    else:
                        self.assertEqual(full, [], "the light theme is transparent")

    def test_requested_size_is_kept(self):
        for kind, data in TYPICAL.items():
            with self.subTest(kind=kind):
                self.assert_sound(draw(kind, data, width=720, height=560), width=720, height=560)

    def test_empty_data_draws_a_frame_that_says_so(self):
        for kind in TYPICAL:
            with self.subTest(kind=kind):
                svg = draw(kind, EMPTY.get(kind, []))
                self.assert_sound(svg)
                self.assertIn("No data", self.texts(svg))

    def test_a_single_item_is_drawn(self):
        for kind, data in SINGLE.items():
            with self.subTest(kind=kind):
                svg = draw(kind, data)
                self.assert_sound(svg)
                self.assertNotIn("No data", self.texts(svg))

    def test_text_is_escaped(self):
        nasty = 'Tags <b>&amp; "quotes" \'and\' ampersands & </svg>'
        for kind in ("hbar", "dumbbell", "scatter", "stacked"):
            with self.subTest(kind=kind):
                data = [dict(TYPICAL[kind][0], label=nasty)]
                svg = draw(kind, data, title=nasty, subtitle=nasty)
                root = self.assert_sound(svg)
                self.assertEqual(root.find(SVG + "title").text, nasty)
                self.assertIn(nasty, root.find(SVG + "desc").text)
        svg = charts.hbar_chart([("bell\x07 and nul\x00", 3)], title="control\x01 characters", source="x")
        self.assertIn("bell and nul", self.texts(svg))

    def test_numbers_in_the_drawing_have_separators(self):
        texts = self.texts(draw("log", BARS))
        self.assertIn("1,605,392", texts)
        self.assertIn("35,337", texts)
        self.assertIn("1,000", texts)  # a decade gridline
        self.assertIn("Source: evals/results/invented.json", texts)

    def test_highlight_takes_the_accent_and_the_rest_go_neutral(self):
        theme = charts.THEMES["dark"]
        fills = [path.get("fill") for path in ET.fromstring(draw("hbar", BARS)).iter(SVG + "path")]
        self.assertEqual(fills, [theme.neutral, theme.neutral, theme.series[0]])

    def test_an_interval_changes_ink_where_it_crosses_its_bar(self):
        root = ET.fromstring(draw("grouped", TYPICAL["grouped"]))
        strokes = {line.get("stroke") for line in root.iter(SVG + "line")}
        self.assertIn("#0b0b0b", strokes)  # on the accent bars
        self.assertIn(charts.THEMES["dark"].text, strokes)  # beyond them

    def test_labels_inside_segments_read_on_their_fill(self):
        for name, theme in charts.THEMES.items():
            with self.subTest(theme=name):
                svg = charts.stacked_bar_chart(
                    [{"label": "One arm", "values": [20000, 30000, 25000]}], ["Gray", "Accent", "Rest"],
                    colors=[theme.neutral, theme.series[0], "track"], title="t", source="x", theme=name, fmt=charts.fmt_int,
                )  # fmt: skip
                self.assert_sound(svg)
                inks = {"".join(t.itertext()): t.get("fill") for t in ET.fromstring(svg).iter(SVG + "text")}
                self.assertGreaterEqual(charts.contrast(inks["20,000"], theme.neutral), 4.5)
                self.assertGreaterEqual(charts.contrast(inks["30,000"], theme.series[0]), 4.5)
                self.assertEqual(inks["25,000"], theme.text)  # the track lets the page show through

    def test_long_labels_wrap_and_are_never_cut(self):
        long = "a very long category label that would never fit in the space a chart gives to its labels"
        data = {
            "hbar": [dict(item, label=long) for item in BARS],
            "log": [dict(item, label=long) for item in BARS],
            "grouped": ([{"label": long, "bold": True}, long, "BM25 (text only)"], GROUPS),
            "dumbbell": [dict(item, label=long) for item in DUMBBELLS],
            "stacked": [dict(item, label=long) for item in STACKS],
            "panels": [dict(panel, items=[dict(item, label=long) if isinstance(item, dict) else (long, item[1]) for item in panel["items"]]) for panel in PANELS],
        }
        for kind, rows in data.items():
            for width in (400, 800):
                with self.subTest(kind=kind, width=width):
                    svg = draw(kind, rows, width=width)
                    self.assert_sound(svg, width=width)
                    self.assert_uncut(svg, long)

    def test_long_labels_under_columns_wrap_or_are_cut_never_spill(self):
        long = "a very long category label that would never fit in the space a chart gives to its labels"
        for kind, rows in (("vbar", [dict(item, label=long) for item in BARS]), ("grouped_vertical", ([long, long, long], GROUPS))):
            with self.subTest(kind=kind):
                self.assert_sound(draw(kind, rows, width=480))

    def test_social_card_keeps_every_word_of_its_headline(self):
        headline = "Unreal Engine 9.1 ships 345 MCP tools. UnrealCLI hands the model a pack of about 8 per request."
        svg = charts.social_card(headline=headline, number="18%", number_label="of a 1M-token context goes to tool definitions if all 345 are loaded up front (estimated)", bars=BARS, bars_title="Characters, log scale", footer="UnrealCLI", log=True)
        root = self.assert_sound(svg, width=1200, height=630)
        self.assertEqual(root.find(SVG + "title").text, headline)
        drawn = " ".join(self.texts(svg))
        self.assertNotIn(charts.ELLIPSIS, drawn)
        for word in headline.split():
            self.assertIn(word, drawn)
        self.assertEqual(root.findall(SVG + "rect")[0].get("fill"), "#101014")

    def test_too_many_series_must_bring_their_own_colors(self):
        many = [{"name": f"series {i}", "values": [1.0]} for i in range(5)]
        with self.assertRaises(ValueError):
            charts.grouped_bar_chart(["one"], many, title="t")
        colored = [dict(entry, color="#13aff0") for entry in many]
        self.assert_sound(charts.grouped_bar_chart(["one"], colored, title="t", source="x"))


# -- figures from result files --------------------------------------------------------------


class FigureTests(SvgCase):
    def write_results(self, folder, **files):
        os.makedirs(folder, exist_ok=True)
        for name, data in files.items():
            with open(os.path.join(folder, f"{name}.json"), "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        return folder

    def test_variant_names_match_the_routing_benchmark(self):
        from ucli.bench import routing

        self.assertEqual((charts.ROUTER, charts.BM25, charts.GENERIC_ONLY, charts.BM25_PLUS_GENERIC), (routing.FULL, routing.BM25, routing.GENERIC_ONLY, routing.BM25_PLUS_GENERIC))

    def test_the_standard_set_is_drawn_from_whatever_files_exist(self):
        results = self.write_results(os.path.join(self.dir, "results"), catalog_ue91=CATALOG, routing_test=routing_result("test"), routing_fresh=routing_result("fresh", 0.6364, n=66, exposed=False))
        written = charts.render_figures(results, os.path.join(self.dir, "out"), "dark")
        names = [entry["name"] for entry in written]
        self.assertEqual(
            names,
            ["catalog_sizes", "pack_quality_test", "pack_size_vs_hit_test", "recall_at_k_test", "pack_quality_fresh", "pack_size_vs_hit_fresh", "recall_at_k_fresh", "social_card"],
        )
        for entry in written:
            with self.subTest(name=entry["name"]):
                with open(entry["path"], encoding="utf-8") as handle:
                    svg = handle.read()
                self.assert_sound(svg, width=entry["width"], height=entry["height"])
                self.assertTrue(entry["caption"] and entry["alt"])
                drawn = " ".join(self.texts(svg))
                for source in entry["sources"]:
                    self.assertTrue(source.startswith("evals/results/"))
                    self.assertIn(source, drawn)  # the footer names every file the figure reads
        catalog = written[0]["caption"]
        self.assertIn("456,789 characters", catalog)
        self.assertIn("345 MCP tools", catalog)
        self.assertIn("18% of a 1M-token context", catalog)
        quality = written[1]["caption"]
        self.assertIn("64.2% (55.9% to 72.3%)", quality)
        self.assertIn("p = 0.7 for pack hit", quality)
        self.assertIn("without them (n = 109)", quality)
        self.assertNotIn("without them", written[4]["caption"])  # fresh has no exposed requests
        self.assertEqual(written[-1]["width"], 1200)
        self.assertEqual(written[-1]["height"], 630)

    def test_captions_follow_the_data(self):
        first = charts.pack_quality_figure(routing_result("test", 0.6417))
        second = charts.pack_quality_figure(routing_result("test", 0.7134))
        self.assertIn("64.2%", first.caption)
        self.assertIn("71.3%", second.caption)
        self.assertNotIn("71.3%", first.caption)
        significant = routing_result("test")
        significant["comparisons"][f"{charts.ROUTER} vs {charts.BM25_PLUS_GENERIC}"]["pack_hit"] = {"gained": 30, "lost": 5, "mcnemar_p": 0.0001}
        self.assertIn("the router is ahead by more than noise", charts.pack_quality_figure(significant).caption)
        smaller = dict(CATALOG, eager_definitions_chars=123456)
        self.assertIn("123,456", charts.catalog_figure(smaller).caption)

    def test_light_theme_figures_are_transparent(self):
        results = self.write_results(os.path.join(self.dir, "results"), catalog_ue91=CATALOG, routing_test=routing_result("test"))
        for entry in charts.render_figures(results, os.path.join(self.dir, "out"), "light"):
            with open(entry["path"], encoding="utf-8") as handle:
                svg = handle.read()
            root = self.assert_sound(svg)
            backgrounds = [r for r in root.iter(SVG + "rect") if r.get("width") == root.get("width")]
            if entry["name"] == "social_card":
                self.assertEqual(backgrounds[0].get("fill"), "#101014")  # the card is always dark
            else:
                self.assertEqual(backgrounds, [])

    def test_no_files_no_figures(self):
        empty = os.path.join(self.dir, "empty")
        os.makedirs(empty)
        self.assertEqual(charts.render_figures(empty, os.path.join(self.dir, "out")), [])
        broken = self.write_results(os.path.join(self.dir, "broken"), routing_test={"variants": {}})
        self.assertEqual(charts.render_figures(broken, os.path.join(self.dir, "out")), [])

    def test_catalog_without_routing_still_draws(self):
        figure = charts.catalog_figure(CATALOG)
        self.assert_sound(figure.svg)
        self.assertNotIn("UnrealCLI pack", " ".join(self.texts(figure.svg)))
        card = charts.social_card_figure(CATALOG)
        self.assert_sound(card.svg, width=1200, height=630)

    def test_pilot_figures_from_a_scored_run(self):
        pilot = pilot_result(os.path.join(self.dir, "pilot"))
        results = self.write_results(os.path.join(self.dir, "results"), pilot_test=pilot)
        written = charts.render_figures(results, os.path.join(self.dir, "out"), "dark")
        self.assertEqual([entry["name"] for entry in written], ["pilot_test_arms", "pilot_test_paired", "pilot_test_tasks", "pilot_test_context"])
        for entry in written:
            with self.subTest(name=entry["name"]):
                with open(entry["path"], encoding="utf-8") as handle:
                    self.assert_sound(handle.read())
                self.assertIn("evals/results/pilot_test.json", entry["sources"])
        metric = charts._context_metric(pilot)
        self.assertEqual(metric, "task_context_tokens")  # the measure pilot_score leads with
        arms = written[0]["caption"]
        stock = pilot["arms"]["stock"]
        self.assertIn(f"{stock['passed']} of {stock['trials']} passed", arms)
        self.assertIn(charts.fmt_int(stock["all"][metric]["mean"]), arms)
        paired = written[1]["caption"]
        self.assertIn(f"over {len(PILOT_TASKS)} tasks", paired)
        self.assertIn("UnrealCLI route call context the task added (tokens)", paired)  # its interval excludes zero
        with open(written[2]["path"], encoding="utf-8") as handle:
            drawn = self.texts(handle.read())
        for task in PILOT_TASKS:
            self.assertIn(task, drawn)
        self.assertIn("UnrealCLI route call", written[2]["caption"])

    def test_pilot_figures_follow_the_chosen_arm_and_split(self):
        pilot = pilot_result(os.path.join(self.dir, "pilot"), split="dev")
        figure = charts.pilot_tasks_figure(pilot, arm="hook", theme="light")
        self.assertEqual(figure.name, "pilot_dev_tasks")
        self.assertIn("UnrealCLI prompt hook", figure.caption)
        self.assert_sound(figure.svg)
        with self.assertRaises(ValueError):
            charts.pilot_tasks_figure(pilot, arm="stock")
        context = charts.pilot_context_figure(pilot)
        self.assert_sound(context.svg)
        # Every task's smallest first request is the stock arm's 20,000 tokens; the hook adds 3,000 to it, the route call 400.
        self.assertIn("UnrealCLI prompt hook: Shared start (harness prompt, tools, bare request) 20,000, Added up front by the setup 3,000,", context.alt)
        self.assertIn("UnrealCLI route call: Shared start (harness prompt, tools, bare request) 20,000, Added up front by the setup 400,", context.alt)
        self.assertIn("UnrealCLI prompt hook puts the most in up front (3,000 tokens)", context.caption)

    def test_a_run_with_more_setups_than_colors_marks_only_what_ships_now(self):
        theme = charts.get_theme("dark")
        few = {"baseline": "stock", "arms_order": ["stock", "route", "hook", "gateway"], "arms": {arm: {} for arm in ("stock", "route", "hook", "gateway")}}
        colors = [charts._arm_color(arm, few, theme) for arm in few["arms_order"]]
        self.assertEqual(colors[0], theme.neutral)
        self.assertEqual(len(set(colors)), 4)  # a color each while the palette lasts
        names = ["stock", "python", "map", "route", "hook", "gateway", "route0"]
        many = {"baseline": "stock", "arms_order": names, "arms": {arm: {} for arm in names}}
        colors = {arm: charts._arm_color(arm, many, theme) for arm in names}
        for arm in ("route", "hook", "gateway"):
            self.assertEqual(colors[arm], theme.series[0], arm)
        for arm in ("stock", "python", "map", "route0"):
            self.assertEqual(colors[arm], theme.neutral, arm)
        # Every setup the pilot can run has a name of its own in the figures.
        for arm in names:
            self.assertNotEqual(charts._arm_label(arm), arm)

    def test_held_out_pilot_tasks_can_stay_unnamed(self):
        pilot = pilot_result(os.path.join(self.dir, "pilot"))
        results = self.write_results(os.path.join(self.dir, "results"), pilot_test=pilot)
        written = charts.render_figures(results, os.path.join(self.dir, "out"), pilot_task_names=False)
        for entry in written:
            with open(entry["path"], encoding="utf-8") as handle:
                svg = handle.read()
            for task in PILOT_TASKS:
                self.assertNotIn(task, svg)
                self.assertNotIn(task, entry["caption"])
        tasks = next(entry for entry in written if entry["name"] == "pilot_test_tasks")
        with open(tasks["path"], encoding="utf-8") as handle:
            self.assertIn("Task 1", self.texts(handle.read()))

    def test_an_older_pilot_result_still_draws(self):
        pilot = pilot_result(os.path.join(self.dir, "pilot"))
        for data in pilot["arms"].values():  # results scored before task_context_tokens existed
            data["all"]["last_prompt_tokens"] = data["all"].pop("task_context_tokens")
        for entry in pilot["paired_vs_baseline"].values():
            entry["metrics"]["last_prompt_tokens"] = entry["metrics"].pop("task_context_tokens")
        for row in pilot["trials"]:
            row.pop("task_context_tokens")
        self.assertEqual(charts._context_metric(pilot), "last_prompt_tokens")
        for figure in (charts.pilot_arms_figure(pilot), charts.pilot_paired_figure(pilot), charts.pilot_tasks_figure(pilot), charts.pilot_context_figure(pilot)):
            with self.subTest(name=figure.name):
                self.assert_sound(figure.svg)
        self.assertIn("Context at the last request (tokens)", " ".join(self.texts(charts.pilot_arms_figure(pilot).svg)))

    def test_a_pilot_with_one_arm_draws_what_it_can(self):
        pilot = pilot_result(os.path.join(self.dir, "pilot"), arms=("stock",), tasks=PILOT_TASKS[:2], reps=1)
        results = self.write_results(os.path.join(self.dir, "results"), pilot_test=pilot)
        names = [entry["name"] for entry in charts.render_figures(results, os.path.join(self.dir, "out"))]
        self.assertEqual(names, ["pilot_test_arms", "pilot_test_context"])

    def test_command_line(self):
        results = self.write_results(os.path.join(self.dir, "results"), catalog_ue91=CATALOG)
        parser = argparse.ArgumentParser()
        charts.add_charts_parser(parser.add_subparsers(dest="kind"))
        args = parser.parse_args(["charts", "--results", results, "--out", os.path.join(self.dir, "out"), "--theme", "light"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(args.run(args), 0)
        self.assertIn("2 figures in", out.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "out", "catalog_sizes.svg")))

    def test_the_published_results_draw_cleanly(self):
        results = os.path.join(REPO, "evals", "results")
        if not os.path.isfile(os.path.join(results, "routing_test.json")):
            self.skipTest("no published results in this checkout")
        for theme in ("dark", "light"):
            for entry in charts.render_figures(results, os.path.join(self.dir, theme), theme):
                with self.subTest(theme=theme, name=entry["name"]):
                    with open(entry["path"], encoding="utf-8") as handle:
                        self.assert_sound(handle.read())


# -- drawn for a phone ----------------------------------------------------------------------


class PhoneTests(SvgCase):
    """A figure drawn for a phone (narrower than charts.NARROW_WIDTH, then shown about 335 pixels
    wide) keeps every word that carries meaning, at sizes that can still be read."""

    @classmethod
    def setUpClass(cls):
        root = tempfile.mkdtemp(prefix="ucli_charts_phone_")
        try:
            cls.pilot = pilot_result(root, arms=ALL_SETUPS, tasks=PHONE_TASKS, reps=1)
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_the_setups_have_the_names_the_report_gives_them(self):
        from ucli.bench import pilot_report

        self.assertEqual(charts.PILOT_ARM_LABELS["python"], "Python path (instructed)")
        self.assertEqual(charts.PILOT_ARM_LABELS["route0"], "UnrealCLI route call (before the fixes)")
        self.assertEqual(charts.PILOT_ARM_LABELS["hook0"], "UnrealCLI prompt hook (before the fixes)")
        self.assertEqual(charts.PILOT_ARM_LABELS, pilot_report.ARM_LABELS)  # a table and the figure under it agree

    def test_pilot_figures_cut_nothing_on_a_phone(self):
        labels = [charts.PILOT_ARM_LABELS[arm] for arm in ALL_SETUPS]
        for width in PHONE_WIDTHS:
            for theme in ("dark", "light"):
                figures = {
                    "arms": (charts.pilot_arms_figure(self.pilot, theme=theme, width=width), labels),
                    "paired": (charts.pilot_paired_figure(self.pilot, theme=theme, width=width), labels[1:]),
                    "tasks": (charts.pilot_tasks_figure(self.pilot, arm="gateway", theme=theme, width=width), PHONE_TASKS),
                    "context": (charts.pilot_context_figure(self.pilot, theme=theme, width=width), labels),
                }
                for name, (figure, phrases) in figures.items():
                    with self.subTest(width=width, theme=theme, figure=name):
                        root = self.assert_sound(figure.svg, width=width)
                        self.assert_uncut(figure.svg, *phrases)
                        # The subtitle is drawn whole, at full size, on as many lines as it takes.
                        subtitle = ["".join(element.itertext()) for element in root.iter(SVG + "text") if element.get("font-size") == "14"]
                        self.assertGreaterEqual(len(subtitle), 2)
                        self.assertTrue(figure.alt.startswith(" ".join(subtitle)), subtitle)

    def test_small_multiples_stack_in_one_column_on_a_phone(self):
        headings = {"Tool calls per trial", "Agent turns per trial", "Context the task added (tokens)", "Trials whose check passed"}
        for width, columns in ((360, 1), (400, 1), (480, 1), (800, 2), (960, 2)):
            with self.subTest(width=width):
                root = ET.fromstring(charts.pilot_arms_figure(self.pilot, width=width).svg)
                self.assertEqual(len({element.get("x") for element in root.iter(SVG + "text") if "".join(element.itertext()) in headings}), columns)
        # Columns asked for are drawn as asked, narrow or not.
        root = ET.fromstring(charts.small_multiples(PANELS, title="t", source="x", width=400, columns=2))
        self.assertEqual(len({element.get("x") for element in root.iter(SVG + "text") if "".join(element.itertext()) in {"Tool calls per trial", "Pass rate", "Difference"}}), 2)

    def test_labels_go_above_the_bars_when_a_label_column_would_squeeze_them(self):
        label = charts.PILOT_ARM_LABELS["gateway"]
        for width, anchor in ((400, None), (800, "end")):
            with self.subTest(width=width):
                svg = charts.pilot_paired_figure(self.pilot, width=width).svg
                anchors = {element.get("text-anchor") for element in ET.fromstring(svg).iter(SVG + "text") if "".join(element.itertext()) == label}
                self.assertEqual(anchors, {anchor})  # from the left edge above its bars, or right-aligned in a column beside them
        # Above the bars, gridlines and the zero line stop short of the labels: no line runs through text.
        self.assertEqual(crossed_texts(charts.pilot_paired_figure(self.pilot, width=400).svg), [])

    def test_a_wrapped_task_id_makes_only_its_own_row_taller(self):
        rows = [{"label": "world-quarter-cylinder-stack-count", "start": 50000, "end": 30000}, {"label": "light-key", "start": 40000, "end": 20000}, {"label": "mat-rough-stone", "start": 30000, "end": 25000}]
        svg = charts.dumbbell_chart(rows, start_name="Before", end_name="After", title="Context per task", source="x", width=400)
        self.assert_sound(svg, width=400)
        self.assert_uncut(svg, *(row["label"] for row in rows))
        self.assertIn("world-quarter-", self.texts(svg))  # broken after a hyphen
        _legend, first, second, third = sorted({float(circle.get("cy")) for circle in ET.fromstring(svg).iter(SVG + "circle")})
        self.assertAlmostEqual(third - second, 28.0, delta=0.5)  # two one-line rows: the usual pitch
        self.assertGreater(second - first, 32.0)  # the wrapped row is taller

    def test_a_subtitle_wraps_at_full_size_on_a_phone_and_shrinks_on_a_wide_chart(self):
        subtitle = "Invented numbers for a test, in a subtitle a little too long to fit on one line of a wide chart at full size, so it is drawn smaller."
        source = "evals/results/catalog_invented.json, evals/results/routing_invented.json"
        self.assertTrue(charts.text_width(subtitle, 12.0) < 752 < charts.text_width(subtitle, 14.0))  # 752: the text width of an 800 chart
        dim = charts.THEMES["dark"].dim
        for width in (400, 800):
            with self.subTest(width=width):
                svg = charts.hbar_chart(BARS, title="A chart", subtitle=subtitle, source=source, width=width)
                root = self.assert_sound(svg, width=width)
                self.assert_uncut(svg, subtitle, f"Source: {source}")
                lines = [(float(element.get("font-size")), "".join(element.itertext())) for element in root.iter(SVG + "text") if element.get("fill") == dim]
                subtitle_lines = [(size, text) for size, text in lines if size > 11.5]
                footer = [text for size, text in lines if size == 11.5]
                self.assertEqual(" ".join(text for _size, text in subtitle_lines), subtitle)
                self.assertEqual(" ".join(footer), f"Source: {source}")
                if width < charts.NARROW_WIDTH:
                    self.assertGreaterEqual(len(subtitle_lines), 2)
                    self.assertEqual({size for size, _text in subtitle_lines}, {14.0})  # wrapped, never shrunk below reading size
                    self.assertEqual(len(footer), 2)
                else:
                    self.assertEqual(len(subtitle_lines), 1)  # as before: one line, a little smaller
                    self.assertLess(subtitle_lines[0][0], 14.0)
                    self.assertEqual(len(footer), 1)

    def test_the_published_results_cut_nothing_on_a_phone(self):
        results = os.path.join(REPO, "evals", "results")
        if not os.path.isfile(os.path.join(results, "pilot_test.json")):
            self.skipTest("no published results in this checkout")
        for width in PHONE_WIDTHS:
            for theme in ("dark", "light"):
                written = charts.render_figures(results, os.path.join(self.dir, f"{width}_{theme}"), theme, pilot_arm="gateway", width=width)
                self.assertIn("pilot_test_arms", [entry["name"] for entry in written])
                for entry in written:
                    with open(entry["path"], encoding="utf-8") as handle:
                        svg = handle.read()
                    # Counts only: the per-task figure names held-out tasks, which a failure must not print.
                    found = (len(charts.check_layout(svg)), sum(charts.ELLIPSIS in text for text in self.texts(svg)))
                    self.assertEqual(found, (0, 0), f"{entry['name']} at {width} ({theme}): (layout problems, cut texts)")


if __name__ == "__main__":
    unittest.main()
