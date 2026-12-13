"""Draw the short film for the write-up and the launch post from result files.

Every number and every tool name on screen is read from a scored pilot run
(``evals/results/pilot_*.json``) and the catalog result. Nothing is typed in here.
The film replays one task twice, side by side (the baseline setup and one UnrealCLI setup),
call by call as the lane server logged them, then shows what came back to the agents and the
averages per setup, and, when a long-session run has been scored (``--long``), what one
session of several tasks added and cost. Characters are those of tool results that reached the agent: a result the
agent received only part of (a page it did not page on from, a reply the gateway cut) is shown
as "received of returned".

This script is not part of the ``ucli`` package: it needs Pillow and ffmpeg.

    python media/make_film.py --pilot evals/results/pilot_test.json --out media/out/unrealcli.mp4

It also writes ``<out>.poster.png`` (the last frame of the replay scene). An image named
``.webp`` (``--poster``, ``--card``, ``--still``) is saved as WebP. What the write-up, the link
previews and the README use, from the repository root:

    python media/make_film.py --pilot evals/results/pilot_test.json --out media/out/film.mp4 --poster media/out/poster.webp --gif media/out/replay.gif
    python media/make_film.py --pilot evals/results/pilot_test.json --card 1600x900 --out media/out/cover.webp
    python media/make_film.py --pilot evals/results/pilot_test.json --card 1200x630 --out media/out/og.png
    python media/make_film.py --pilot evals/results/pilot_test.json --card 1280x640 --out media/out/github-social.png

then copy ``media/out/replay.gif`` to ``docs/figures/replay.gif`` (the README's animation) and run
``media/make_writeup.py``, which copies the film, the poster, the cover and ``og.png`` to the site.

``--shot <video>`` opens the film with a rendered clip of one task's result (``--shot-task`` names
the task; its request and its pass count are read from the task file and the result file, and
``--shot-alt`` says in words what the clip shows). The clip is not in the repository: it is
rendered from a sandbox project, which is engine content. Without ``--shot`` the film is drawn
from the result files alone. The published film is the first command above run once more with a
clip and without ``--gif`` (the README's animation comes from the film without the clip):

    python media/make_film.py --pilot evals/results/pilot_test.json --out media/out/film.mp4 --poster media/out/poster.webp --shot media/out/unreal-shot.mp4 --shot-task t6-seq-pillar-rise --shot-alt "<what the clip shows>"

That clip is the reference solution of ``t6-seq-pillar-rise`` applied to a copy of the sandbox
project (``ucli sandbox``), played inside a second level sequence that only adds one fixed
camera, and rendered offscreen at 1920x1080 with Movie Render Queue. Each film build also writes
``<out>.json``, which says what the film holds; the write-up's description of the film reads it.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

from replay import pick_task, trial_of  # media/replay.py: the write-up names the same task

W, H, FPS = 1920, 1080, 30
BG = (16, 16, 20)
TEXT = (232, 232, 236)
DIM = (138, 138, 148)
FAINT = (58, 58, 68)
ACCENT = (19, 175, 240)
AMBER = (210, 142, 5)
RED = (226, 77, 77)
GREEN = (72, 199, 142)
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
FONTS = {"regular": "segoeui.ttf", "bold": "segoeuib.ttf", "light": "segoeuil.ttf", "mono": "CascadiaMono.ttf"}
ARM_LABELS = {
    "stock": "Unreal's own tool search",
    "python": "Python path (instructed)",
    "map": "Pinned name map",
    "route": "UnrealCLI route call",
    "hook": "UnrealCLI prompt hook",
    "gateway": "UnrealCLI gateway",
    "route0": "UnrealCLI route call (before the fixes)",
}
OURS = ("route", "hook", "gateway")
MODEL_NAMES = {"claude-opus-5-5": "Claude Opus 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-haiku-5-5": "Claude Haiku 5.5"}
_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    key = (kind, size)
    if key not in _cache:
        path = os.path.join(FONT_DIR, FONTS[kind])
        _cache[key] = ImageFont.truetype(path if os.path.isfile(path) else os.path.join(FONT_DIR, "arial.ttf"), size)
    return _cache[key]


def mix(color: tuple[int, int, int], alpha: float, base: tuple[int, int, int] = BG) -> tuple[int, int, int]:
    alpha = max(0.0, min(1.0, alpha))
    return tuple(round(b + (c - b) * alpha) for c, b in zip(color, base))  # type: ignore[return-value]


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def fade(t: float, start: float, length: float = 0.5) -> float:
    return ease((t - start) / length)


def text(draw: ImageDraw.ImageDraw, xy: tuple[float, float], value: str, kind: str, size: int, color: tuple[int, int, int], alpha: float = 1.0, anchor: str = "la") -> None:
    if alpha > 0.01:
        draw.text(xy, value, font=font(kind, size), fill=mix(color, alpha), anchor=anchor)


def wrap(value: str, kind: str, size: int, width: int) -> list[str]:
    lines, current = [], ""
    for word in value.split():
        trial = f"{current} {word}".strip()
        if font(kind, size).getlength(trial) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    return lines + ([current] if current else [])


def save(image: Image.Image, path: str, quality: int = 92) -> None:
    """PNG, or WebP when the name ends in .webp (the site's cover and poster)."""
    if path.lower().endswith(".webp"):
        image.save(path, "WEBP", quality=quality, method=6)
    else:
        image.save(path)


def short_tool(name: str) -> str:
    parts = name.split(".")
    return ".".join(parts[-2:]) if len(parts) > 2 else name


# -- data ----------------------------------------------------------------------------------


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def request_of(repo: str, split: str, task: str) -> str:
    path = os.path.join(repo, "evals", "tasks", split, task, "task.json")
    return load(path)["request"] if os.path.isfile(path) else task


DISCOVERY_TOOLS = ("list_toolsets", "describe_toolsets", "describe_tools")
OWN_TOOLS = ("route", "find_tools", "where_used", "depends_on", "refresh")


def reading(result: dict, arm: str) -> tuple[float, float, float]:
    """Mean characters of tool results per trial that reached the agent under one setup, by what
    replied: the engine's discovery tools, UnrealCLI's own tools, every other tool (as on the
    benchmark page). A call log entry is [tool, characters returned, failed, seconds, characters received]."""
    rows = [row for row in result["trials"] if row["arm"] == arm and row["ran"] and not row["check_error"]]
    discovery = own = other = 0.0
    for row in rows:
        for target, _returned, _failed, _when, chars in row["call_log"]:
            if target in DISCOVERY_TOOLS:
                discovery += chars
            elif target in OWN_TOOLS or str(target).startswith("unrealcli."):
                own += chars
            else:
                other += chars
    count = max(1, len(rows))
    return discovery / count, own / count, other / count


# -- scenes --------------------------------------------------------------------------------

SHOT_SOURCES = {
    "reference": "Rendered in the Unreal Engine 5.9 Preview from the task's reference solution.",
    "agent": "Rendered in the Unreal Engine 5.9 Preview from what an agent built for this task.",
}


class Clip:
    """A rendered video, read frame by frame in the order the film is drawn."""

    def __init__(self, path: str) -> None:
        self.path = path
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, check=True,
        )
        self.seconds = float(probe.stdout.strip())
        self.decoder: subprocess.Popen | None = None
        self.index = -1
        self.current = Image.new("RGB", (W, H), BG)

    def frame(self, index: int) -> Image.Image:
        if self.decoder is None or index < self.index:
            if self.decoder is not None:
                self.decoder.kill()
            fit = f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
            self.decoder = subprocess.Popen(
                ["ffmpeg", "-loglevel", "error", "-i", self.path, "-vf", fit, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,  # stopped early when only part of the clip is drawn
            )
            self.index = -1
        assert self.decoder.stdout is not None
        while self.index < index:
            data = self.decoder.stdout.read(W * H * 3)
            if len(data) < W * H * 3:
                break  # past the end: hold the last frame
            self.current = Image.frombytes("RGB", (W, H), data)
            self.index += 1
        return self.current

    def close(self) -> None:
        if self.decoder is not None:
            self.decoder.kill()
            self.decoder.wait()
            self.decoder = None


def scene_shot(image: Image.Image, draw: ImageDraw.ImageDraw, t: float, clip: Clip, heading: str, request: str, note: str) -> None:
    """A rendered clip, full frame, with what it shows in a band along the bottom."""
    image.paste(clip.frame(int(t * FPS)))
    lines = wrap(f"“{request}”", "regular", 30, W - 192)[:2]
    top = H - 150 - 42 * len(lines)
    band = image.crop((0, top, W, H))
    image.paste(Image.blend(band, Image.new("RGB", band.size, BG), 0.78), (0, top))
    # No fade in, for the picture or the words: the film's first frame is what a player shows before it starts.
    text(draw, (96, top + 22), heading, "bold", 36, TEXT)
    for index, line in enumerate(lines):
        text(draw, (96, top + 76 + index * 42), line, "regular", 30, TEXT)
    text(draw, (96, H - 54), note, "regular", 24, DIM)


def scene_title(draw: ImageDraw.ImageDraw, t: float, catalog: dict) -> None:
    tools = catalog.get("tools") or catalog.get("tool_count") or 0
    toolsets = catalog.get("toolsets") or catalog.get("toolset_count") or 0
    headline = f"The Unreal Engine 5.9 Preview ships {tools:,} tools for AI agents."
    size = next(size for size in range(72, 40, -2) if font("bold", size).getlength(headline) <= W - 200)
    text(draw, (W / 2, 400), headline, "bold", size, TEXT, fade(t, 0.2), "ma")
    text(draw, (W / 2, 510), f"{toolsets} toolsets. Before an agent can use a tool, it has to find it.", "regular", 40, DIM, fade(t, 1.1), "ma")
    text(draw, (W / 2, 610), "This is what finding costs, measured on real agent runs.", "regular", 40, ACCENT, fade(t, 2.2), "ma")


def draw_column(draw: ImageDraw.ImageDraw, x: int, width: int, title: str, color: tuple[int, int, int], trial: dict, shown: float, scale: int, alpha: float, final: float, rows: int) -> None:
    """One run, call by call: what was called and how many characters of its result reached the
    agent. Where the agent got only part of a result (a first page it did not page on from, or
    the gateway's cut), the row says "received of returned"."""
    text(draw, (x, 300), title, "bold", 34, color, alpha)
    calls = trial["call_log"]
    row_h = min(34, int(540 / max(1, rows)))  # both columns use the longer run's row height
    size = 22 if row_h >= 30 else 18
    total = 0
    count = 0
    partial = False
    for index, (target, returned, failed, _when, received) in enumerate(calls):
        appear = shown - index
        if appear <= 0:
            break
        a = alpha * ease(appear * 2)
        y = 362 + index * row_h
        count += 1
        total += received
        tone = RED if failed else (AMBER if received >= 10000 else TEXT)
        text(draw, (x, y), f"{index + 1:>2}", "mono", size, DIM, a)
        partial = partial or returned > received
        amount = f"{received:,} of {returned:,}" if returned > received else f"{received:,}"
        text(draw, (x + width, y), amount, "mono", size, tone, a, "ra")
        # The name gets the room the number leaves, and is cut with a mark only if it must be.
        name = short_tool(target)
        room = width - 44 - font("mono", size).getlength(amount) - 20
        while len(name) > 4 and font("mono", size).getlength(name) > room:
            name = name[:-2] + "…"
        text(draw, (x + 44, y), name, "mono", size, tone, a)
        bar = int((width - 60) * min(1.0, received / scale) * ease(appear * 2))
        if bar > 0:
            draw.rectangle([x + 44, y + row_h - 6, x + 44 + bar, y + row_h - 4], fill=mix(tone, 0.55 * a))
    y = 940
    notes = []
    if any(received >= 10000 for _target, _returned, _failed, _when, received in calls):
        notes.append("amber: 10,000 characters or more")
    if partial:
        notes.append("\u201cA of B\u201d: the agent received A of a longer reply")
    if notes:
        text(draw, (x, y - 52), "   ".join(notes), "regular", 21, AMBER, alpha * 0.9)
    draw.line([x, y - 12, x + width, y - 12], fill=mix(FAINT, alpha), width=2)
    text(draw, (x, y), f"{count} tool calls", "bold", 30, TEXT, alpha)
    text(draw, (x + width, y), f"{total:,} characters received", "bold", 30, TEXT, alpha, "ra")
    if final > 0:
        text(draw, (x, y + 52), "tokens this task added to the context", "regular", 26, DIM, final)
        text(draw, (x + width, y + 46), f"{trial['task_context_tokens']:,}", "bold", 36, color, final, "ra")


def scene_replay(draw: ImageDraw.ImageDraw, t: float, request: str, left: dict, right: dict, labels: tuple[str, str], pace: float) -> None:
    a = fade(t, 0.0)
    text(draw, (96, 70), "One request, two real runs", "bold", 44, TEXT, a)
    for index, line in enumerate(wrap(f"\u201c{request}\u201d", "regular", 30, W - 192)[:3]):
        text(draw, (96, 140 + index * 42), line, "regular", 30, DIM, fade(t, 0.4))
    scale = max([entry[4] for entry in left["call_log"] + right["call_log"]] + [1])
    shown = max(0.0, (t - 1.6) / pace)
    longest = max(len(left["call_log"]), len(right["call_log"]))
    final = fade(t, 1.6 + longest * pace + 0.4)
    draw_column(draw, 96, 820, labels[0], DIM, left, shown, scale, a, final, longest)
    draw_column(draw, 1004, 820, labels[1], ACCENT, right, shown, scale, a, final, longest)
    if final > 0 and left["task_context_tokens"]:
        change = (right["task_context_tokens"] - left["task_context_tokens"]) / left["task_context_tokens"]
        text(draw, (W - 96, 70), f"{change:+.0%} tokens added", "bold", 44, GREEN if change < 0 else AMBER, final, "ra")


def scene_bars(draw: ImageDraw.ImageDraw, t: float, result: dict, metric: str, title: str, unit: str) -> None:
    arms = [arm for arm in result["arms_order"] if result["arms"][arm]["trials"]]
    tasks = len({row["task"] for row in result["trials"]})
    a = fade(t, 0.0)
    text(draw, (96, 70), title, "bold", 44, TEXT, a)
    kind = "held-out tasks" if result.get("split") == "test" else "development tasks"
    text(draw, (96, 136), f"{tasks} {kind}, {len(arms)} setups, {result['scored']} scored runs. Mean per task; lower is better.", "regular", 30, DIM, a)
    values = {arm: result["arms"][arm]["all"][metric]["mean"] for arm in arms}
    top = max(values.values()) or 1.0
    row_h = min(120, int(760 / len(arms)))
    for index, arm in enumerate(arms):
        y = 230 + index * row_h
        color = ACCENT if arm in OURS else DIM
        grow = ease((t - 0.5 - index * 0.15) / 0.9)
        text(draw, (96, y), ARM_LABELS.get(arm, arm), "regular", 30, TEXT if arm in OURS else DIM, a)
        width = int((W - 96 - 560) * values[arm] / top * grow)
        draw.rectangle([96, y + 44, 96 + max(2, width), y + 44 + min(40, row_h - 62)], fill=mix(color, a))
        text(draw, (96 + max(2, width) + 16, y + 40), f"{values[arm] * grow:,.0f} {unit}" if top >= 100 else f"{values[arm] * grow:,.1f} {unit}", "bold", 30, TEXT, a)
        passed = result["arms"][arm]
        text(draw, (W - 96, y + 40), f"{passed['passed']} of {passed['trials']} passed", "regular", 26, DIM, a, "ra")


def scene_reading(draw: ImageDraw.ImageDraw, t: float, result: dict, baseline: str, arm: str) -> None:
    """What the tools returned, per task: the catalog against everything else."""
    a = fade(t, 0.0)
    base = reading(result, baseline)
    ours = reading(result, arm)
    total = sum(base) or 1.0
    tasks = len({row["task"] for row in result["trials"]})
    text(draw, (96, 70), "What reaches an agent from its tools", "bold", 44, TEXT, a)
    text(draw, (96, 136), f"Mean characters of tool results received per task, {tasks} tasks, one task per session. Lower is better.", "regular", 30, DIM, a)
    left, width = 96, W - 192
    for index, (name, parts) in enumerate(((baseline, base), (arm, ours))):
        y = 290 + index * 300
        grow = ease((t - 0.5 - index * 0.9) / 1.0)
        text(draw, (left, y), ARM_LABELS.get(name, name), "bold", 34, TEXT if name in OURS else DIM, a)
        x = left
        for value, color in zip(parts, (AMBER, ACCENT, FAINT)):
            span = int(width * value / total * grow)
            if span > 0:
                draw.rectangle([x, y + 60, x + span, y + 130], fill=mix(color, a))
            x += span
        text(draw, (left, y + 150), f"{sum(parts) * grow:,.0f} characters", "bold", 32, TEXT, a)
        share = parts[0] / (sum(parts) or 1.0)
        note = f"{share:.0%} of it the engine's tool catalog (replies of its discovery tools)"
        text(draw, (left + 420, y + 152), note, "regular", 30, AMBER if index == 0 else DIM, a * fade(t, 1.4 + index * 0.9))
    y = 900
    for index, (label, color) in enumerate((("catalog discovery", AMBER), ("UnrealCLI's replies", ACCENT), ("every other tool", FAINT))):
        x = 96 + index * 420
        draw.rectangle([x, y + 8, x + 26, y + 34], fill=mix(color, a))
        text(draw, (x + 40, y), label, "regular", 28, DIM, a)


def long_arms(long: dict) -> list[str]:
    return [arm for arm in long.get("arms_order") or [] if (long["arms"].get(arm) or {}).get("sessions")]


def scene_long(draw: ImageDraw.ImageDraw, t: float, long: dict) -> None:
    """Long sessions (``ucli bench pilot score-sessions``): what one session of several tasks
    added to the context and what it cost, per setup, with the change against the baseline."""
    a = fade(t, 0.0)
    arms = long_arms(long)
    baseline = long.get("baseline")
    each = max(long["arms"][arm]["sessions"] for arm in arms)
    size = max(row["parts"] for row in long["sessions"])
    kind = "held-out tasks" if long.get("split") == "test" else "tasks"
    text(draw, (96, 70), f"And in one session of {size} tasks?", "bold", 44, TEXT, a)
    text(draw, (96, 136), f"One agent does {size} {kind} in a row. {each} session{'' if each == 1 else 's'} per setup, mean per session; lower is better.", "regular", 30, DIM, a)
    panels = (
        ("session_context_tokens", "Tokens the session added", lambda value: f"{value:,.0f}"),
        ("cost_usd", "Cost of the session at list prices", lambda value: f"${value:,.2f}"),
    )
    width = 820
    for column, (metric, title, show) in enumerate(panels):
        x = 96 + column * 908
        text(draw, (x, 250), title, "bold", 34, TEXT, fade(t, 0.3 + column * 0.4))
        values = {arm: long["arms"][arm]["per_session"][metric]["mean"] for arm in arms}
        top = max(values.values()) or 1.0
        for index, arm in enumerate(arms):
            y = 336 + index * 150
            ours = arm in OURS
            grow = ease((t - 0.6 - column * 0.4 - index * 0.15) / 0.9)
            text(draw, (x, y), ARM_LABELS.get(arm, arm), "regular", 30, TEXT if ours else DIM, a)
            bar = max(2, int((width - 330) * values[arm] / top * grow))
            draw.rectangle([x, y + 46, x + bar, y + 86], fill=mix(ACCENT if ours else DIM, a))
            shown = show(values[arm] * grow)
            text(draw, (x + bar + 16, y + 46), shown, "bold", 30, TEXT, a)
            change = (((long.get("paired_vs_baseline") or {}).get(arm) or {}).get("session_metrics") or {}).get(metric)
            if arm != baseline and change:
                relative = change["relative"]
                text(draw, (x + bar + 28 + font("bold", 30).getlength(shown), y + 46), f"{relative:+.0%}", "bold", 30, GREEN if relative < 0 else AMBER, fade(t, 2.0 + column * 0.4))
    passed = sum(long["arms"][arm]["passed"] for arm in arms)
    parts = sum(long["arms"][arm]["parts"] for arm in arms)
    text(draw, (96, 860), f"{passed} of {parts} requests passed their check. {each} session{'' if each == 1 else 's'} per setup: too few for an interval.", "regular", 30, DIM, fade(t, 2.8))


def scene_close(draw: ImageDraw.ImageDraw, t: float, result: dict, url: str, long: dict | None = None) -> None:
    model = ", ".join(MODEL_NAMES.get(name, name) for name in result.get("model") or [])
    reps = result.get("reps") or 1
    runs = "one run" if reps == 1 else f"{reps} runs"
    text(draw, (W / 2, 330), "What this does not show", "bold", 52, TEXT, fade(t, 0.2), "ma")
    if long:
        each = max(long["arms"][arm]["sessions"] for arm in long_arms(long))
        first = f"One model ({model}), one small sample project, {runs} of each, {each} long session{'' if each == 1 else 's'} per setup."
    else:
        first = f"One model ({model}), one small sample project, one task per session, {runs} of each."
    lines = [
        first,
        "AI agents wrote the tasks. Agents reached the editor through a command-line client.",
        "Every number in this film is read from the result files in the repository.",
    ]
    for index, line in enumerate(lines):
        text(draw, (W / 2, 440 + index * 62), line, "regular", 34, DIM, fade(t, 0.6 + index * 0.5), "ma")
    text(draw, (W / 2, 720), url, "bold", 44, ACCENT, fade(t, 2.2), "ma")


def draw_card(result: dict, catalog: dict, size: tuple[int, int], baseline: str, arm: str) -> Image.Image:
    """A still for link previews and the site's grid: one sentence, one number, and the bars of
    the baseline and UnrealCLI's current setups under it."""
    width, height = size
    scale = width / 1200
    image = Image.new("RGB", size, BG)
    draw = ImageDraw.Draw(image)

    def px(value: float) -> int:
        return int(round(value * scale))

    tools = catalog.get("tools") or 0
    entry = result["paired_vs_baseline"][arm]["metrics"]["task_context_tokens"]
    tasks = len({row["task"] for row in result["trials"]})
    kind = "held-out tasks" if result.get("split") == "test" else "development tasks"
    read = reading(result, baseline)
    share = read[0] / (sum(read) or 1.0)
    margin = px(64)
    draw.text((margin, px(46)), "UnrealCLI", font=font("bold", px(32)), fill=ACCENT)
    sentence = f"The Unreal Engine 5.9 Preview ships {tools:,} tools for AI agents. With its own tool search, {share:.0%} of what an agent got back per task was the catalog."
    headline = wrap(sentence, "bold", px(40), width - 2 * margin)[:3]
    for index, line in enumerate(headline):
        draw.text((margin, px(98 + index * 50)), line, font=font("bold", px(40)), fill=TEXT)
    arms = [name for name in result["arms_order"] if result["arms"][name]["trials"] and (name == baseline or name in OURS)]
    row_h = px(30)
    base_y = height - px(52) - len(arms) * row_h
    top = px(98 + len(headline) * 50 + 14)
    big = min(px(132), int((base_y - top - px(18)) / 1.18))
    number = f"{abs(entry['relative']):.0%}"
    draw.text((margin, top), number, font=font("bold", big), fill=GREEN)
    number_width = font("bold", big).getlength(number)
    lines = [
        # The number is the change in the mean over tasks, not each task's change.
        "less context added per task on average (tokens)" if entry["relative"] < 0 else "more context added per task on average (tokens)",
        f"with the {ARM_LABELS.get(arm, arm)}, against {ARM_LABELS.get(baseline, baseline)}",
        f"{tasks} {kind}, one per session, each graded inside the editor",
    ]
    step = int(big * 0.3)
    for index, line in enumerate(lines):
        draw.text((margin + number_width + px(28), top + int(big * 0.16) + index * step), line, font=font("regular", px(25)), fill=TEXT if index == 0 else DIM)
    values = {name: result["arms"][name]["all"]["task_context_tokens"]["mean"] for name in arms}
    biggest = max(values.values()) or 1.0
    left = px(400)
    for index, name in enumerate(arms):
        y = base_y + index * row_h
        color = ACCENT if name in OURS else FAINT
        draw.text((margin, y), ARM_LABELS.get(name, name), font=font("regular", px(19)), fill=TEXT if name in OURS else DIM)
        span = int((width - left - px(210)) * values[name] / biggest)
        draw.rectangle([left, y + px(5), left + span, y + px(21)], fill=color)
        draw.text((left + span + px(10), y), f"{values[name]:,.0f} tokens", font=font("regular", px(19)), fill=DIM)
    return image


# -- the film ------------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pilot", required=True, help="a scored pilot run (evals/results/pilot_*.json)")
    parser.add_argument("--catalog", default="evals/results/catalog_ue59.json")
    parser.add_argument("--out", required=True, help="the MP4 to write")
    parser.add_argument("--baseline", default="stock")
    parser.add_argument("--arm", default="gateway", help="the UnrealCLI setup the replay shows next to the baseline")
    parser.add_argument("--task", help="the task to replay (default: the one whose saving is closest to the average)")
    parser.add_argument("--url", default="github.com/Hengtime1012/UnrealCLI")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--still", type=float, help="write one frame at this second instead of the film")
    parser.add_argument("--poster", help="also write the poster here (the site's is a .webp); <out>.poster.png is always written")
    parser.add_argument("--card", help="write a still for link previews instead of the film: WIDTHxHEIGHT, for example 1200x630")
    parser.add_argument("--gif", help="also write the replay and the reading scenes as an animated GIF (960 pixels wide), for a README")
    parser.add_argument("--long", default="evals/results/pilot_long_test.json", help="a scored long-session run: when the file exists, the film shows it before the closing card")
    parser.add_argument("--shot", help="open the film with this rendered clip of one task's result (not in the repository: engine content)")
    parser.add_argument("--shot-task", help="the task the clip shows; its request and how often it was passed are read from the files")
    parser.add_argument("--shot-source", default="reference", choices=sorted(SHOT_SOURCES), help="what the clip was rendered from")
    parser.add_argument("--shot-alt", default="", help="one or two sentences on what the clip shows, for the film's text description on the write-up")
    args = parser.parse_args()

    result = load(args.pilot)
    catalog = load(args.catalog)
    catalog = catalog.get("catalog") or catalog
    if args.card:
        width, height = (int(part) for part in args.card.lower().split("x"))
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        save(draw_card(result, catalog, (width, height), args.baseline, args.arm), args.out)
        print(f"wrote {args.out} ({width}x{height})")
        return 0
    task = args.task or pick_task(result, args.baseline, args.arm)
    left, right = trial_of(result, task, args.baseline), trial_of(result, task, args.arm)
    request = request_of(args.repo, result.get("split") or "dev", task)
    longest = max(len(left["call_log"]), len(right["call_log"]))
    pace = max(0.2, min(0.5, 8.5 / max(1, longest)))
    replay_len = 1.6 + longest * pace + 3.4
    title_len = 4.4
    scenes = [
        (title_len, lambda i, d, t: scene_title(d, t, catalog)),
        (replay_len, lambda i, d, t: scene_replay(d, t, request, left, right, (ARM_LABELS.get(args.baseline, args.baseline), ARM_LABELS.get(args.arm, args.arm)), pace)),
        (5.6, lambda i, d, t: scene_reading(d, t, result, args.baseline, args.arm)),
        (6.0, lambda i, d, t: scene_bars(d, t, result, "task_context_tokens", "Tokens a task adds to the context", "tokens")),
    ]
    long = load(args.long) if args.long and os.path.isfile(args.long) else None
    if long and (long.get("kind") != "sessions" or not long_arms(long)):
        long = None
    if long:
        scenes.append((7.0, lambda i, d, t: scene_long(d, t, long)))
    scenes.append((6.0, lambda i, d, t: scene_close(d, t, result, args.url, long)))
    opening = 0.0  # seconds the rendered clip adds in front of the title
    clip: Clip | None = None
    if args.shot:
        if not args.shot_task:
            parser.error("--shot needs --shot-task: the clip's caption is read from the task and the result file")
        clip = Clip(args.shot)
        runs = [row for row in result["trials"] if row["task"] == args.shot_task and row["ran"] and not row["check_error"]]
        if not runs:
            parser.error(f"{args.shot_task} has no scored trial in {args.pilot}")
        kind = "held-out tasks" if result.get("split") == "test" else "development tasks"
        count = len({row["task"] for row in result["trials"]})
        heading = f"One of the {count} {kind}. Agents passed it in {sum(1 for row in runs if row['passed'])} of {len(runs)} runs."
        shot_request = request_of(args.repo, result.get("split") or "dev", args.shot_task)
        opening = min(8.0, clip.seconds)
        scenes.insert(0, (opening, lambda i, d, t: scene_shot(i, d, t, clip, heading, shot_request, SHOT_SOURCES[args.shot_source])))
    total = sum(length for length, _draw in scenes)

    def frame_at(seconds: float) -> Image.Image:
        image = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(image)
        start = 0.0
        for length, paint in scenes:
            if seconds < start + length or paint is scenes[-1][1]:
                local = seconds - start
                paint(image, draw, local)
                tail = length - local
                if 0 <= tail < 0.4 and paint is not scenes[-1][1]:  # fade each scene out
                    veil = Image.new("RGB", (W, H), BG)
                    image = Image.blend(image, veil, 1 - tail / 0.4)
                break
            start += length
        return image

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if args.still is not None:
        save(frame_at(args.still), args.out)
        if clip is not None:
            clip.close()
        print(f"wrote {args.out} (frame at {args.still:g} s of {total:.1f} s; task {task})")
        return 0
    command = [
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "slow", "-movflags", "+faststart", args.out,
    ]
    encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
    assert encoder.stdin is not None
    for index in range(int(total * FPS)):
        encoder.stdin.write(frame_at(index / FPS).tobytes())
    encoder.stdin.close()
    if encoder.wait() != 0:
        return 1
    poster = os.path.splitext(args.out)[0] + ".poster.png"
    # The poster: the end of the replay scene, or, for a film that opens with a rendered clip, a frame late in that clip.
    still = frame_at(opening * 0.72 if opening else title_len + replay_len - 0.6)
    still.save(poster)
    if clip is not None:
        clip.close()
    # What this film holds, for the write-up's text description of it (media/make_writeup.py).
    made = {
        "seconds": round(total, 1),
        "replay_task": task,
        "long_sessions": bool(long),
        "shot": {"task": args.shot_task, "seconds": round(opening, 1), "note": SHOT_SOURCES[args.shot_source], "alt": args.shot_alt.strip()} if args.shot else None,
    }
    with open(os.path.splitext(args.out)[0] + ".json", "w", encoding="utf-8") as handle:
        json.dump(made, handle, indent=1)
    print(f"wrote {args.out} ({total:.1f} s, task {task}) and {poster}")
    if args.poster:
        os.makedirs(os.path.dirname(os.path.abspath(args.poster)), exist_ok=True)
        save(still, args.poster, quality=90)
        print(f"wrote {args.poster}")
    if args.gif:
        # The two scenes that carry the result, cut from the film: one palette for all frames.
        cut = ["-ss", f"{opening + title_len:.2f}", "-t", f"{replay_len + 5.6 - 0.45:.2f}", "-i", args.out]
        graph = "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle"
        if subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *cut, "-filter_complex", graph, "-loop", "0", args.gif]).returncode != 0:
            return 1
        print(f"wrote {args.gif} ({os.path.getsize(args.gif) / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
