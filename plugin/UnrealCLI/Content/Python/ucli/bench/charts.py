"""SVG charts drawn from result files, with the standard library only.

Every figure in the README, the benchmark page, the website write-up and the launch post
comes from this module. A figure function takes a result dictionary that is already
loaded and returns the SVG together with a caption built from the same numbers, so no
number in an image or under it is typed by hand. ``render_figures`` draws the standard
set from whichever result files exist in ``evals/results``.

The drawings are plain on purpose, so that a browser, an ``<img>`` tag on GitHub and the
common rasterizers all show the same thing: shapes, text and presentation attributes, a
system font stack named in the file, and nothing else (no CSS, no filters, no
``foreignObject``, no external references). An SVG cannot measure its own text, so text
widths are estimated from Helvetica's metrics with a safety margin, and every layout
decision (wrapping, shrinking, dropping a label that would collide) uses that estimate.
``check_layout`` reads a finished SVG back and reports text that overlaps other text or
leaves the canvas, under the same estimate.

Text that carries meaning is wrapped rather than cut: titles, subtitles, source lines, panel
headings and row labels take as many lines as they need, and the row grows to fit. A chart
drawn narrower than ``NARROW_WIDTH`` is laid out for a phone: its subtitle wraps at full size
instead of shrinking, small multiples stack in one column, and horizontal bars put each label
above its bar when a label column would leave the bars too little room.

Two themes. ``dark`` is for the website: the site's background (#101014), text and accent.
``light`` is for GitHub: a transparent background and mid-tone inks that read on GitHub's
white page and on its dark one (marks keep at least 3:1 contrast on both; text 4.35:1 on
both, about the most one gray can reach on two backgrounds that far apart). In each theme the
three series colors stay apart on every pair under simulated protanopia and deuteranopia
(OKLab distance of at least 12).
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import html
import json
import math
import os
import re
import statistics
import sys
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

__all__ = [
    "THEMES",
    "Theme",
    "Figure",
    "bar_chart",
    "hbar_chart",
    "vbar_chart",
    "log_bar_chart",
    "grouped_bar_chart",
    "dumbbell_chart",
    "stacked_bar_chart",
    "line_chart",
    "scatter_chart",
    "small_multiples",
    "social_card",
    "catalog_figure",
    "pack_quality_figure",
    "pack_size_figure",
    "recall_figure",
    "pilot_arms_figure",
    "pilot_paired_figure",
    "pilot_tasks_figure",
    "pilot_context_figure",
    "social_card_figure",
    "render_figures",
    "check_layout",
    "text_width",
    "fmt_int",
    "fmt_number",
    "fmt_pct",
    "nice_ticks",
    "add_charts_parser",
    "run_charts_command",
]

Format = Callable[[float], str]
Rect = tuple[float, float, float, float]

FONT_STACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
MINUS = "\u2212"
ELLIPSIS = "\u2026"
TIMES = "\u00d7"
DOT = "\u00b7"
DASH = "\u2013"
# A chart drawn narrower than this is laid out for a phone: text wraps instead of shrinking or
# being cut, and small multiples stack in one column.
NARROW_WIDTH = 520


# -- themes ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Theme:
    """The inks of one background. ``background`` None means transparent."""

    name: str
    background: str | None
    text: str
    dim: str
    grid: str
    grid_opacity: float
    axis: str
    axis_opacity: float
    series: tuple[str, str, str]
    neutral: str
    track: str
    track_opacity: float


THEMES: dict[str, Theme] = {
    # The website. Series 2 and 3 are the amber and magenta that stay apart from the
    # accent and from each other under simulated colorblindness on this background.
    "dark": Theme(
        name="dark",
        background="#101014",
        text="#d0d0d0",
        dim="#888888",
        grid="#2a2a32",
        grid_opacity=1.0,
        axis="#4a4a55",
        axis_opacity=1.0,
        series=("#13aff0", "#d28e05", "#e24d8b"),
        neutral="#6b6b75",
        track="#2a2a32",
        track_opacity=1.0,
    ),
    # GitHub: transparent, so every ink is a mid tone that reads on both page colors.
    "light": Theme(
        name="light",
        background=None,
        text="#78797d",
        dim="#78797d",
        grid="#8b949e",
        grid_opacity=0.35,
        axis="#8b949e",
        axis_opacity=0.9,
        series=("#1a86d4", "#c27a00", "#d4497f"),
        neutral="#8b949e",
        track="#8b949e",
        track_opacity=0.25,
    ),
}


def get_theme(theme: str | Theme) -> Theme:
    if isinstance(theme, Theme):
        return theme
    try:
        return THEMES[theme]
    except KeyError:
        raise ValueError(f"unknown theme {theme!r}; known: {', '.join(sorted(THEMES))}") from None


# -- text -----------------------------------------------------------------------------------

# Advance widths in thousandths of an em for printable ASCII (32 to 126), from Helvetica and
# Helvetica Bold. System sans faces are close to these; WIDTH_SAFETY covers the wider ones.
_REGULAR = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)  # fmt: skip
_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)  # fmt: skip
_EXTRA = {
    "\u2212": 584, "\u00d7": 584, "\u2026": 1000, "\u2013": 556, "\u2014": 1000, "\u2248": 584,
    "\u00b7": 278, "\u2019": 222, "\u2018": 222, "\u201c": 333, "\u201d": 333, "\u2265": 584,
    "\u2264": 584, "\u00b1": 584, "\u2192": 1000, "\u2022": 350, "\u00b0": 400,
}  # fmt: skip
WIDTH_SAFETY = 1.08
ASCENT = 0.75  # of the font size, above the baseline, for layout and overlap checks
DESCENT = 0.22


def text_width(text: str, size: float, bold: bool = False) -> float:
    """Estimated advance width of ``text`` at ``size`` pixels in a system sans face."""
    table = _BOLD if bold else _REGULAR
    units = 0
    for char in str(text):
        code = ord(char)
        if 32 <= code <= 126:
            units += table[code - 32]
        elif char in _EXTRA:
            units += _EXTRA[char]
        elif unicodedata.combining(char):
            continue
        elif unicodedata.east_asian_width(char) in ("W", "F"):
            units += 1000
        else:
            units += 600
    return units * size / 1000.0 * WIDTH_SAFETY


def ellipsize(text: str, size: float, max_width: float, bold: bool = False) -> str:
    """``text`` cut with an ellipsis so that it fits ``max_width``."""
    text = str(text)
    if text_width(text, size, bold) <= max_width:
        return text
    while text and text_width(text.rstrip() + ELLIPSIS, size, bold) > max_width:
        text = text[:-1]
    return text.rstrip() + ELLIPSIS if text else ""


def wrap_text(text: str, size: float, max_width: float, bold: bool = False, max_lines: int = 2) -> list[str]:
    """Greedy word wrap into at most ``max_lines`` lines; the last one is cut if it must be."""
    words = str(text).split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}" if current else word
        if not current or text_width(trial, size, bold) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [" ".join(lines[max_lines - 1 :])]
    return [ellipsize(line, size, max_width, bold) for line in lines]


_BREAKS = re.compile(r"(?<=[-_/])")  # where a word too wide for a line may break


def _units(text: str, size: float, max_width: float, bold: bool) -> list[tuple[str, bool]]:
    """The pieces a line may break between, each with whether a space goes before it: whole
    words, except that a word too wide for a line breaks after its hyphens, underscores and
    slashes, and between characters when a piece is still too wide."""
    units: list[tuple[str, bool]] = []
    for word in str(text).split():
        if text_width(word, size, bold) <= max_width:
            units.append((word, True))
            continue
        spaced = True
        for piece in (part for part in _BREAKS.split(word) if part):
            while len(piece) > 1 and text_width(piece, size, bold) > max_width:
                cut = len(piece) - 1
                while cut > 1 and text_width(piece[:cut], size, bold) > max_width:
                    cut -= 1
                units.append((piece[:cut], spaced))
                piece, spaced = piece[cut:], False
            units.append((piece, spaced))
            spaced = False
    return units


def _fill(units: Sequence[tuple[str, bool]], size: float, max_width: float, bold: bool) -> list[str]:
    """Greedy fill: each line takes pieces until the next one would pass ``max_width``."""
    lines: list[str] = []
    current = ""
    for piece, spaced in units:
        trial = current + (" " if spaced and current else "") + piece
        if current and text_width(trial, size, bold) > max_width:
            lines.append(current)
            current = piece
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


def wrap_lines(text: str, size: float, max_width: float, bold: bool = False, *, balance: bool = False) -> list[str]:
    """Word wrap onto as many lines as ``text`` needs, never cutting it (see ``_units`` for a
    word too wide for a line). ``balance`` evens the lines out, for a label or a title, instead
    of filling each line in turn."""
    units = _units(text, size, max_width, bold)
    lines = _fill(units, size, max_width, bold)
    if balance and len(lines) > 1:
        low, high = max(text_width(piece, size, bold) for piece, _spaced in units), float(max_width)
        for _step in range(24):  # the narrowest width that keeps the same number of lines
            middle = (low + high) / 2
            if len(_fill(units, size, middle, bold)) <= len(lines):
                high = middle
            else:
                low = middle
        lines = _fill(units, size, high, bold)
    return lines


def _complete(lines: Sequence[str], text: str) -> bool:
    """Whether wrapped ``lines`` still hold every word of ``text``, uncut."""
    return " ".join(lines).split() == str(text).split()


def fit_line(text: str, size: float, min_size: float, max_width: float, bold: bool = False) -> tuple[str, float]:
    """One line: shrink it down to ``min_size``, then cut it with an ellipsis."""
    text = str(text)
    while size > min_size and text_width(text, size, bold) > max_width:
        size = max(min_size, size - 0.5)
    return ellipsize(text, size, max_width, bold), size


# -- numbers --------------------------------------------------------------------------------


def fmt_number(value: float, digits: int | None = None) -> str:
    """``value`` with thousands separators and a true minus sign; digits by size if not given."""
    value = float(value)
    if digits is None:
        size = abs(value)
        digits = 0 if size >= 100 else 1 if size >= 1 else 2
    text = f"{abs(value):,.{digits}f}"
    if value < 0 and any(char not in "0.," for char in text):
        return MINUS + text
    return text


def fmt_int(value: float) -> str:
    return fmt_number(round(float(value)), 0)


def fmt_pct(value: float, digits: int = 1) -> str:
    """A share (0.642) as a percentage (64.2%)."""
    return fmt_number(float(value) * 100.0, digits) + "%"


def fmt_one(value: float) -> str:
    return fmt_number(value, 1)


def fmt_points(value: float) -> str:
    """A difference of two shares in percentage points."""
    return fmt_number(float(value) * 100.0, 1) + " pts"


def fmt_signed(text: str) -> str:
    """A formatted number with a plus sign when it is above zero."""
    head = text.split(" ")[0]
    if text.startswith(MINUS) or not any(char not in "0.,%" for char in head):
        return text
    return "+" + text


def auto_format(values: Iterable[Any]) -> Format:
    """A formatter whose digits suit the largest of ``values``."""
    finite = [abs(float(v)) for v in values if v is not None and math.isfinite(float(v))]
    top = max(finite, default=0.0)
    digits = 0 if top >= 100 else 1 if top >= 1 else 2
    return lambda value: fmt_number(value, digits)


def nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    """Round tick values that cover ``lo`` to ``hi``: steps of 1, 2, 2.5 or 5 times a power of ten."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        lo, hi = 0.0, 1.0
    if hi < lo:
        lo, hi = hi, lo
    if hi == lo:
        hi = lo + (abs(lo) or 1.0)
    raw = (hi - lo) / max(1, target - 1)
    power = 10.0 ** math.floor(math.log10(raw))
    step = power * 10.0
    for multiple in (1.0, 2.0, 2.5, 5.0, 10.0):
        if multiple * power >= raw * (1 - 1e-9):
            step = multiple * power
            break
    start = math.floor(lo / step + 1e-9) * step
    end = math.ceil(hi / step - 1e-9) * step
    count = max(1, int(round((end - start) / step)))
    return [_clean(start + index * step) for index in range(count + 1)]


def _clean(value: float) -> float:
    value = round(value, 10)
    return 0.0 if value == 0 else value


def _decimals(step: float) -> int:
    """Digits after the point that show every multiple of ``step`` exactly."""
    for digits in range(7):
        if abs(round(step, digits) - step) <= 1e-9 * max(1.0, abs(step)):
            return digits
    return 6


def _tick_formatter(ticks: Sequence[float], percent: bool = False) -> Format:
    step = abs(ticks[1] - ticks[0]) if len(ticks) > 1 else 1.0
    if percent:
        digits = _decimals(step * 100.0)
        return lambda value: fmt_number(value * 100.0, digits) + "%"
    digits = _decimals(step)
    return lambda value: fmt_number(value, digits)


def _log_tick(value: float) -> str:
    return fmt_number(value, max(0, -int(round(math.log10(value)))))


def _num(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _opt(value: Any) -> float | None:
    return None if value is None else _num(value)


class _Scale:
    """Maps data values to pixels, linearly or on a base-10 log scale."""

    def __init__(self, lo: float, hi: float, a: float, b: float, log: bool = False):
        self.lo, self.hi, self.a, self.b, self.log = lo, hi, a, b, log

    def __call__(self, value: float) -> float:
        if self.log:
            value = max(value, self.lo)
            span = math.log10(self.hi) - math.log10(self.lo)
            share = (math.log10(value) - math.log10(self.lo)) / span if span else 0.5
        else:
            share = (value - self.lo) / (self.hi - self.lo) if self.hi != self.lo else 0.5
        return self.a + share * (self.b - self.a)


def _linear_domain(values: Iterable[Any], *, percent: bool = False, domain: Sequence[Any] | None = None, include_zero: bool = True, target: int = 5) -> tuple[float, float, list[float]]:
    """Domain ends and ticks for ``values``; shares are drawn on the whole 0 to 100% scale."""
    if domain is not None and domain[0] is not None and domain[1] is not None:
        lo, hi = float(domain[0]), float(domain[1])
        if hi <= lo:
            hi = lo + 1.0
        ticks = [tick for tick in nice_ticks(lo, hi, target) if lo - 1e-9 <= tick <= hi + 1e-9]
        return lo, hi, ticks or [lo, hi]
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    lo, hi = min(finite, default=0.0), max(finite, default=0.0)
    if domain is not None:
        lo = lo if domain[0] is None else float(domain[0])
        hi = hi if domain[1] is None else float(domain[1])
    if include_zero:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if percent and lo >= 0.0 and hi <= 1.0:
        hi = 1.0
    if hi <= lo:
        hi = lo + 1.0
    ticks = nice_ticks(lo, hi, target)
    return ticks[0], ticks[-1], ticks


def _fitted_ticks(values: Iterable[Any], span: float, s: float, *, percent: bool = False, domain: Sequence[Any] | None = None, include_zero: bool = True, tick_fmt: Format | None = None) -> tuple[float, float, list[float], Format]:
    """A linear domain whose tick labels fit side by side in ``span`` pixels: the step grows
    (fewer ticks) rather than labels being dropped here and there."""
    values = list(values)
    for target in (5, 4, 3, 2):
        lo, hi, ticks = _linear_domain(values, percent=percent, domain=domain, include_zero=include_zero, target=target)
        fmt = tick_fmt or _tick_formatter(ticks, percent)
        widest = max(text_width(fmt(tick), 11.0 * s) for tick in ticks)
        if len(ticks) < 2 or span / (len(ticks) - 1) >= widest + 10.0 * s:
            break
    return lo, hi, ticks, fmt


def _thin_decades(ticks: list[float], scale: "_Scale", s: float, fmt: Format) -> list[float]:
    """Labels for every decade, or for every second or third one when they would not fit side by side."""
    if len(ticks) < 2:
        return ticks
    gap = abs(scale(ticks[1]) - scale(ticks[0]))
    for every in (1, 2, 3):
        kept = ticks[::every]
        if gap * every >= max(text_width(fmt(tick), 11.0 * s) for tick in kept) + 10.0 * s:
            return kept
    return ticks[::3]


def _log_domain(values: Iterable[float]) -> tuple[float, float, list[float]]:
    """A log domain from the decade below the smallest value (so it still gets a visible bar)
    to just past the largest, with a tick at every decade in between."""
    positives = [v for v in values if v is not None and v > 0 and math.isfinite(v)]
    if not positives:
        return 1.0, 10.0, [1.0, 10.0]
    lo_exp = math.ceil(math.log10(min(positives)) - 1e-9) - 1
    lo = 10.0**lo_exp
    hi = max(max(positives) * 1.05, lo * 10.0)
    hi_exp = math.floor(math.log10(hi) + 1e-9)
    return lo, hi, [10.0**exp for exp in range(lo_exp, hi_exp + 1)]


# -- colors ---------------------------------------------------------------------------------


def _rgb(color: str) -> tuple[float, float, float] | None:
    match = re.fullmatch(r"#([0-9a-fA-F]{6})", str(color or ""))
    if not match:
        return None
    raw = match.group(1)
    return int(raw[0:2], 16) / 255.0, int(raw[2:4], 16) / 255.0, int(raw[4:6], 16) / 255.0


def _luminance(color: str) -> float:
    rgb = _rgb(color)
    if rgb is None:
        return 0.2

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two ``#rrggbb`` colors."""
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _ink_on(fill: str) -> str:
    """White or near-black, whichever reads better on ``fill``."""
    return "#ffffff" if contrast("#ffffff", fill) >= contrast("#0b0b0b", fill) else "#0b0b0b"


# -- the SVG writer -------------------------------------------------------------------------

_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _esc(text: Any) -> str:
    return html.escape(_NOT_XML.sub("", str(text)), quote=True)


def _n(value: float) -> str:
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _crisp(value: float) -> float:
    """A coordinate for a 1px line that lands on whole pixels."""
    return math.floor(value) + 0.5


class _Svg:
    def __init__(self, width: int, height: int):
        self.width = int(width)
        self.height = int(height)
        self.body: list[str] = []

    def rect(self, x: float, y: float, w: float, h: float, fill: str, *, rx: float = 0.0, opacity: float = 1.0) -> None:
        if w <= 0 or h <= 0:
            return
        extra = f' rx="{_n(rx)}"' if rx > 0 else ""
        if opacity < 1:
            extra += f' fill-opacity="{_n(opacity)}"'
        self.body.append(f'<rect x="{_n(x)}" y="{_n(y)}" width="{_n(w)}" height="{_n(h)}" fill="{fill}"{extra}/>')

    def line(self, x1: float, y1: float, x2: float, y2: float, stroke: str, width: float = 1.0, *, opacity: float = 1.0, cap: str = "") -> None:
        extra = f' stroke-opacity="{_n(opacity)}"' if opacity < 1 else ""
        if cap:
            extra += f' stroke-linecap="{cap}"'
        self.body.append(f'<line x1="{_n(x1)}" y1="{_n(y1)}" x2="{_n(x2)}" y2="{_n(y2)}" stroke="{stroke}" stroke-width="{_n(width)}"{extra}/>')

    def path(self, d: str, *, fill: str = "none", stroke: str = "", width: float = 0.0, opacity: float = 1.0, join: str = "", cap: str = "") -> None:
        extra = ""
        if stroke:
            extra += f' stroke="{stroke}" stroke-width="{_n(width)}"'
        if opacity < 1:
            extra += f' {"fill" if fill != "none" else "stroke"}-opacity="{_n(opacity)}"'
        if join:
            extra += f' stroke-linejoin="{join}"'
        if cap:
            extra += f' stroke-linecap="{cap}"'
        self.body.append(f'<path d="{d}" fill="{fill}"{extra}/>')

    def circle(self, cx: float, cy: float, r: float, fill: str, *, stroke: str | None = None, width: float = 0.0) -> None:
        extra = f' stroke="{stroke}" stroke-width="{_n(width)}"' if stroke and width > 0 else ""
        self.body.append(f'<circle cx="{_n(cx)}" cy="{_n(cy)}" r="{_n(r)}" fill="{fill}"{extra}/>')

    def text(self, x: float, y: float, content: str, size: float, fill: str, *, anchor: str = "start", bold: bool = False) -> None:
        if not str(content):
            return
        attrs = f'x="{_n(x)}" y="{_n(y)}" font-size="{_n(size)}" fill="{fill}"'
        if anchor != "start":
            attrs += f' text-anchor="{anchor}"'
        if bold:
            attrs += ' font-weight="bold"'
        self.body.append(f"<text {attrs}>{_esc(content)}</text>")

    def render(self, theme: Theme, title: str, desc: str) -> str:
        uid = "ucli-" + hashlib.sha1(f"{title}\n{desc}".encode("utf-8", "replace")).hexdigest()[:10]
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" viewBox="0 0 {self.width} {self.height}" '
            f'role="img" aria-labelledby="{uid}-title {uid}-desc" font-family="{FONT_STACK}">',
            f'<title id="{uid}-title">{_esc(title)}</title>',
            f'<desc id="{uid}-desc">{_esc(desc)}</desc>',
        ]
        if theme.background:
            parts.append(f'<rect width="{self.width}" height="{self.height}" fill="{theme.background}"/>')
        parts += self.body
        parts.append("</svg>")
        return "\n".join(parts) + "\n"


def _text_block(svg: _Svg, x: float, cy: float, lines: Sequence[str], size: float, color: str, *, anchor: str = "start", bold: bool = False) -> None:
    """Lines of text centered vertically on ``cy``."""
    step = size * 1.22
    first = cy - (len(lines) - 1) * step / 2 + 0.35 * size
    for index, line in enumerate(lines):
        svg.text(x, first + index * step, line, size, color, anchor=anchor, bold=bold)


def _no_data(svg: _Svg, theme: Theme, rect: Rect, s: float) -> None:
    x, y, w, h = rect
    svg.text(x + w / 2, y + h / 2 + 0.35 * 13 * s, "No data", 13 * s, theme.dim, anchor="middle")


def _x_tick_labels(svg: _Svg, theme: Theme, scale: _Scale, ticks: Sequence[float], fmt: Format, baseline: float, s: float, left: float, right: float) -> None:
    """Tick labels under a horizontal axis, skipping any that would touch the one before."""
    size = 11.0 * s
    last_right = -math.inf
    for tick in ticks:
        text = fmt(tick)
        width = text_width(text, size)
        start = min(max(scale(tick) - width / 2, left), right - width)
        if start < last_right + 8 * s:
            continue
        svg.text(start + width / 2, baseline, text, size, theme.dim, anchor="middle")
        last_right = start + width


def _y_tick_labels(svg: _Svg, theme: Theme, scale: _Scale, ticks: Sequence[float], fmt: Format, right: float, s: float) -> None:
    """Tick labels left of a vertical axis, skipping any that would touch the one below."""
    size = 11.0 * s
    last_top = math.inf
    for tick in sorted(ticks):
        baseline = scale(tick) + 0.35 * size
        if baseline + DESCENT * size > last_top - 2 * s:
            continue
        svg.text(right, baseline, fmt(tick), size, theme.dim, anchor="end")
        last_top = baseline - ASCENT * size


def _hbar_shape(svg: _Svg, x0: float, x1: float, cy: float, thick: float, color: str, radius: float, opacity: float = 1.0) -> None:
    """A horizontal bar from ``x0`` (the baseline, square) to ``x1`` (the data end, rounded)."""
    length = abs(x1 - x0)
    if length < 0.5 or thick <= 0:
        return
    r = min(radius, thick / 2, length)
    top, bottom = cy - thick / 2, cy + thick / 2
    if x1 >= x0:
        d = (f"M{_n(x0)} {_n(top)}H{_n(x1 - r)}A{_n(r)} {_n(r)} 0 0 1 {_n(x1)} {_n(top + r)}V{_n(bottom - r)}"
             f"A{_n(r)} {_n(r)} 0 0 1 {_n(x1 - r)} {_n(bottom)}H{_n(x0)}Z")  # fmt: skip
    else:
        d = (f"M{_n(x0)} {_n(top)}H{_n(x1 + r)}A{_n(r)} {_n(r)} 0 0 0 {_n(x1)} {_n(top + r)}V{_n(bottom - r)}"
             f"A{_n(r)} {_n(r)} 0 0 0 {_n(x1 + r)} {_n(bottom)}H{_n(x0)}Z")  # fmt: skip
    svg.path(d, fill=color, opacity=opacity)


def _vbar_shape(svg: _Svg, y0: float, y1: float, cx: float, thick: float, color: str, radius: float) -> None:
    """A vertical bar from ``y0`` (the baseline, square) to ``y1`` (the data end, rounded)."""
    length = abs(y1 - y0)
    if length < 0.5 or thick <= 0:
        return
    r = min(radius, thick / 2, length)
    left, right = cx - thick / 2, cx + thick / 2
    if y1 <= y0:
        d = (f"M{_n(left)} {_n(y0)}V{_n(y1 + r)}A{_n(r)} {_n(r)} 0 0 1 {_n(left + r)} {_n(y1)}H{_n(right - r)}"
             f"A{_n(r)} {_n(r)} 0 0 1 {_n(right)} {_n(y1 + r)}V{_n(y0)}Z")  # fmt: skip
    else:
        d = (f"M{_n(left)} {_n(y0)}V{_n(y1 - r)}A{_n(r)} {_n(r)} 0 0 0 {_n(left + r)} {_n(y1)}H{_n(right - r)}"
             f"A{_n(r)} {_n(r)} 0 0 0 {_n(right)} {_n(y1 - r)}V{_n(y0)}Z")  # fmt: skip
    svg.path(d, fill=color)


def _pieces(a: float, b: float, lo: float, hi: float) -> list[tuple[float, float, bool]]:
    """``a`` to ``b`` split into the parts outside and inside ``lo`` to ``hi``: (start, end, inside)."""
    if hi - lo <= 0.5 or b <= lo or a >= hi:
        return [(a, b, False)]
    out = []
    if a < lo:
        out.append((a, lo, False))
    out.append((max(a, lo), min(b, hi), True))
    if b > hi:
        out.append((hi, b, False))
    return [piece for piece in out if piece[1] - piece[0] > 0.01]


def _whisker(svg: _Svg, theme: Theme, a: float, b: float, at: float, cap: float, bar_lo: float, bar_hi: float, fill: str, s: float, vertical: bool = False) -> None:
    """An interval line with end caps. Where it crosses its own bar it takes the ink that
    reads on the bar; elsewhere the text ink, so it reads on any background."""
    a, b = sorted((a, b))
    inside_ink = _ink_on(fill)
    width = 1.5 * s

    def draw(p: float, q: float, r: float, t: float, ink: str) -> None:
        if vertical:
            svg.line(r, p, t, q, ink, width)
        else:
            svg.line(p, r, q, t, ink, width)

    for start, end, inside in _pieces(a, b, bar_lo, bar_hi):
        draw(start, end, at, at, inside_ink if inside else theme.text)
    for edge in (a, b):
        inside = bar_hi - bar_lo > 0.5 and bar_lo + 0.01 < edge < bar_hi - 0.01
        draw(edge, edge, at - cap, at + cap, inside_ink if inside else theme.text)


# -- the frame: title, subtitle, legend, footer ---------------------------------------------


def _legend_entries(legend: Iterable[Any]) -> list[dict[str, Any]]:
    entries = []
    for entry in legend or ():
        if isinstance(entry, Mapping):
            entries.append({"name": str(entry.get("name", "")), "color": entry.get("color") or "#888888", "kind": entry.get("kind") or "box", "opacity": float(entry.get("opacity", 1.0))})
        else:
            name, color, *rest = entry
            entries.append({"name": str(name), "color": color, "kind": rest[0] if rest else "box", "opacity": float(rest[1]) if len(rest) > 1 else 1.0})
    return entries


class _Frame:
    """Measures and draws what surrounds a plot: title, subtitle, legend and source line."""

    def __init__(self, width: int, theme: Theme, title: str, subtitle: str, source: str, note: str, legend: Iterable[Any], s: float = 1.0):
        self.width, self.theme, self.s = width, theme, s
        self.pad = 24.0 * s
        self.inner = width - 2 * self.pad
        self.narrow = width < NARROW_WIDTH
        self.source, self.note = str(source or ""), str(note or "")
        self.title_size = 20.0 * s
        self.title_lines = wrap_lines(title, self.title_size, self.inner, bold=True, balance=True)
        self.subtitle_size, self.subtitle_lines = self._fit_subtitle(str(subtitle or ""))
        self.legend_size = 12.5 * s
        self.legend_rows = self._layout_legend(_legend_entries(legend))
        y = self.pad + ASCENT * self.title_size
        self.title_y = []
        for _line in self.title_lines:
            self.title_y.append(y)
            y += self.title_size * 1.25
        y = self.title_y[-1] if self.title_y else self.pad
        self.subtitle_y = []
        for index, _line in enumerate(self.subtitle_lines):
            y += self.subtitle_size * (1.3 if index else 1.6)
            self.subtitle_y.append(y)
        self.legend_y = []
        for row in self.legend_rows:
            y += self.legend_size * 2.0
            self.legend_y.append(y)
            y += (max(len(entry["lines"]) for entry in row) - 1) * self.legend_size * 1.25  # a wrapped entry
        self.top = y + 22.0 * s
        self.footer_size = 11.5 * s
        self.footer_step = self.footer_size * 1.3
        note_width = text_width(self.note, self.footer_size) if self.note else 0.0
        self.show_note = 0 < note_width <= self.inner * 0.4
        room = self.inner - (note_width + 24.0 * s if self.show_note else 0.0)
        self.footer_lines = wrap_lines(f"Source: {self.source}", self.footer_size, room) if self.source else []
        self.bottom = 18.0 * s + self.footer_size + 12.0 * s + max(0, len(self.footer_lines) - 1) * self.footer_step

    def _fit_subtitle(self, subtitle: str) -> tuple[float, list[str]]:
        """The subtitle on one line, shrunk a little if that is all it takes; otherwise wrapped
        at full size. On a narrow chart it always wraps at full size: shrunk text would be too
        small to read on a phone."""
        size = 14.0 * self.s
        if not subtitle:
            return size, []
        if not self.narrow:
            line, fitted = fit_line(subtitle, size, 11.5 * self.s, self.inner)
            if line == subtitle:
                return fitted, [line]
        return size, wrap_lines(subtitle, size, self.inner)

    def _layout_legend(self, entries: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        s, size = self.s, self.legend_size
        rows: list[list[dict[str, Any]]] = []
        row: list[dict[str, Any]] = []
        used = 0.0
        for entry in entries:
            swatch = (14.0 if entry["kind"] == "line" else 12.0) * s
            entry["lines"] = wrap_lines(entry["name"], size, self.inner - swatch - 6 * s, balance=True) or [""]
            entry["swatch"] = swatch
            entry["width"] = swatch + 6 * s + max(text_width(line, size) for line in entry["lines"])
            gap = 18.0 * s if row else 0.0
            if row and used + gap + entry["width"] > self.inner:
                rows.append(row)
                row, used, gap = [], 0.0, 0.0
            row.append(entry)
            used += gap + entry["width"]
        if row:
            rows.append(row)
        return rows

    def draw(self, svg: _Svg, height: int) -> None:
        t, s = self.theme, self.s
        for line, y in zip(self.title_lines, self.title_y):
            svg.text(self.pad, y, line, self.title_size, t.text, bold=True)
        for line, y in zip(self.subtitle_lines, self.subtitle_y):
            svg.text(self.pad, y, line, self.subtitle_size, t.dim)
        for row, baseline in zip(self.legend_rows, self.legend_y):
            x = self.pad
            mid = baseline - 0.35 * self.legend_size
            for entry in row:
                if entry["kind"] == "dot":
                    svg.circle(x + 6 * s, mid, 5 * s, entry["color"])
                elif entry["kind"] == "line":
                    svg.line(x, mid, x + entry["swatch"], mid, entry["color"], 2.5 * s, cap="round")
                else:
                    svg.rect(x, mid - 6 * s, 12 * s, 12 * s, entry["color"], rx=2 * s, opacity=entry["opacity"])
                for index, line in enumerate(entry["lines"]):
                    svg.text(x + entry["swatch"] + 6 * s, baseline + index * self.legend_size * 1.25, line, self.legend_size, t.text)
                x += entry["width"] + 18 * s
        baseline = height - 12.0 * s
        size = self.footer_size
        for index, line in enumerate(self.footer_lines):
            svg.text(self.pad, baseline - (len(self.footer_lines) - 1 - index) * self.footer_step, line, size, t.dim)
        if self.show_note:
            svg.text(self.width - self.pad, baseline, self.note, size, t.dim, anchor="end")


class _Chart:
    """A frame and a canvas: sizes the plot area, then wraps the drawing into the SVG."""

    def __init__(self, *, title: str, subtitle: str, source: str, note: str, theme: str | Theme, width: int, legend: Iterable[Any] = ()):
        self.theme = get_theme(theme)
        self.width = int(width)
        self.title = str(title)
        self.subtitle = str(subtitle or "")
        self.frame = _Frame(self.width, self.theme, self.title, self.subtitle, source, note, legend)

    @property
    def inner(self) -> float:
        return self.frame.inner

    @property
    def narrow(self) -> bool:
        return self.frame.narrow

    def size(self, height: int | None, natural: float) -> tuple[_Svg, Rect]:
        if height is None:
            height = int(math.ceil(self.frame.top + natural + self.frame.bottom))
        height = int(height)
        plot_h = max(10.0, height - self.frame.top - self.frame.bottom)
        return _Svg(self.width, height), (self.frame.pad, self.frame.top, self.inner, plot_h)

    def finish(self, svg: _Svg, desc: str) -> str:
        self.frame.draw(svg, svg.height)
        return svg.render(self.theme, self.title, desc)


def _sentence(text: str) -> str:
    text = str(text or "").strip()
    return text if not text or text[-1] in ".!?" else text + "."


def _describe(subtitle: str, entries: Iterable[str]) -> str:
    listed = "; ".join(entry for entry in entries if entry)
    return " ".join(part for part in (_sentence(subtitle), _sentence(listed)) if part) or "No data."


# -- bar charts -----------------------------------------------------------------------------


def _bar_items(items: Iterable[Any] | None) -> list[dict[str, Any]]:
    rows = []
    for item in items or ():
        if isinstance(item, Mapping):
            row = dict(item)
        else:
            pair = list(item) + [None, None]
            row = {"label": pair[0], "value": pair[1]}
        row["label"] = "" if row.get("label") is None else str(row["label"])
        row["value"] = _num(row.get("value"))
        row["low"], row["high"] = _opt(row.get("low")), _opt(row.get("high"))
        rows.append(row)
    return rows


def _paint(rows: list[dict[str, Any]], theme: Theme) -> list[dict[str, Any]]:
    """Rows marked ``highlight`` take the accent and bold labels; when any is marked, the rest go neutral."""
    marked = any(row.get("highlight") for row in rows)
    for row in rows:
        if row.get("highlight"):
            row.setdefault("color", theme.series[0])
            row.setdefault("bold", True)
        elif marked:
            row.setdefault("color", theme.neutral)
    return rows


def _row_text(row: Mapping[str, Any], fmt: Format) -> str:
    return str(row["text"]) if row.get("text") not in (None, "") else fmt(row["value"])


def _bars_desc(subtitle: str, rows: list[dict[str, Any]], fmt: Format) -> str:
    entries = []
    for row in rows:
        text = _row_text(row, fmt)
        if row["low"] is not None and row["high"] is not None and not row.get("text"):
            text += f" (interval {fmt(row['low'])} to {fmt(row['high'])})"
        entries.append(f"{row['label']}: {text}")
    return _describe(subtitle, entries)


def _value_mode(rows: list[dict[str, Any]], value_labels: str | None, log: bool) -> str | None:
    """Where the values of horizontal bars go: at the bars' ends, or in a column on the right,
    which they always take when a bar points left (a label beyond its end has no room of its own)."""
    if value_labels == "end" and not log and any(row["value"] < 0 or (row["low"] is not None and row["low"] < 0) for row in rows):
        return "column"
    return value_labels


def _hbar_labels(rows: list[dict[str, Any]], texts: Sequence[str], *, w: float, s: float, label_size: float, value_size: float, value_labels: str | None, above: bool) -> tuple[list[list[str]], float, float, bool]:
    """The label lines of horizontal bars, the widest line, the widest value, and whether a
    column value fits beside a label above its bar (if not, it takes a line of its own under
    the label). Beside the bars a label wraps within 42% of ``w``; above them, within all of it,
    less the room of a column value that sits beside it."""
    value_w = max((text_width(text, value_size, bool(row.get("bold"))) for row, text in zip(rows, texts)), default=0.0) if value_labels else 0.0
    room, beside = w * 0.42, True
    if above:
        room = w - value_w - 12.0 * s if value_labels == "column" else w
        if room < w * 0.35:
            room, beside = w, False
    lines = [wrap_lines(row["label"], label_size, room, bool(row.get("bold")), balance=True) for row in rows]
    widest = max((text_width(line, label_size, bool(row.get("bold"))) for row, item in zip(rows, lines) for line in item), default=0.0)
    return lines, widest, value_w, beside


def _labels_above(rows: list[dict[str, Any]], texts: Sequence[str], *, w: float, s: float, label_size: float, value_size: float, value_labels: str | None) -> bool:
    """Whether the labels of horizontal bars go above the bars: they do when, in a column beside
    them, labels and values would leave the bars less than a third of the width (on a phone)."""
    _lines, widest, value_w, _beside = _hbar_labels(rows, texts, w=w, s=s, label_size=label_size, value_size=value_size, value_labels=value_labels, above=False)
    left = w - (widest + 12.0 * s if widest else 0.0) - (value_w + 10.0 * s if value_labels else 0.0)
    return left < w / 3


def _hbars_height(
    rows: list[dict[str, Any]],
    *,
    inner: float,
    s: float = 1.0,
    font: float = 13.0,
    x_title: str = "",
    axis: bool = True,
    fmt: Format | None = None,
    value_labels: str | None = "end",
    log: bool = False,
    labels_above: bool | None = None,
) -> float:
    """The natural height of horizontal bars ``inner`` pixels wide, laid out as ``_draw_hbars`` does."""
    if not rows:
        return 120.0 * s
    size = font * s
    fmt = fmt or auto_format(row["value"] for row in rows)
    texts = [_row_text(row, fmt) for row in rows]
    options = {"w": inner, "s": s, "label_size": size, "value_size": (font - 1.0) * s, "value_labels": _value_mode(rows, value_labels, log)}
    above = _labels_above(rows, texts, **options) if labels_above is None else labels_above
    lines, _widest, _value_w, beside = _hbar_labels(rows, texts, above=above, **options)
    axis_h = (20.0 * s if axis else 0.0) + (18.0 * s if x_title else 0.0)
    if above:  # each row as tall as its own label, plus its bar
        return sum(max(1, len(item) + (0 if beside else 1)) * size * 1.22 + 30.0 * s for item in lines) + axis_h
    tallest = max(len(item) for item in lines) or 1
    return len(rows) * max(40.0 * s, tallest * size * 1.22 + 14.0 * s) + axis_h


def _draw_hbars(
    svg: _Svg,
    theme: Theme,
    rect: Rect,
    rows: list[dict[str, Any]],
    *,
    fmt: Format,
    s: float = 1.0,
    log: bool = False,
    percent: bool = False,
    domain: Sequence[Any] | None = None,
    value_labels: str | None = "end",
    font: float = 13.0,
    x_title: str = "",
    label_width: float | None = None,
    axis: bool = True,
    grid: bool = True,
    tick_fmt: Format | None = None,
    labels_above: bool | None = None,
) -> None:
    """Horizontal bars in ``rect``. Labels sit in a column left of the bars, or above each bar
    when that column would leave the bars too little room (see ``_labels_above``; the caller
    may decide instead, with ``labels_above``); then the gridlines stop short of the labels, so
    no line runs through text."""
    x, y, w, h = rect
    if not rows:
        _no_data(svg, theme, rect, s)
        return
    value_labels = _value_mode(rows, value_labels, log)
    axis_h = (20.0 * s if axis else 0.0) + (18.0 * s if x_title else 0.0)
    plot_y0, plot_y1 = y, y + h - axis_h
    band = max(1.0, (plot_y1 - plot_y0) / len(rows))
    label_size = font * s
    value_size = min((font - 1.0) * s, band * 0.8)
    texts = [_row_text(row, fmt) for row in rows]
    above = labels_above
    if above is None:
        above = label_width is None and _labels_above(rows, texts, w=w, s=s, label_size=label_size, value_size=value_size, value_labels=value_labels)

    def layout(size: float) -> tuple[list[list[str]], float, float, bool, int]:
        lines, widest, value_w, beside = _hbar_labels(rows, texts, w=w, s=s, label_size=size, value_size=value_size, value_labels=value_labels, above=above)
        return lines, widest, value_w, beside, (max((len(item) for item in lines), default=1) or 1) + (0 if beside else 1)

    lines, widest, value_w, beside, count = layout(label_size)
    if not above and count * label_size * 1.22 > band * 0.96:
        label_size = max(6.0 * s, band * 0.96 / (count * 1.22))
        lines, widest, value_w, beside, count = layout(label_size)
    if label_width is None:
        label_width = widest
    if above:
        # Each row is as tall as its own label lines plus its bar (as _hbars_height counts it),
        # stretched or squeezed alike to the height there is.
        counts = [max(1, len(item) + (0 if beside else 1)) for item in lines]
        natural = [count * label_size * 1.22 + 30.0 * s for count in counts]
        stretch = (plot_y1 - plot_y0) / sum(natural)
        k = min(1.0, stretch)
        label_size = max(6.0 * s, label_size * k)
        tops = [plot_y0 + sum(natural[:index]) * stretch for index in range(len(rows))]
        bands = [height * stretch for height in natural]
        blocks = [count * label_size * 1.22 for count in counts]
        plot_x0 = x
        plot_x1 = max(plot_x0 + 10.0 * s, x + w - (value_w + 10.0 * s if value_labels == "end" else 0.0))
        thick = max(2.0, 16.0 * s * k)
        centers = [top + (6.0 * s * k + block + row_h - 8.0 * s * k) / 2 for top, block, row_h in zip(tops, blocks, bands)]
        firsts = [top + 4.0 * s * k + ASCENT * label_size for top in tops]
        # Gridlines run from under a row's labels down to the next row's, never through text.
        spans = [(top + 5.0 * s * k + block, top + row_h) for top, block, row_h in zip(tops, blocks, bands)]
    else:
        plot_x0 = x + (label_width + 12.0 * s if label_width else 0.0)
        plot_x1 = max(plot_x0 + 10.0 * s, x + w - (value_w + 10.0 * s if value_labels else 0.0))
        thick = max(2.0, min(24.0 * s, band * 0.62))
        centers = [plot_y0 + band * (index + 0.5) for index in range(len(rows))]
        firsts = centers
        spans = [(plot_y0, plot_y1)]
    values = [v for row in rows for v in (row["value"], row["low"], row["high"]) if v is not None]
    if log:
        lo, hi, ticks = _log_domain(values)
        scale = _Scale(lo, hi, plot_x0, plot_x1, log=True)
        tick_fmt = tick_fmt or _log_tick
        labeled = _thin_decades(ticks, scale, s, tick_fmt)
        base = lo
    else:
        lo, hi, ticks, tick_fmt = _fitted_ticks(values, plot_x1 - plot_x0, s, percent=percent, domain=domain, tick_fmt=tick_fmt)
        scale = _Scale(lo, hi, plot_x0, plot_x1)
        labeled = ticks
        base = min(max(0.0, lo), hi)
    if grid:
        for tick in ticks:
            gx = _crisp(scale(tick))
            for top, bottom in spans:
                svg.line(gx, top, gx, bottom, theme.grid, 1.0, opacity=theme.grid_opacity)
    if axis:
        _x_tick_labels(svg, theme, scale, labeled, tick_fmt, plot_y1 + 15.0 * s, s, x, x + w)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + axis_h - 3.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    zero = scale(base)
    for top, bottom in spans:
        svg.line(_crisp(zero), top, _crisp(zero), bottom, theme.axis, 1.0, opacity=theme.axis_opacity)
    for row, label_lines, text, cy, first in zip(rows, lines, texts, centers, firsts):
        bold = bool(row.get("bold"))
        color = row.get("color") or theme.series[0]
        if above:
            for line_index, line in enumerate(label_lines):
                svg.text(x, first + line_index * label_size * 1.22, line, label_size, theme.text, bold=bold)
        else:
            _text_block(svg, x + label_width, cy, label_lines, label_size, theme.text, anchor="end", bold=bold)
        value = row["value"]
        end = scale(value) if (not log or value > 0) else zero
        _hbar_shape(svg, zero, end, cy, thick, color, 4.0 * s)
        reach = max(zero, end)
        low, high = row["low"], row["high"]
        if low is not None and high is not None and (not log or (low > 0 and high > 0)):
            a, b = sorted((scale(low), scale(high)))
            _whisker(svg, theme, a, b, cy, thick * 0.42, min(zero, end), max(zero, end), color, s)
            reach = max(reach, b)
        if value_labels == "end":
            svg.text(reach + 6.0 * s, cy + 0.35 * value_size, text, value_size, theme.text, bold=bold)
        elif value_labels == "column" and above:
            baseline = first + (0 if beside else len(label_lines)) * label_size * 1.22
            svg.text(x + w, baseline, text, value_size, theme.text, anchor="end", bold=bold)
        elif value_labels == "column":
            svg.text(x + w, cy + 0.35 * value_size, text, value_size, theme.text, anchor="end", bold=bold)


def _draw_vbars(
    svg: _Svg,
    theme: Theme,
    rect: Rect,
    rows: list[dict[str, Any]],
    *,
    fmt: Format,
    s: float = 1.0,
    percent: bool = False,
    domain: Sequence[Any] | None = None,
    font: float = 13.0,
    y_title: str = "",
    tick_fmt: Format | None = None,
) -> None:
    x, y, w, h = rect
    if not rows:
        _no_data(svg, theme, rect, s)
        return
    values = [v for row in rows for v in (row["value"], row["low"], row["high"]) if v is not None]
    lo, hi, ticks = _linear_domain(values, percent=percent, domain=domain)
    tick_fmt = tick_fmt or _tick_formatter(ticks, percent)
    tick_size = 11.0 * s
    plot_x0 = x + max(text_width(tick_fmt(tick), tick_size) for tick in ticks) + 8.0 * s
    plot_x1 = x + w
    band = (plot_x1 - plot_x0) / len(rows)
    thick = max(2.0, min(24.0 * s, band * 0.62))
    label_size = (font - 1.0) * s
    lines = [wrap_text(row["label"], label_size, band - 6.0 * s, bool(row.get("bold")), 2) for row in rows]
    label_h = (max((len(item) for item in lines), default=1) or 1) * label_size * 1.22 + 10.0 * s
    texts = [_row_text(row, fmt) for row in rows]
    value_size = (font - 1.0) * s
    while value_size > 8.5 * s and max(text_width(text, value_size) for text in texts) > band - 4.0 * s:
        value_size -= 0.5 * s
    show_values = max(text_width(text, value_size) for text in texts) <= band - 4.0 * s
    room = value_size * 1.2 + 6.0 * s if show_values else 4.0 * s
    plot_y0 = y + (18.0 * s if y_title else 0.0) + room
    plot_y1 = y + h - label_h - (room if lo < 0 else 0.0)
    scale = _Scale(lo, hi, plot_y1, plot_y0)
    for tick in ticks:
        gy = _crisp(scale(tick))
        svg.line(plot_x0, gy, plot_x1, gy, theme.grid, 1.0, opacity=theme.grid_opacity)
    _y_tick_labels(svg, theme, scale, ticks, tick_fmt, plot_x0 - 8.0 * s, s)
    if y_title:
        svg.text(x, y + ASCENT * 11.5 * s, ellipsize(y_title, 11.5 * s, w), 11.5 * s, theme.dim)
    zero = scale(min(max(0.0, lo), hi))
    svg.line(plot_x0, _crisp(zero), plot_x1, _crisp(zero), theme.axis, 1.0, opacity=theme.axis_opacity)
    label_top = y + h - label_h + 6.0 * s
    for index, (row, label_lines, text) in enumerate(zip(rows, lines, texts)):
        cx = plot_x0 + band * (index + 0.5)
        bold = bool(row.get("bold"))
        color = row.get("color") or theme.series[0]
        end = scale(row["value"])
        _vbar_shape(svg, zero, end, cx, thick, color, 4.0 * s)
        top, bottom = min(zero, end), max(zero, end)
        if row["low"] is not None and row["high"] is not None:
            a, b = sorted((scale(row["low"]), scale(row["high"])))
            _whisker(svg, theme, a, b, cx, thick * 0.42, top, bottom, color, s, vertical=True)
            top, bottom = min(top, a), max(bottom, b)
        if show_values:
            if row["value"] >= 0:
                svg.text(cx, top - 6.0 * s, text, value_size, theme.text, anchor="middle", bold=bold)
            else:
                svg.text(cx, bottom + 4.0 * s + ASCENT * value_size, text, value_size, theme.text, anchor="middle", bold=bold)
        for line_index, line in enumerate(label_lines):
            svg.text(cx, label_top + ASCENT * label_size + line_index * label_size * 1.22, line, label_size, theme.text, anchor="middle", bold=bold)


def bar_chart(
    items: Iterable[Any],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    orientation: str = "horizontal",
    log: bool = False,
    percent: bool = False,
    fmt: Format | None = None,
    domain: Sequence[Any] | None = None,
    value_labels: str | None = "end",
    x_title: str = "",
    desc: str | None = None,
) -> str:
    """Bars, one per item: ``{"label", "value", "low", "high", "color", "bold", "highlight", "text"}``
    or ``(label, value)``. ``low`` and ``high`` draw an interval. Horizontal bars put the
    value at the bar's end (``value_labels="end"``) or in a column on the right."""
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=theme, width=width)
    rows = _paint(_bar_items(items), chart.theme)
    if log and orientation != "horizontal":
        raise ValueError("log scale bars are drawn horizontally")
    fmt = fmt or (fmt_pct if percent else fmt_int if log else auto_format(row["value"] for row in rows))
    if orientation == "vertical":
        svg, plot = chart.size(height, 300.0)
        _draw_vbars(svg, chart.theme, plot, rows, fmt=fmt, percent=percent, domain=domain, y_title=x_title)
    elif orientation == "horizontal":
        svg, plot = chart.size(height, _hbars_height(rows, inner=chart.inner, x_title=x_title, fmt=fmt, value_labels=value_labels, log=log))
        _draw_hbars(svg, chart.theme, plot, rows, fmt=fmt, log=log, percent=percent, domain=domain, value_labels=value_labels, x_title=x_title)
    else:
        raise ValueError(f"orientation must be horizontal or vertical, not {orientation!r}")
    return chart.finish(svg, desc or _bars_desc(subtitle, rows, fmt))


def hbar_chart(items: Iterable[Any], **options: Any) -> str:
    """Horizontal bars; see ``bar_chart``."""
    return bar_chart(items, orientation="horizontal", **options)


def vbar_chart(items: Iterable[Any], **options: Any) -> str:
    """Vertical bars (columns); see ``bar_chart``."""
    return bar_chart(items, orientation="vertical", **options)


def log_bar_chart(items: Iterable[Any], **options: Any) -> str:
    """Horizontal bars on a base-10 log scale, for values that span several decades."""
    return bar_chart(items, orientation="horizontal", log=True, **options)


# -- grouped bars ---------------------------------------------------------------------------


def _grouped_input(categories: Iterable[Any], series: Iterable[Mapping[str, Any]], theme: Theme) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cats = []
    for category in categories or ():
        if isinstance(category, Mapping):
            cats.append({"label": str(category.get("label", "")), "bold": bool(category.get("bold"))})
        else:
            cats.append({"label": str(category), "bold": False})
    count = len(cats)
    groups = []
    palette = list(theme.series) + [theme.neutral]
    for index, entry in enumerate(series or ()):
        if not entry.get("color") and index >= len(palette):
            raise ValueError("more than four series: pass a color for each, or split the chart")

        def padded(key: str, number: bool) -> list[Any]:
            values = list(entry.get(key) or [])[:count]
            values += [None] * (count - len(values))
            return [_num(v) if number else _opt(v) for v in values]

        groups.append({
            "name": str(entry.get("name", "")),
            "color": entry.get("color") or palette[index],
            "values": padded("values", True),
            "lows": padded("lows", False),
            "highs": padded("highs", False),
            "texts": list(entry.get("texts") or [None] * count)[:count] + [None] * max(0, count - len(entry.get("texts") or [])),
        })  # fmt: skip
    return cats, groups


def _draw_grouped_h(svg: _Svg, theme: Theme, rect: Rect, cats: list[dict[str, Any]], groups: list[dict[str, Any]], *, fmt: Format, s: float, percent: bool, domain: Sequence[Any] | None, font: float, x_title: str) -> None:
    x, y, w, h = rect
    if not cats or not groups:
        _no_data(svg, theme, rect, s)
        return
    axis_h = 20.0 * s + (18.0 * s if x_title else 0.0)
    plot_y0, plot_y1 = y, y + h - axis_h
    band = (plot_y1 - plot_y0) / len(cats)
    gap = 2.0 * s
    thick = max(2.0, min(18.0 * s, (band * 0.74 - gap * (len(groups) - 1)) / len(groups)))
    block = thick * len(groups) + gap * (len(groups) - 1)
    label_size = min(font * s, band * 0.45)
    lines = [wrap_lines(cat["label"], label_size, w * 0.4, cat["bold"], balance=True) for cat in cats]
    tallest = max((len(item) for item in lines), default=1) or 1
    if tallest * label_size * 1.22 > band * 0.96:  # only when a fixed height squeezes the rows
        label_size = max(6.0 * s, band * 0.96 / (tallest * 1.22))
        lines = [wrap_lines(cat["label"], label_size, w * 0.4, cat["bold"], balance=True) for cat in cats]
    label_width = max((text_width(line, label_size, cat["bold"]) for cat, item in zip(cats, lines) for line in item), default=0.0)
    value_size = min(11.5 * s, thick * 0.95)
    texts = [[group["texts"][i] or fmt(group["values"][i]) for i in range(len(cats))] for group in groups]
    value_w = max(text_width(text, value_size) for row in texts for text in row)
    plot_x0 = x + (label_width + 12.0 * s if label_width else 0.0)
    plot_x1 = max(plot_x0 + 10.0 * s, x + w - value_w - 10.0 * s)
    values = [v for group in groups for key in ("values", "lows", "highs") for v in group[key] if v is not None]
    lo, hi, ticks, tick_fmt = _fitted_ticks(values, plot_x1 - plot_x0, s, percent=percent, domain=domain)
    scale = _Scale(lo, hi, plot_x0, plot_x1)
    for tick in ticks:
        gx = _crisp(scale(tick))
        svg.line(gx, plot_y0, gx, plot_y1, theme.grid, 1.0, opacity=theme.grid_opacity)
    _x_tick_labels(svg, theme, scale, ticks, tick_fmt, plot_y1 + 15.0 * s, s, x, x + w)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + axis_h - 3.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    zero = scale(min(max(0.0, lo), hi))
    svg.line(_crisp(zero), plot_y0, _crisp(zero), plot_y1, theme.axis, 1.0, opacity=theme.axis_opacity)
    for i, (cat, label_lines) in enumerate(zip(cats, lines)):
        top = plot_y0 + band * i + (band - block) / 2
        _text_block(svg, x + label_width, top + block / 2, label_lines, label_size, theme.text, anchor="end", bold=cat["bold"])
        for j, group in enumerate(groups):
            cy = top + j * (thick + gap) + thick / 2
            end = scale(group["values"][i])
            _hbar_shape(svg, zero, end, cy, thick, group["color"], 4.0 * s)
            reach = max(zero, end)
            low, high = group["lows"][i], group["highs"][i]
            if low is not None and high is not None:
                a, b = sorted((scale(low), scale(high)))
                _whisker(svg, theme, a, b, cy, thick * 0.42, min(zero, end), max(zero, end), group["color"], s)
                reach = max(reach, b)
            svg.text(reach + 6.0 * s, cy + 0.35 * value_size, texts[j][i], value_size, theme.text, bold=cat["bold"])


def _draw_grouped_v(svg: _Svg, theme: Theme, rect: Rect, cats: list[dict[str, Any]], groups: list[dict[str, Any]], *, fmt: Format, s: float, percent: bool, domain: Sequence[Any] | None, font: float, x_title: str) -> None:
    x, y, w, h = rect
    if not cats or not groups:
        _no_data(svg, theme, rect, s)
        return
    values = [v for group in groups for key in ("values", "lows", "highs") for v in group[key] if v is not None]
    lo, hi, ticks = _linear_domain(values, percent=percent, domain=domain)
    tick_fmt = _tick_formatter(ticks, percent)
    plot_x0 = x + max(text_width(tick_fmt(tick), 11.0 * s) for tick in ticks) + 8.0 * s
    plot_x1 = x + w
    band = (plot_x1 - plot_x0) / len(cats)
    gap = 2.0 * s
    thick = max(2.0, min(24.0 * s, (band * 0.72 - gap * (len(groups) - 1)) / len(groups)))
    block = thick * len(groups) + gap * (len(groups) - 1)
    label_size = (font - 1.0) * s
    lines = [wrap_text(cat["label"], label_size, band - 6.0 * s, cat["bold"], 2) for cat in cats]
    label_h = (max((len(item) for item in lines), default=1) or 1) * label_size * 1.22 + 10.0 * s
    texts = [[group["texts"][i] or fmt(group["values"][i]) for i in range(len(cats))] for group in groups]
    value_size = 11.0 * s
    while value_size > 8.5 * s and max(text_width(text, value_size) for row in texts for text in row) > thick + gap:
        value_size -= 0.5 * s
    show_values = max(text_width(text, value_size) for row in texts for text in row) <= thick + gap
    room = value_size * 1.2 + 6.0 * s if show_values else 4.0 * s
    plot_y0 = y + room
    plot_y1 = y + h - label_h - (room if lo < 0 else 0.0)
    scale = _Scale(lo, hi, plot_y1, plot_y0)
    for tick in ticks:
        gy = _crisp(scale(tick))
        svg.line(plot_x0, gy, plot_x1, gy, theme.grid, 1.0, opacity=theme.grid_opacity)
    _y_tick_labels(svg, theme, scale, ticks, tick_fmt, plot_x0 - 8.0 * s, s)
    zero = scale(min(max(0.0, lo), hi))
    svg.line(plot_x0, _crisp(zero), plot_x1, _crisp(zero), theme.axis, 1.0, opacity=theme.axis_opacity)
    label_top = y + h - label_h + 6.0 * s
    for i, (cat, label_lines) in enumerate(zip(cats, lines)):
        left = plot_x0 + band * i + (band - block) / 2
        for j, group in enumerate(groups):
            cx = left + j * (thick + gap) + thick / 2
            end = scale(group["values"][i])
            _vbar_shape(svg, zero, end, cx, thick, group["color"], 4.0 * s)
            top, bottom = min(zero, end), max(zero, end)
            low, high = group["lows"][i], group["highs"][i]
            if low is not None and high is not None:
                a, b = sorted((scale(low), scale(high)))
                _whisker(svg, theme, a, b, cx, thick * 0.42, top, bottom, group["color"], s, vertical=True)
                top, bottom = min(top, a), max(bottom, b)
            if show_values:
                if group["values"][i] >= 0:
                    svg.text(cx, top - 5.0 * s, texts[j][i], value_size, theme.text, anchor="middle")
                else:
                    svg.text(cx, bottom + 4.0 * s + ASCENT * value_size, texts[j][i], value_size, theme.text, anchor="middle")
        center = plot_x0 + band * (i + 0.5)
        for line_index, line in enumerate(label_lines):
            svg.text(center, label_top + ASCENT * label_size + line_index * label_size * 1.22, line, label_size, theme.text, anchor="middle", bold=cat["bold"])


def grouped_bar_chart(
    categories: Iterable[Any],
    series: Iterable[Mapping[str, Any]],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    orientation: str = "horizontal",
    percent: bool = False,
    fmt: Format | None = None,
    domain: Sequence[Any] | None = None,
    x_title: str = "",
    desc: str | None = None,
) -> str:
    """Bars for several series side by side within each category. A category is a label or
    ``{"label", "bold"}``; a series is ``{"name", "values", "lows", "highs", "color", "texts"}``."""
    chart_theme = get_theme(theme)
    cats, groups = _grouped_input(categories, series, chart_theme)
    legend = [(group["name"], group["color"], "box") for group in groups]
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=chart_theme, width=width, legend=legend)
    fmt = fmt or (fmt_pct if percent else auto_format(v for group in groups for v in group["values"]))
    if orientation == "horizontal":
        size = 13.0
        tallest = max((len(wrap_lines(cat["label"], size, chart.inner * 0.4, cat["bold"])) for cat in cats), default=1) or 1
        band = max(len(groups) * 20.0 + 18.0, tallest * size * 1.22 + 16.0)
        svg, plot = chart.size(height, max(1, len(cats)) * band + 20.0 + (18.0 if x_title else 0.0))
        _draw_grouped_h(svg, chart.theme, plot, cats, groups, fmt=fmt, s=1.0, percent=percent, domain=domain, font=size, x_title=x_title)
    elif orientation == "vertical":
        svg, plot = chart.size(height, 300.0)
        _draw_grouped_v(svg, chart.theme, plot, cats, groups, fmt=fmt, s=1.0, percent=percent, domain=domain, font=13.0, x_title=x_title)
    else:
        raise ValueError(f"orientation must be horizontal or vertical, not {orientation!r}")
    entries = []
    for i, cat in enumerate(cats):
        parts = []
        for group in groups:
            text = group["texts"][i] or fmt(group["values"][i])
            if group["lows"][i] is not None and group["highs"][i] is not None:
                text += f" ({fmt(group['lows'][i])} to {fmt(group['highs'][i])})"
            parts.append(f"{group['name']} {text}")
        entries.append(f"{cat['label']}: " + ", ".join(parts))
    return chart.finish(svg, desc or _describe(subtitle, entries))


# -- paired dots (dumbbell) -----------------------------------------------------------------


def _draw_dumbbell(svg: _Svg, theme: Theme, rect: Rect, rows: list[dict[str, Any]], *, fmt: Format, s: float, domain: Sequence[Any] | None, colors: tuple[str, str], font: float, x_title: str) -> None:
    x, y, w, h = rect
    if not rows:
        _no_data(svg, theme, rect, s)
        return
    axis_h = 20.0 * s + (18.0 * s if x_title else 0.0)
    plot_y0, plot_y1 = y, y + h - axis_h
    labels = [wrap_lines(row["label"], font * s, w * 0.4, bool(row.get("bold")), balance=True) for row in rows]
    # A row is as tall as its own label needs: a label that wraps makes only its own row taller
    # (where a row sits carries no data here). Rows stretch or squeeze alike to the height there is.
    natural = [max(28.0 * s, len(lines) * font * s * 1.22 + 8.0 * s) for lines in labels]
    weights = [height * len(natural) / sum(natural) for height in natural]  # all exactly 1 when no label wraps
    unit = (plot_y1 - plot_y0) / len(rows)
    bands = [unit * weight for weight in weights]
    centers = [plot_y0 + unit * (sum(weights[:index]) + weight / 2) for index, weight in enumerate(weights)]
    band = min(bands)
    label_size = min(font * s, band * 0.78)
    for lines, row_h in zip(labels, bands):
        if len(lines) > 1 and len(lines) * label_size * 1.22 > row_h * 0.96:
            label_size = max(6.0 * s, row_h * 0.96 / (len(lines) * 1.22))
    label_width = max((text_width(line, label_size, bool(row.get("bold"))) for lines, row in zip(labels, rows) for line in lines), default=0.0)
    note_size = min((font - 1.0) * s, band * 0.78)
    notes = [str(row.get("note") or "") for row in rows]
    note_width = max(text_width(note, note_size) for note in notes)
    plot_x0 = x + label_width + 12.0 * s
    plot_x1 = max(plot_x0 + 10.0 * s, x + w - (note_width + 16.0 * s if note_width else 8.0 * s))
    lo, hi, ticks, tick_fmt = _fitted_ticks([v for row in rows for v in (row["start"], row["end"])], plot_x1 - plot_x0, s, domain=domain)
    scale = _Scale(lo, hi, plot_x0, plot_x1)
    for tick in ticks:
        gx = _crisp(scale(tick))
        svg.line(gx, plot_y0, gx, plot_y1, theme.grid, 1.0, opacity=theme.grid_opacity)
    _x_tick_labels(svg, theme, scale, ticks, tick_fmt, plot_y1 + 15.0 * s, s, x, x + w)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + axis_h - 3.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    radius = max(2.0, min(5.0 * s, band * 0.3))
    ring = theme.background
    for row, label, note, cy in zip(rows, labels, notes, centers):
        a, b = scale(row["start"]), scale(row["end"])
        svg.line(a, cy, b, cy, theme.dim, 2.0 * s, opacity=0.7)
        svg.circle(a, cy, radius, colors[0], stroke=ring, width=2.0 * s)
        svg.circle(b, cy, radius, colors[1], stroke=ring, width=2.0 * s)
        _text_block(svg, x + label_width, cy, label, label_size, theme.text, anchor="end", bold=bool(row.get("bold")))
        if note:
            svg.text(x + w, cy + 0.35 * note_size, note, note_size, theme.text, anchor="end")


def dumbbell_chart(
    rows: Iterable[Mapping[str, Any]],
    *,
    start_name: str,
    end_name: str,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    fmt: Format | None = None,
    domain: Sequence[Any] | None = None,
    colors: tuple[str, str] | None = None,
    x_title: str = "",
    desc: str | None = None,
) -> str:
    """Two dots per row joined by a line, for paired before and after values:
    ``{"label", "start", "end", "note"}``; ``note`` is printed in a column on the right."""
    chart_theme = get_theme(theme)
    colors = colors or (chart_theme.neutral, chart_theme.series[0])
    data = [{"label": str(row.get("label", "")), "start": _num(row.get("start")), "end": _num(row.get("end")), "note": row.get("note"), "bold": row.get("bold")} for row in rows or ()]
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=chart_theme, width=width, legend=[(start_name, colors[0], "dot"), (end_name, colors[1], "dot")])
    fmt = fmt or auto_format(v for row in data for v in (row["start"], row["end"]))
    rows_h = sum(max(28.0, len(wrap_lines(row["label"], 12.5, chart.inner * 0.4, bool(row.get("bold")))) * 12.5 * 1.22 + 8.0) for row in data)
    natural = (rows_h or 28.0) + 20.0 + (18.0 if x_title else 0.0)
    svg, plot = chart.size(height, natural)
    _draw_dumbbell(svg, chart.theme, plot, data, fmt=fmt, s=1.0, domain=domain, colors=colors, font=12.5, x_title=x_title)
    entries = [f"{row['label']}: {start_name} {fmt(row['start'])}, {end_name} {fmt(row['end'])}" for row in data]
    return chart.finish(svg, desc or _describe(subtitle, entries))


# -- stacked bars ---------------------------------------------------------------------------


def _draw_stacked(svg: _Svg, theme: Theme, rect: Rect, rows: list[dict[str, Any]], colors: list[tuple[str, float, bool]], *, fmt: Format, s: float, total: float | None, font: float, x_title: str) -> None:
    x, y, w, h = rect
    if not rows:
        _no_data(svg, theme, rect, s)
        return
    axis_h = 20.0 * s + (18.0 * s if x_title else 0.0)
    plot_y0, plot_y1 = y, y + h - axis_h
    band = (plot_y1 - plot_y0) / len(rows)
    label_size = min(font * s, band * 0.45)
    lines = [wrap_lines(row["label"], label_size, w * 0.42, bool(row.get("bold")), balance=True) for row in rows]
    tallest = max((len(item) for item in lines), default=1) or 1
    if tallest * label_size * 1.22 > band * 0.96:  # only when a fixed height squeezes the rows
        label_size = max(6.0 * s, band * 0.96 / (tallest * 1.22))
        lines = [wrap_lines(row["label"], label_size, w * 0.42, bool(row.get("bold")), balance=True) for row in rows]
    label_width = max((text_width(line, label_size, bool(row.get("bold"))) for row, item in zip(rows, lines) for line in item), default=0.0)
    sums = [sum(max(0.0, v) for v in row["values"]) for row in rows]
    texts = [str(row["text"]) if row.get("text") else fmt(total_value) for row, total_value in zip(rows, sums)]
    value_size = min((font - 1.0) * s, band * 0.6)
    value_w = max(text_width(text, value_size) for text in texts)
    plot_x0 = x + (label_width + 12.0 * s if label_width else 0.0)
    plot_x1 = max(plot_x0 + 10.0 * s, x + w - value_w - 10.0 * s)
    lo, hi, ticks, tick_fmt = _fitted_ticks(sums, plot_x1 - plot_x0, s, domain=(0.0, max(total, max(sums))) if total else None)
    scale = _Scale(lo, hi, plot_x0, plot_x1)
    for tick in ticks:
        gx = _crisp(scale(tick))
        svg.line(gx, plot_y0, gx, plot_y1, theme.grid, 1.0, opacity=theme.grid_opacity)
    _x_tick_labels(svg, theme, scale, ticks, tick_fmt, plot_y1 + 15.0 * s, s, x, x + w)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + axis_h - 3.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    thick = max(2.0, min(28.0 * s, band * 0.62))
    gap = 2.0 * s
    inside_size = min(11.0 * s, thick * 0.6)
    for index, (row, label_lines, text, row_sum) in enumerate(zip(rows, lines, texts, sums)):
        cy = plot_y0 + band * (index + 0.5)
        _text_block(svg, x + label_width, cy, label_lines, label_size, theme.text, anchor="end", bold=bool(row.get("bold")))
        parts = [(j, v) for j, v in enumerate(row["values"]) if v > 0]
        cursor = 0.0
        for order, (j, value) in enumerate(parts):
            left = scale(cursor) + (gap / 2 if order else 0.0)
            right = scale(cursor + value) - (gap / 2 if order < len(parts) - 1 else 0.0)
            cursor += value
            if right - left < 0.5:
                continue
            color, opacity, track = colors[j]
            svg.rect(left, cy - thick / 2, right - left, thick, color, rx=min(4.0 * s, (right - left) / 2), opacity=opacity)
            inside = fmt(value)
            if text_width(inside, inside_size) + 10.0 * s <= right - left:
                # A recessive track shows the page through it, so its label takes the text ink.
                ink = theme.text if track else _ink_on(color)
                svg.text(left + 5.0 * s, cy + 0.35 * inside_size, inside, inside_size, ink)
        svg.text(scale(row_sum) + 6.0 * s, cy + 0.35 * value_size, text, value_size, theme.text, bold=bool(row.get("bold")))


def stacked_bar_chart(
    rows: Iterable[Mapping[str, Any]],
    parts: Sequence[str],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    colors: Sequence[str] | None = None,
    fmt: Format | None = None,
    total: float | None = None,
    x_title: str = "",
    desc: str | None = None,
) -> str:
    """One bar per row split into ``parts`` (what a whole is made of):
    ``{"label", "values", "text", "bold"}``. A color of ``"track"`` draws a recessive part,
    such as the unused rest of a fixed ``total``."""
    chart_theme = get_theme(theme)
    names = [str(part) for part in parts]
    palette = list(chart_theme.series) + [chart_theme.neutral]
    if colors is None and len(names) > len(palette):
        raise ValueError("more than four parts: pass a color for each")
    chosen = list(colors or palette[: len(names)])
    resolved = [(chart_theme.track, chart_theme.track_opacity, True) if color == "track" else (color, 1.0, False) for color in chosen]
    data = []
    for row in rows or ():
        values = [_num(v) for v in list(row.get("values") or [])[: len(names)]]
        values += [0.0] * (len(names) - len(values))
        data.append({"label": str(row.get("label", "")), "values": values, "text": row.get("text"), "bold": row.get("bold")})
    legend = [{"name": name, "color": color, "kind": "box", "opacity": opacity} for name, (color, opacity, _track) in zip(names, resolved)]
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=chart_theme, width=width, legend=legend)
    fmt = fmt or auto_format(sum(row["values"]) for row in data)
    tallest = max((len(wrap_lines(row["label"], 13.0, chart.inner * 0.42, bool(row.get("bold")))) for row in data), default=1) or 1
    band = max(46.0, tallest * 13.0 * 1.22 + 18.0)
    svg, plot = chart.size(height, max(1, len(data)) * band + 20.0 + (18.0 if x_title else 0.0))
    _draw_stacked(svg, chart.theme, plot, data, resolved, fmt=fmt, s=1.0, total=total, font=13.0, x_title=x_title)
    entries = [f"{row['label']}: " + ", ".join(f"{name} {fmt(value)}" for name, value in zip(names, row["values"])) + f" (total {fmt(sum(row['values']))})" for row in data]
    return chart.finish(svg, desc or _describe(subtitle, entries))


# -- lines and points -----------------------------------------------------------------------


def _spread(centers: Sequence[float], gap: float, lo: float, hi: float) -> list[float]:
    """Move label centers apart until neighbors are ``gap`` apart, keeping them within ``lo`` to ``hi`` when there is room."""
    order = sorted(range(len(centers)), key=lambda i: centers[i])
    placed = [centers[i] for i in order]
    for k in range(1, len(placed)):
        placed[k] = max(placed[k], placed[k - 1] + gap)
    if placed and placed[-1] > hi:
        placed[-1] = hi
        for k in range(len(placed) - 2, -1, -1):
            placed[k] = min(placed[k], placed[k + 1] - gap)
    if placed and placed[0] < lo:
        placed[0] = lo
        for k in range(1, len(placed)):
            placed[k] = max(placed[k], placed[k - 1] + gap)
    result = [0.0] * len(centers)
    for k, i in enumerate(order):
        result[i] = placed[k]
    return result


def _place(centers: Sequence[float], spans: Sequence[tuple[float, float]], gap: float) -> list[float]:
    """Vertical positions for labels beside marks: a label whose horizontal span overlaps
    another's is pushed down until the two are ``gap`` apart; the others stay level with their marks."""
    result = list(centers)
    placed: list[int] = []
    for i in sorted(range(len(centers)), key=lambda k: centers[k]):
        y = centers[i]
        for j in sorted(placed, key=lambda k: result[k]):
            beside = spans[i][0] < spans[j][1] + 4.0 and spans[j][0] < spans[i][1] + 4.0
            if beside and abs(y - result[j]) < gap:
                y = result[j] + gap
        result[i] = y
        placed.append(i)
    return result


def _draw_lines(svg: _Svg, theme: Theme, rect: Rect, series: list[dict[str, Any]], *, s: float, step: bool, percent: bool, x_ticks: Sequence[float] | None, x_fmt: Format | None, y_fmt: Format | None, y_domain: Sequence[Any] | None, x_title: str, y_title: str, font: float) -> None:
    x, y, w, h = rect
    points = [point for entry in series for point in entry["points"]]
    if not points:
        _no_data(svg, theme, rect, s)
        return
    xs = [px for px, _py in points] + [float(t) for t in (x_ticks or [])]
    x_lo, x_hi = min(xs), max(xs)
    if x_hi == x_lo:
        x_lo, x_hi = x_lo - 1.0, x_hi + 1.0
    if x_ticks:
        ticks_x = sorted({float(t) for t in x_ticks})
    else:
        ticks_x = nice_ticks(x_lo, x_hi)
        x_lo, x_hi = min(x_lo, ticks_x[0]), max(x_hi, ticks_x[-1])
    y_lo, y_hi, ticks_y = _linear_domain([py for _px, py in points], percent=percent, domain=y_domain)
    y_tick_fmt = y_fmt or _tick_formatter(ticks_y, percent)
    x_tick_fmt = x_fmt or _tick_formatter(ticks_x)
    label_size = font * s
    names = [entry["name"] for entry in series]
    end_room = min(max((text_width(name, label_size) for name in names), default=0.0) + 14.0 * s, w * 0.36)
    names = [wrap_lines(name, label_size, end_room - 14.0 * s, balance=True) for name in names]
    tallest = max((len(lines) for lines in names), default=1) or 1
    plot_x0 = x + max(text_width(y_tick_fmt(t), 11.0 * s) for t in ticks_y) + 8.0 * s
    plot_x1 = max(plot_x0 + 10.0 * s, x + w - end_room)
    plot_y0 = y + (18.0 * s if y_title else 0.0) + 8.0 * s
    plot_y1 = y + h - 20.0 * s - (18.0 * s if x_title else 0.0)
    sx = _Scale(x_lo, x_hi, plot_x0, plot_x1)
    sy = _Scale(y_lo, y_hi, plot_y1, plot_y0)
    for tick in ticks_y:
        gy = _crisp(sy(tick))
        svg.line(plot_x0, gy, plot_x1, gy, theme.grid, 1.0, opacity=theme.grid_opacity)
    svg.line(plot_x0, _crisp(sy(max(min(0.0, y_hi), y_lo))), plot_x1, _crisp(sy(max(min(0.0, y_hi), y_lo))), theme.axis, 1.0, opacity=theme.axis_opacity)
    _y_tick_labels(svg, theme, sy, ticks_y, y_tick_fmt, plot_x0 - 8.0 * s, s)
    _x_tick_labels(svg, theme, sx, ticks_x, x_tick_fmt, plot_y1 + 15.0 * s, s, plot_x0 - 8.0 * s, x + w)
    if y_title:
        svg.text(x, y + ASCENT * 11.5 * s, ellipsize(y_title, 11.5 * s, w), 11.5 * s, theme.dim)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + 35.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    ends = []
    for entry in series:
        ordered = sorted(entry["points"])
        if not ordered:
            continue
        coords = [(sx(px), sy(py)) for px, py in ordered]
        d = f"M{_n(coords[0][0])} {_n(coords[0][1])}"
        for px, py in coords[1:]:
            d += f"H{_n(px)}V{_n(py)}" if step else f"L{_n(px)} {_n(py)}"
        svg.path(d, stroke=entry["color"], width=2.0 * s, join="round", cap="round")
        for px, py in coords:
            svg.circle(px, py, 3.5 * s, entry["color"], stroke=theme.background, width=1.5 * s)
        ends.append(coords[-1])
    if any(names):
        centers = _spread([end[1] for end in ends], label_size * (1.3 + 1.22 * (tallest - 1)), plot_y0, plot_y1)
        for (ex, ey), center, name in zip(ends, centers, names):
            lx = plot_x1 + 10.0 * s
            if abs(center - ey) > 2.0 * s:
                svg.line(ex + 4.0 * s, ey, lx - 3.0 * s, center, theme.dim, 1.0 * s, opacity=0.8)
            _text_block(svg, lx, center, name, label_size, theme.text)


def line_chart(
    series: Iterable[Mapping[str, Any]],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    step: bool = False,
    percent: bool = False,
    x_ticks: Sequence[float] | None = None,
    x_fmt: Format | None = None,
    y_fmt: Format | None = None,
    y_domain: Sequence[Any] | None = None,
    x_title: str = "",
    y_title: str = "",
    desc: str | None = None,
) -> str:
    """Lines (or steps, with ``step=True``) through ``{"name", "points": [(x, y), ...], "color"}``,
    each named at its right end."""
    chart_theme = get_theme(theme)
    palette = list(chart_theme.series) + [chart_theme.neutral]
    data = []
    for index, entry in enumerate(series or ()):
        if not entry.get("color") and index >= len(palette):
            raise ValueError("more than four lines: pass a color for each, or split the chart")
        points = [(_num(px), _num(py)) for px, py in entry.get("points") or []]
        data.append({"name": str(entry.get("name", "")), "points": points, "color": entry.get("color") or palette[index]})
    legend = [(entry["name"], entry["color"], "line") for entry in data] if len(data) > 1 else []
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=chart_theme, width=width, legend=legend)
    svg, plot = chart.size(height, 300.0)
    _draw_lines(svg, chart.theme, plot, data, s=1.0, step=step, percent=percent, x_ticks=x_ticks, x_fmt=x_fmt, y_fmt=y_fmt, y_domain=y_domain, x_title=x_title, y_title=y_title, font=12.5)
    y_text = y_fmt or (fmt_pct if percent else auto_format(py for entry in data for _px, py in entry["points"]))
    x_text = x_fmt or auto_format(px for entry in data for px, _py in entry["points"])
    entries = [f"{entry['name']}: " + ", ".join(f"{x_text(px)} {y_text(py)}" for px, py in sorted(entry["points"])) for entry in data]
    return chart.finish(svg, desc or _describe(subtitle, entries))


def _draw_scatter(svg: _Svg, theme: Theme, rect: Rect, points: list[dict[str, Any]], *, s: float, x_fmt: Format | None, y_fmt: Format | None, x_domain: Sequence[Any] | None, y_domain: Sequence[Any] | None, percent_y: bool, x_title: str, y_title: str, font: float) -> None:
    x, y, w, h = rect
    if not points:
        _no_data(svg, theme, rect, s)
        return
    y_lo, y_hi, ticks_y = _linear_domain([v for p in points for v in (p["y"], p["low"], p["high"]) if v is not None], percent=percent_y, domain=y_domain)
    y_tick_fmt = y_fmt or _tick_formatter(ticks_y, percent_y)
    label_size = font * s
    widths = [text_width(p["label"], label_size, bool(p.get("bold"))) for p in points]
    plot_x0 = x + max(text_width(y_tick_fmt(t), 11.0 * s) for t in ticks_y) + 8.0 * s
    plot_x1 = max(plot_x0 + 10.0 * s, x + w - min(max(widths) + 16.0 * s, w * 0.34))
    x_lo, x_hi, ticks_x, x_tick_fmt = _fitted_ticks([p["x"] for p in points], plot_x1 - plot_x0, s, domain=x_domain, tick_fmt=x_fmt)
    plot_y0 = y + (18.0 * s if y_title else 0.0) + 8.0 * s
    plot_y1 = y + h - 20.0 * s - (18.0 * s if x_title else 0.0)
    sx = _Scale(x_lo, x_hi, plot_x0, plot_x1)
    sy = _Scale(y_lo, y_hi, plot_y1, plot_y0)
    for tick in ticks_y:
        gy = _crisp(sy(tick))
        svg.line(plot_x0, gy, plot_x1, gy, theme.grid, 1.0, opacity=theme.grid_opacity)
    for tick in ticks_x:
        gx = _crisp(sx(tick))
        svg.line(gx, plot_y0, gx, plot_y1, theme.grid, 1.0, opacity=theme.grid_opacity)
    svg.line(plot_x0, _crisp(plot_y1), plot_x1, _crisp(plot_y1), theme.axis, 1.0, opacity=theme.axis_opacity)
    svg.line(_crisp(plot_x0), plot_y0, _crisp(plot_x0), plot_y1, theme.axis, 1.0, opacity=theme.axis_opacity)
    _y_tick_labels(svg, theme, sy, ticks_y, y_tick_fmt, plot_x0 - 8.0 * s, s)
    _x_tick_labels(svg, theme, sx, ticks_x, x_tick_fmt, plot_y1 + 15.0 * s, s, plot_x0 - 8.0 * s, x + w)
    if y_title:
        svg.text(x, y + ASCENT * 11.5 * s, ellipsize(y_title, 11.5 * s, w), 11.5 * s, theme.dim)
    if x_title:
        svg.text((plot_x0 + plot_x1) / 2, plot_y1 + 35.0 * s, ellipsize(x_title, 11.5 * s, w), 11.5 * s, theme.dim, anchor="middle")
    radius = 6.0 * s
    coords = [(sx(p["x"]), sy(p["y"])) for p in points]
    for p, (px, py) in zip(points, coords):
        if p["low"] is not None and p["high"] is not None:
            a, b = sorted((sy(p["low"]), sy(p["high"])))
            _whisker(svg, theme, a, b, px, 5.0 * s, 0.0, 0.0, theme.text, s, vertical=True)
    for p, (px, py) in zip(points, coords):
        svg.circle(px, py, radius, p.get("color") or theme.series[0], stroke=theme.background, width=2.0 * s)
    labels, sides, starts, spans = [], [], [], []
    for p, (px, _py) in zip(points, coords):
        bold = bool(p.get("bold"))
        room_right, room_left = x + w - (px + radius + 6.0 * s), px - radius - 6.0 * s - plot_x0
        full = text_width(p["label"], label_size, bold)
        right_side = full <= room_right or (full > room_left and room_right >= room_left)
        label = ellipsize(p["label"], label_size, room_right if right_side else room_left, bold) if full > max(room_right, room_left) else p["label"]
        span = text_width(label, label_size, bold)
        start = px + radius + 6.0 * s if right_side else px - radius - 6.0 * s
        labels.append(label)
        sides.append(right_side)
        starts.append(start)
        spans.append((start, start + span) if right_side else (start - span, start))
    centers = _place([py for _px, py in coords], spans, label_size * 1.35)
    for p, (px, py), center, label, right_side, start in zip(points, coords, centers, labels, sides, starts):
        if abs(center - py) > 2.0 * s:
            svg.line(px + (radius if right_side else -radius), py, start - (2.0 * s if right_side else -2.0 * s), center, theme.dim, 1.0 * s, opacity=0.8)
        svg.text(start, center + 0.35 * label_size, label, label_size, theme.text, anchor="start" if right_side else "end", bold=bool(p.get("bold")))


def scatter_chart(
    points: Iterable[Mapping[str, Any]],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    percent_y: bool = False,
    x_fmt: Format | None = None,
    y_fmt: Format | None = None,
    x_domain: Sequence[Any] | None = None,
    y_domain: Sequence[Any] | None = None,
    x_title: str = "",
    y_title: str = "",
    desc: str | None = None,
) -> str:
    """Labeled points ``{"label", "x", "y", "low", "high", "color", "bold"}``; ``low`` and
    ``high`` draw a vertical interval."""
    chart_theme = get_theme(theme)
    data = [
        {"label": str(p.get("label", "")), "x": _num(p.get("x")), "y": _num(p.get("y")), "low": _opt(p.get("low")), "high": _opt(p.get("high")), "color": p.get("color"), "bold": p.get("bold")}
        for p in points or ()
    ]  # fmt: skip
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=chart_theme, width=width)
    svg, plot = chart.size(height, 320.0)
    _draw_scatter(svg, chart.theme, plot, data, s=1.0, x_fmt=x_fmt, y_fmt=y_fmt, x_domain=x_domain, y_domain=y_domain, percent_y=percent_y, x_title=x_title, y_title=y_title, font=12.5)
    y_text = y_fmt or (fmt_pct if percent_y else auto_format(p["y"] for p in data))
    x_text = x_fmt or auto_format(p["x"] for p in data)
    entries = []
    for p in data:
        text = f"{p['label']}: {x_title or 'x'} {x_text(p['x'])}, {y_title or 'y'} {y_text(p['y'])}"
        if p["low"] is not None and p["high"] is not None:
            text += f" ({y_text(p['low'])} to {y_text(p['high'])})"
        entries.append(text)
    return chart.finish(svg, desc or _describe(subtitle, entries))


# -- small multiples ------------------------------------------------------------------------


def small_multiples(
    panels: Iterable[Mapping[str, Any]],
    *,
    title: str,
    subtitle: str = "",
    source: str = "",
    note: str = "",
    theme: str | Theme = "dark",
    width: int = 800,
    height: int | None = None,
    columns: int | None = None,
    legend: Iterable[Any] = (),
    desc: str | None = None,
) -> str:
    """Several horizontal bar panels on one canvas, one per measure, each on its own scale.
    A panel is ``{"title", "items", "percent", "fmt", "tick_fmt", "domain", "log", "value_labels"}``.
    ``columns`` panels sit side by side: by default two, or one on a chart narrower than
    ``NARROW_WIDTH``, where two would leave too little room for the labels."""
    chart = _Chart(title=title, subtitle=subtitle, source=source, note=note, theme=theme, width=width, legend=legend)
    t, s = chart.theme, 1.0
    cells = []
    for panel in panels or ():
        rows = _paint(_bar_items(panel.get("items")), t)
        percent = bool(panel.get("percent"))
        fmt = panel.get("fmt") or (fmt_pct if percent else auto_format(row["value"] for row in rows))
        cells.append({**panel, "rows": rows, "fmt": fmt, "percent": percent})
    if columns is None:
        columns = 1 if chart.narrow else 2
    columns = max(1, min(int(columns), len(cells) or 1))
    gutter_x, gutter_y, head_size = 32.0 * s, 22.0 * s, 13.5 * s
    cell_w = (chart.inner - gutter_x * (columns - 1)) / columns
    for cell in cells:
        # A heading too long for its panel shrinks a little; past that, or on a narrow chart, it wraps.
        heading = str(cell.get("title", ""))
        line, size = fit_line(heading, head_size, 11.0 * s, cell_w, bold=True)
        if line == heading and (size == head_size or not chart.narrow):
            cell["heading"] = ([line], size)
        else:
            cell["heading"] = (wrap_lines(heading, head_size, cell_w, bold=True, balance=True), head_size)

    def crowded(cell: dict[str, Any]) -> bool:
        rows = cell["rows"]
        mode = _value_mode(rows, cell.get("value_labels", "end"), bool(cell.get("log")))
        texts = [_row_text(row, cell["fmt"]) for row in rows]
        return bool(rows) and _labels_above(rows, texts, w=cell_w, s=s, label_size=13.0 * s, value_size=12.0 * s, value_labels=mode)

    above = any(crowded(cell) for cell in cells)  # one placement for every panel, so they read alike
    grid_rows = [cells[i : i + columns] for i in range(0, len(cells), columns)]
    heads = [26.0 * s + max(max(0, len(cell["heading"][0]) - 1) * cell["heading"][1] * 1.25 for cell in row) for row in grid_rows]
    heights = [
        head + max(_hbars_height(cell["rows"], inner=cell_w, fmt=cell["fmt"], value_labels=cell.get("value_labels", "end"), log=bool(cell.get("log")), labels_above=above) for cell in row)
        for row, head in zip(grid_rows, heads)
    ]
    natural = sum(heights) + gutter_y * max(0, len(heights) - 1) if heights else 120.0
    svg, plot = chart.size(height, natural)
    x0, y0, _w, plot_h = plot
    if not cells:
        _no_data(svg, t, plot, s)
    stretch = (plot_h - gutter_y * max(0, len(heights) - 1)) / sum(heights) if heights and sum(heights) else 1.0
    cursor = y0
    entries = []
    for row, row_h, head in zip(grid_rows, heights, heads):
        row_h *= stretch
        for column, cell in enumerate(row):
            cx = x0 + column * (cell_w + gutter_x)
            lines, size = cell["heading"]
            for index, line in enumerate(lines):
                svg.text(cx, cursor + ASCENT * size + 2.0 * s + index * size * 1.25, line, size, t.text, bold=True)
            _draw_hbars(
                svg, t, (cx, cursor + head, cell_w, row_h - head), cell["rows"],
                fmt=cell["fmt"], log=bool(cell.get("log")), percent=cell["percent"], domain=cell.get("domain"),
                value_labels=cell.get("value_labels", "end"), tick_fmt=cell.get("tick_fmt"), labels_above=above,
            )  # fmt: skip
            entries.append(f"{cell.get('title', '')}: " + ", ".join(f"{r['label']} {_row_text(r, cell['fmt'])}" for r in cell["rows"]))
        cursor += row_h + gutter_y
    return chart.finish(svg, desc or _describe(subtitle, entries))


# -- social card ----------------------------------------------------------------------------


def social_card(
    *,
    headline: str,
    number: str,
    number_label: str,
    bars: Iterable[Any] = (),
    bars_title: str = "",
    footer: str = "",
    log: bool = False,
    percent: bool = False,
    fmt: Format | None = None,
    number_color: str | None = None,
    desc: str | None = None,
    width: int = 1200,
    height: int = 630,
) -> str:
    """A 1200 by 630 card in the dark theme: a headline across the top, then one large number
    with its label beside a small bar chart, and a footer line. Type shrinks until nothing
    is cut short; only text too long for the smallest sizes gets an ellipsis."""
    theme = THEMES["dark"]
    k = min(width / 1200.0, height / 630.0)
    svg = _Svg(width, height)
    pad = 64.0 * k
    content = width - 2 * pad
    column = content * 0.46
    right_x = width - pad - column
    footer_size = 20.0 * k
    footer_y = height - pad + 12.0 * k
    rule_y = footer_y - footer_size - 18.0 * k
    limit = rule_y - 22.0 * k
    top = pad + 6.0 * k + 30.0 * k
    head_size = 46.0 * k
    head_lines = wrap_text(headline, head_size, content, True, 2)
    while not _complete(head_lines, headline) and head_size > 28.0 * k:
        head_size -= 1.0 * k
        head_lines = wrap_text(headline, head_size, content, True, 2)
    head_y = [top + ASCENT * head_size + i * head_size * 1.2 for i in range(len(head_lines))]
    body_top = (head_y[-1] + DESCENT * head_size if head_y else top) + 40.0 * k
    for num_size, label_size in ((132, 24), (120, 23), (108, 22), (96, 21), (84, 20), (72, 19), (60, 18), (48, 16)):
        num_size, label_size = num_size * k, label_size * k
        number_text, number_size = fit_line(number, num_size, num_size * 0.45, column, bold=True)
        label_lines = wrap_text(number_label, label_size, column, False, 4)
        number_y = body_top + ASCENT * number_size
        label_y = [number_y + DESCENT * number_size + 16.0 * k + ASCENT * label_size + i * label_size * 1.3 for i in range(len(label_lines))]
        bottom = (label_y[-1] if label_y else number_y) + DESCENT * label_size
        if bottom <= limit and _complete(label_lines, number_label):
            break
    svg.rect(pad, pad, 64.0 * k, 6.0 * k, theme.series[0], rx=3.0 * k)
    for line, y in zip(head_lines, head_y):
        svg.text(pad, y, line, head_size, theme.text, bold=True)
    svg.text(pad, number_y, number_text, number_size, number_color or theme.text, bold=True)
    for line, y in zip(label_lines, label_y):
        svg.text(pad, y, line, label_size, theme.dim)
    rows = _paint(_bar_items(bars), theme)
    fmt = fmt or (fmt_pct if percent else fmt_int if log else auto_format(row["value"] for row in rows))
    chart_top = body_top
    if bars_title:
        title_text, title_size = fit_line(bars_title, 20.0 * k, 14.0 * k, column)
        svg.text(right_x, body_top + ASCENT * title_size, title_text, title_size, theme.dim)
        chart_top = body_top + 34.0 * k
    if rows:
        _draw_hbars(
            svg, theme, (right_x, chart_top, column, limit - chart_top), rows,
            fmt=fmt, s=1.3 * k, log=log, percent=percent, value_labels="end", axis=False, grid=False,
        )  # fmt: skip
    svg.line(pad, _crisp(rule_y), width - pad, _crisp(rule_y), theme.grid, 1.0)
    if footer:
        footer_text, size = fit_line(footer, footer_size, 13.0 * k, content)
        svg.text(pad, footer_y, footer_text, size, theme.dim)
    description = desc or _describe(f"{headline} {number} {number_label}", [f"{bars_title}: " + ", ".join(f"{row['label']} {_row_text(row, fmt)}" for row in rows)] if rows else [])
    return svg.render(theme, headline, description)


# -- figures from result files --------------------------------------------------------------

# Variant names written by ``ucli.bench.routing`` (tests check that they still match).
ROUTER = "full (+ verbs, companions)"
BM25 = "bm25 (text only)"
GENERIC_ONLY = "generic tools only (same pack for every request)"
BM25_PLUS_GENERIC = "bm25 + generic tools (on every request)"
ROUTING_ARMS = (ROUTER, BM25_PLUS_GENERIC, BM25, GENERIC_ONLY)
ARM_LABELS = {ROUTER: "UnrealCLI router", BM25_PLUS_GENERIC: "BM25 + generic tools", BM25: "BM25 (text only)", GENERIC_ONLY: "Generic tools only"}
SPLIT_TITLES = {"test": "test split (not tuned on)", "fresh": "fresh requests from new authors", "dev": "dev split (tuned on)"}
PILOT_ARM_LABELS = {
    "stock": "Unreal tool search",
    "python": "Python path (instructed)",
    "map": "Pinned name map",
    "route": "UnrealCLI route call",
    "hook": "UnrealCLI prompt hook",
    "gateway": "UnrealCLI gateway",
    "route0": "UnrealCLI route call (before the fixes)",
    "hook0": "UnrealCLI prompt hook (before the fixes)",
}
PILOT_ARM_SLOTS = {"route": 0, "hook": 1, "map": 2}
# With more setups than the palette has colors, color stops naming a setup and marks one
# thing instead: whether a bar is UnrealCLI as it ships now. Every bar is labeled anyway.
PILOT_CURRENT_ARMS = ("route", "hook", "gateway")
# The context measure a pilot figure shows: the scorer's own (newer results), else the raw
# prompt size of the last request (older results). Each with its title and its definition.
CONTEXT_METRICS = {
    "task_context_tokens": (
        "Context the task added (tokens)",
        "the context the task added: the prompt size of the agent's last request minus the smallest first request any setup sent for the same task, "
        "so what a setup puts in up front counts against it and the harness's own prefix does not count",
    ),
    "last_prompt_tokens": ("Context at the last request (tokens)", "the prompt size of the agent's last request"),
}


@dataclass(frozen=True)
class Figure:
    """One drawn figure: its file stem, the SVG, and a caption computed from the data."""

    name: str
    svg: str
    caption: str
    sources: tuple[str, ...] = ()

    @property
    def alt(self) -> str:
        """The SVG's own description, for an ``alt`` attribute."""
        found = re.search(r"<desc[^>]*>(.*?)</desc>", self.svg, re.S)
        return html.unescape(found.group(1)) if found else self.caption

    @property
    def size(self) -> tuple[int, int]:
        found = re.search(r'<svg[^>]* width="(\d+)" height="(\d+)"', self.svg)
        return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def _engine_version(catalog: Mapping[str, Any]) -> str:
    raw = str((catalog.get("measured_on") or {}).get("version") or catalog.get("engine_version") or "")
    found = re.match(r"(\d+)\.(\d+)", raw)
    return f"{found.group(1)}.{found.group(2)}" if found else (raw or "?")


def _variant(routing: Mapping[str, Any] | None, name: str) -> Mapping[str, Any] | None:
    return ((routing or {}).get("variants") or {}).get(name)


def _split(routing: Mapping[str, Any]) -> str:
    return str((routing.get("meta") or {}).get("split") or "")


def _interval(row: Mapping[str, Any], key: str) -> tuple[float | None, float | None]:
    pair = row.get(f"{key}_ci95") or [None, None]
    return _opt(pair[0]), _opt(pair[1])


def _pct_interval(row: Mapping[str, Any], key: str) -> str:
    low, high = _interval(row, key)
    return f"{fmt_pct(row[key])} ({fmt_pct(low)} to {fmt_pct(high)})" if low is not None and high is not None else fmt_pct(row[key])


def _p(value: float) -> str:
    return "< 0.0001" if value < 0.0001 else f"= {value:.2g}"


def _versus_baseline(routing: Mapping[str, Any]) -> str:
    """What the exact McNemar tests in the result say about the router against BM25 plus the generic tools."""
    comparison = next((value for label, value in (routing.get("comparisons") or {}).items() if label.endswith(BM25_PLUS_GENERIC)), None)
    if not comparison:
        return ""
    tests = []
    for key, name in (("pack_hit", "pack hit"), ("pack_complete", "pack complete")):
        entry = comparison.get(key) or {}
        if entry.get("mcnemar_p") is not None:
            tests.append((name, float(entry["mcnemar_p"]), int(entry.get("gained") or 0), int(entry.get("lost") or 0)))
    if not tests:
        return ""
    if all(p >= 0.05 for _name, p, _gained, _lost in tests):
        listed = " and ".join(f"p {_p(p)} for {name}" for name, p, _gained, _lost in tests)
        return f"Exact McNemar tests cannot tell the router from that baseline on either measure ({listed})."
    sentences = []
    for name, p, gained, lost in tests:
        if p < 0.05:
            leader = "the router" if gained > lost else "that baseline"
            sentences.append(f"On {name}, {leader} is ahead by more than noise (exact McNemar p {_p(p)}; the router gains {gained} requests and loses {lost}).")
        else:
            sentences.append(f"On {name} the two cannot be told apart (p {_p(p)}).")
    return " ".join(sentences)


def catalog_figure(
    catalog: Mapping[str, Any],
    routing: Mapping[str, Any] | None = None,
    *,
    theme: str | Theme = "dark",
    width: int = 800,
    source: str = "evals/results/catalog_ue59.json",
    routing_source: str = "evals/results/routing_test.json",
) -> Figure:
    """The size of the tool catalog under each way of exposing it, on a log scale."""
    t = get_theme(theme)
    version = _engine_version(catalog)
    tools, toolsets = int(catalog.get("tools") or 0), int(catalog.get("toolsets") or 0)
    eager = int(catalog.get("eager_definitions_chars") or 0)
    listing = int(catalog.get("list_toolsets_chars") or 0)
    toolset_mean = int(catalog.get("describe_toolsets_mean_chars") or 0)
    tool_mean = int(catalog.get("describe_tools_mean_chars") or 0)
    router = _variant(routing, ROUTER)
    rows: list[dict[str, Any]] = [
        {"label": "Every tool definition, up front", "value": eager},
        {"label": "Toolset listing (list_toolsets)", "value": listing},
        {"label": "One toolset described (mean)", "value": toolset_mean},
        {"label": "One tool described (mean)", "value": tool_mean},
    ]
    if router:
        rows.append({"label": "UnrealCLI pack (mean)", "value": router["pack_chars_mean"], "highlight": True})
    sources = (source, routing_source) if router else (source,)
    split = _split(routing or {}) or "test"
    subtitle = f"{tools:,} tools in {toolsets} toolsets. Characters on a log scale: each gridline is 10{TIMES} the one before."
    svg = log_bar_chart(rows, title=f"Tool text in the model's context, Unreal Engine {version}", subtitle=subtitle, source=", ".join(sources), theme=t, width=width, fmt=fmt_int)
    share = float(catalog.get("eager_share_of_1m_context") or 0.0)
    ratio = catalog.get("chars_per_token")
    caption = (
        f"Characters of tool text under each way of exposing the {tools:,} MCP tools of Unreal Engine {version} ({toolsets} toolsets), "
        f"on a log scale where each gridline is ten times the one before. Registering every definition up front costs {eager:,} characters"
        + (f", about {fmt_pct(share, 0)} of a 1M-token context at {ratio:g} characters per token" if share and ratio else "")
        + f". Unreal's own tool search avoids that: it exposes {int(catalog.get('tool_search_tools_list_chars') or 0):,} characters of meta-tools, "
        f"its toolset listing is {listing:,} characters, and describing one toolset or one tool adds {toolset_mean:,} or {tool_mean:,} characters on average "
        f"(the largest are {int(catalog.get('describe_toolsets_max_chars') or 0):,} and {int(catalog.get('describe_tools_max_chars') or 0):,})."
    )
    if router:
        caption += (
            f" The router's pack averaged {int(router['pack_chars_mean']):,} characters and {router['pack_tools_mean']:.1f} tools over the {router['n']} scored requests "
            f"of the {SPLIT_TITLES.get(split, split + ' split')}, {eager / max(1, router['pack_chars_mean']):,.0f} times less than every definition."
        )
    caption += " Characters are exact; tokens are estimates."
    return Figure("catalog_sizes", svg, caption, sources)


def pack_quality_figure(routing: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/routing_test.json") -> Figure:
    """Pack hit and pack complete for the router and its baselines, with their intervals."""
    t = get_theme(theme)
    split = _split(routing) or "test"
    variants = routing.get("variants") or {}
    arms = [name for name in ROUTING_ARMS if name in variants]
    if ROUTER not in variants:
        raise ValueError("the routing result has no router variant")
    router, base = variants[ROUTER], variants.get(BM25_PLUS_GENERIC)

    def series(key: str, name: str, color: str) -> dict[str, Any]:
        pairs = [_interval(variants[arm], key) for arm in arms]
        return {"name": name, "color": color, "values": [variants[arm][key] for arm in arms], "lows": [p[0] for p in pairs], "highs": [p[1] for p in pairs]}

    categories = [{"label": ARM_LABELS[arm], "bold": arm == ROUTER} for arm in arms]
    groups = [series("pack_hit", "A correct first tool is in the pack", t.series[0]), series("pack_complete", "Everything the task needs is in the pack", t.series[1])]
    title = f"Is the right tool in the pack? {SPLIT_TITLES.get(split, split).capitalize()}"
    subtitle = f"{router['n']} scored requests. Bars: share of requests; whiskers: 95% bootstrap intervals."
    svg = grouped_bar_chart(categories, groups, title=title, subtitle=subtitle, source=source, theme=t, width=width, percent=True, x_title="Share of scored requests")
    caption = (
        f"Share of the {router['n']} scored requests in the {SPLIT_TITLES.get(split, split)} whose pack holds a correct first tool (pack hit) "
        f"and everything the task needs (pack complete), for the router and {len(arms) - 1} baselines. Bars are point estimates; whiskers are "
        f"95% bootstrap intervals over requests, on a 0 to 100% scale. The router: pack hit {_pct_interval(router, 'pack_hit')}, "
        f"pack complete {_pct_interval(router, 'pack_complete')}."
    )
    if base:
        caption += (
            f" BM25 plus the generic tools on every request, the baseline to beat: {_pct_interval(base, 'pack_hit')} and {_pct_interval(base, 'pack_complete')}. "
            f"{_versus_baseline(routing)} The router's packs average {int(router['pack_chars_mean']):,} characters, "
            f"{fmt_pct(router['pack_chars_mean'] / max(1, base['pack_chars_mean']), 0)} of that baseline's {int(base['pack_chars_mean']):,}."
        )
    if BM25 in variants:
        caption += f" Plain BM25 text search reaches a pack hit of {fmt_pct(variants[BM25]['pack_hit'])}."
    clean = routing.get("without_exposed_items") or {}
    if clean.get(ROUTER) and clean.get("exposed_scored_items"):
        caption += (
            f" While the router was tuned, the text of {clean['exposed_scored_items']} scored requests in this split was shown to the tuning session; "
            f"without them (n = {clean[ROUTER]['n']}) the router's pack hit is {fmt_pct(clean[ROUTER]['pack_hit'])}."
        )
    return Figure(f"pack_quality_{split}", svg, caption, (source,))


def pack_size_figure(routing: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/routing_test.json") -> Figure:
    """Mean pack size against pack hit for the router and its baselines."""
    t = get_theme(theme)
    split = _split(routing) or "test"
    variants = routing.get("variants") or {}
    arms = [name for name in ROUTING_ARMS if name in variants]
    if ROUTER not in variants:
        raise ValueError("the routing result has no router variant")
    points = []
    for arm in arms:
        low, high = _interval(variants[arm], "pack_hit")
        points.append({"label": ARM_LABELS[arm], "x": variants[arm]["pack_chars_mean"], "y": variants[arm]["pack_hit"], "low": low, "high": high, "color": t.series[0] if arm == ROUTER else t.neutral, "bold": arm == ROUTER})
    router = variants[ROUTER]
    title = f"Pack size against pack hit, {SPLIT_TITLES.get(split, split)}"
    subtitle = f"{router['n']} scored requests. Up and to the left is better; whiskers: 95% bootstrap intervals."
    svg = scatter_chart(points, title=title, subtitle=subtitle, source=source, theme=t, width=width, percent_y=True, x_domain=(0, None), y_domain=(0, 1), x_title="Mean pack size (characters)", y_title="Pack hit: a correct first tool is in the pack")
    listed = "; ".join(f"{ARM_LABELS[arm]} {int(variants[arm]['pack_chars_mean']):,} characters and {fmt_pct(variants[arm]['pack_hit'])}" for arm in arms)
    caption = (
        f"Each point is one way of building the pack, on the {SPLIT_TITLES.get(split, split)}: its mean size in characters (x, from zero) and the share of the "
        f"{router['n']} scored requests whose pack holds a correct first tool (y, 0 to 100%), with 95% bootstrap intervals. Up and to the left is better. {listed}."
    )
    base = variants.get(BM25_PLUS_GENERIC)
    if base:
        caption += f" The router's pack is {fmt_pct(router['pack_chars_mean'] / max(1, base['pack_chars_mean']), 0)} the size of BM25 plus the generic tools. {_versus_baseline(routing)}"
    return Figure(f"pack_size_vs_hit_{split}", svg, caption.strip(), (source,))


def _recall_points(row: Mapping[str, Any] | None) -> list[tuple[int, float]]:
    points = []
    for key, value in (row or {}).items():
        found = re.fullmatch(r"recall@(\d+)", str(key))
        if found and value is not None:
            points.append((int(found.group(1)), float(value)))
    return sorted(points)


def recall_figure(routing: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/routing_test.json") -> Figure:
    """Recall at K of the ranked list, router against BM25."""
    t = get_theme(theme)
    split = _split(routing) or "test"
    variants = routing.get("variants") or {}
    router, bm25 = _recall_points(variants.get(ROUTER)), _recall_points(variants.get(BM25))
    if not router:
        raise ValueError("the routing result has no recall for the router")
    series = [{"name": ARM_LABELS[ROUTER], "points": router, "color": t.series[0]}]
    if bm25:
        series.append({"name": ARM_LABELS[BM25], "points": bm25, "color": t.neutral})
    ks = sorted({k for k, _v in router + bm25})
    n = (variants.get(ROUTER) or {}).get("n")
    title = f"Recall@K of the ranked tools, {SPLIT_TITLES.get(split, split)}"
    subtitle = f"{n} scored requests. The ranking before first-step tools and companions are added to the pack."
    svg = line_chart(series, title=title, subtitle=subtitle, source=source, theme=t, width=width, percent=True, x_ticks=ks, x_fmt=lambda v: f"{v:.0f}", x_title="K, the number of ranked tools looked at", y_title="A correct tool is among the top K")
    caption = f"Share of the {n} scored requests in the {SPLIT_TITLES.get(split, split)} with a correct tool among the router's top K ranked tools, for K = {', '.join(str(k) for k in ks)} (0 to 100% scale)."
    if bm25:
        mine, theirs = dict(router), dict(bm25)
        shared = [k for k in ks if k in mine and k in theirs]
        if shared:
            caption += " " + "; ".join(f"at K = {k}, {fmt_pct(mine[k])} against {fmt_pct(theirs[k])} for BM25 text search" for k in (shared[0], shared[len(shared) // 2], shared[-1]) if k in mine) + "."
    caption += " This scores the ranking only; the pack adds first-step tools and companions on top."
    return Figure(f"recall_at_k_{split}", svg, caption, (source,))


# -- pilot figures --------------------------------------------------------------------------


def _pilot_arms(pilot: Mapping[str, Any]) -> list[str]:
    known = pilot.get("arms") or {}
    order = list(pilot.get("arms_order") or known)
    return [arm for arm in order if arm in known]


def _arm_label(arm: str) -> str:
    return PILOT_ARM_LABELS.get(arm, arm)


def _arm_color(arm: str, pilot: Mapping[str, Any], theme: Theme) -> str:
    """Each arm keeps one color in every pilot figure; the baseline is neutral. A run with more
    arms than colors shows UnrealCLI's current setups in the first color and the rest neutral."""
    if arm == pilot.get("baseline"):
        return theme.neutral
    if len([a for a in _pilot_arms(pilot) if a != pilot.get("baseline")]) > len(theme.series):
        return theme.series[0] if arm in PILOT_CURRENT_ARMS else theme.neutral
    if arm in PILOT_ARM_SLOTS:
        return theme.series[PILOT_ARM_SLOTS[arm]]
    taken = {PILOT_ARM_SLOTS[a] for a in _pilot_arms(pilot) if a in PILOT_ARM_SLOTS}
    free = [slot for slot in range(len(theme.series)) if slot not in taken]
    others = [a for a in _pilot_arms(pilot) if a != pilot.get("baseline") and a not in PILOT_ARM_SLOTS]
    position = others.index(arm) if arm in others else len(free)
    return theme.series[free[position]] if position < len(free) else theme.neutral


def _arm_mean(pilot: Mapping[str, Any], arm: str, metric: str) -> float:
    return _num((((pilot.get("arms") or {}).get(arm) or {}).get("all") or {}).get(metric, {}).get("mean"))


def _pilot_name(pilot: Mapping[str, Any], split: str | None) -> str:
    split = split or str(pilot.get("split") or "")
    run = str(pilot.get("run") or "").strip()
    parts = [part for part in (f"{split} split" if split else "", f"run {run}" if run else "") if part]
    return ", ".join(parts)


def _runs_of_each(pilot: Mapping[str, Any]) -> str:
    reps = pilot.get("reps")
    if not isinstance(reps, int) or reps < 1:
        return "an unrecorded number of runs of each"
    return "1 run of each" if reps == 1 else f"{reps} runs of each"


def _pilot_tasks(pilot: Mapping[str, Any]) -> int:
    return len({row.get("task") for row in pilot.get("trials") or [] if row.get("task")})


def _models(pilot: Mapping[str, Any]) -> str:
    model = pilot.get("model")
    return ", ".join(model) if isinstance(model, list) else str(model or "")


def _context_metric(pilot: Mapping[str, Any]) -> str:
    """The context measure this pilot result carries (see CONTEXT_METRICS)."""
    summaries = [(data or {}).get("all") or {} for data in (pilot.get("arms") or {}).values()]
    return next((metric for metric in CONTEXT_METRICS if any(metric in summary for summary in summaries)), "task_context_tokens")


def pilot_arms_figure(pilot: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/pilot_test.json", split: str | None = None) -> Figure:
    """Tool calls, turns, context tokens and pass rate per arm of an end-to-end pilot."""
    t = get_theme(theme)
    split = split or str(pilot.get("split") or "test")
    arms = _pilot_arms(pilot)
    data = pilot.get("arms") or {}
    baseline = str(pilot.get("baseline") or "")

    def row(arm: str, value: float, **extra: Any) -> dict[str, Any]:
        return {"label": _arm_label(arm), "value": value, "color": _arm_color(arm, pilot, t), **extra}

    passing = []
    for arm in arms:
        low, high = (data[arm].get("pass_rate_interval") or [None, None])[:2]
        passing.append(row(arm, _num(data[arm].get("pass_rate")), low=low, high=high))
    metric = _context_metric(pilot)
    heading, meaning = CONTEXT_METRICS[metric]
    panels = [
        {"title": "Tool calls per trial", "items": [row(arm, _arm_mean(pilot, arm, "calls")) for arm in arms], "fmt": fmt_one},
        {"title": "Agent turns per trial", "items": [row(arm, _arm_mean(pilot, arm, "turns")) for arm in arms], "fmt": fmt_one},
        {"title": heading, "items": [row(arm, _arm_mean(pilot, arm, metric)) for arm in arms], "fmt": fmt_int},
        {"title": "Trials whose check passed", "items": passing, "percent": True},
    ]
    tasks = _pilot_tasks(pilot)
    title = f"End-to-end pilot: {len(arms)} ways to reach Unreal's tools on {tasks} tasks"
    subtitle = f"{pilot.get('scored', 0)} of {pilot.get('planned', 0)} trials scored ({_pilot_name(pilot, split)}). Means per trial; pass rate with 95% Wilson intervals."
    svg = small_multiples(panels, title=title, subtitle=subtitle, source=source, theme=t, width=width)
    described = "; ".join(
        f"{_arm_label(arm)}: {data[arm].get('trials', 0)} trials, {fmt_one(_arm_mean(pilot, arm, 'calls'))} calls, {fmt_one(_arm_mean(pilot, arm, 'turns'))} turns, "
        f"{fmt_int(_arm_mean(pilot, arm, metric))} context tokens, {data[arm].get('passed', 0)} of {data[arm].get('trials', 0)} passed"
        for arm in arms
    )
    caption = (
        f"End-to-end pilot on the {split} split: agents ({_models(pilot) or 'model not recorded'}) did {tasks} editor tasks under {len(arms)} setups, "
        f"{_runs_of_each(pilot)}, and a check script inside the editor decided each verdict. Bars are means per scored trial, each panel on "
        f"its own linear scale from zero, of tool calls, agent turns and {meaning} (tokens as reported by the API), and the share of trials that passed, "
        f"with 95% Wilson intervals on a 0 to 100% scale. {described}."
    )
    leaner = [arm for arm in arms if arm != baseline]
    if baseline in arms and leaner:
        best = min(leaner, key=lambda arm: _arm_mean(pilot, arm, metric))
        caption += (
            f" The least context is {_arm_label(best)}'s, {fmt_int(_arm_mean(pilot, best, metric))} tokens against "
            f"{fmt_int(_arm_mean(pilot, baseline, metric))} for {_arm_label(baseline)}; the paired figure says which differences the run can tell from noise."
        )
    return Figure(f"pilot_{split}_arms", svg, caption, (source,))


def pilot_paired_figure(pilot: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/pilot_test.json", split: str | None = None) -> Figure:
    """The paired per-task difference from the baseline arm, per metric, with its interval."""
    t = get_theme(theme)
    split = split or str(pilot.get("split") or "test")
    baseline = str(pilot.get("baseline") or "")
    paired = pilot.get("paired_vs_baseline") or {}
    arms = [arm for arm in _pilot_arms(pilot) if arm in paired]
    metric = _context_metric(pilot)
    measures = (("calls", "Tool calls per trial", fmt_one), ("turns", "Agent turns per trial", fmt_one), (metric, CONTEXT_METRICS[metric][0], fmt_int))
    panels = []
    notable = []
    for key, heading, fmt in measures:
        items = []
        for arm in arms:
            entry = ((paired[arm].get("metrics") or {}).get(key)) or {}
            diff = _num(entry.get("mean_difference"))
            low, high = (entry.get("interval") or [diff, diff])[:2]
            text = f"{fmt_signed(fmt(diff))} ({fmt(_num(low))} to {fmt(_num(high))})"
            items.append({"label": _arm_label(arm), "value": diff, "low": low, "high": high, "color": _arm_color(arm, pilot, t), "text": text})
            if _num(low) > 0 or _num(high) < 0:
                notable.append(f"{_arm_label(arm)} {heading[0].lower() + heading[1:]} {text}")
        panels.append({"title": heading, "items": items, "fmt": fmt, "value_labels": "column"})
    items = []
    for arm in arms:
        entry = paired[arm].get("pass_rate") or {}
        diff = _num(entry.get("mean_difference"))
        low, high = (entry.get("interval") or [diff, diff])[:2]
        text = f"{fmt_signed(fmt_points(diff))} ({fmt_number(_num(low) * 100, 1)} to {fmt_number(_num(high) * 100, 1)})"
        items.append({"label": _arm_label(arm), "value": diff, "low": low, "high": high, "color": _arm_color(arm, pilot, t), "text": text})
        if _num(low) > 0 or _num(high) < 0:
            notable.append(f"{_arm_label(arm)} pass rate {text}")
    panels.append({"title": "Pass rate (percentage points)", "items": items, "fmt": fmt_points, "tick_fmt": lambda v: fmt_number(v * 100, 0), "value_labels": "column"})
    tasks = max((int(paired[arm].get("tasks") or 0) for arm in arms), default=0)
    title = f"Difference from {_arm_label(baseline)}, task by task"
    subtitle = f"Mean of per-task differences over {tasks} tasks ({_pilot_name(pilot, split)}), with 95% bootstrap intervals. Zero means no difference."
    svg = small_multiples(panels, title=title, subtitle=subtitle, source=source, theme=t, width=width, columns=1)
    caption = (
        f"For each setup, the mean over {tasks} tasks of (setup minus {_arm_label(baseline)}), where a task's value under a setup is the mean of its runs; "
        f"whiskers are 95% bootstrap intervals over tasks, and each panel has its own linear scale around zero (pass rate in percentage points). "
        f"Below zero is fewer calls, fewer turns, less context ({CONTEXT_METRICS[metric][1]}); "
        "above zero is a higher pass rate. An interval that crosses zero is a difference this run cannot tell from noise. "
        + (f"Intervals that exclude zero: {'; '.join(notable)}." if notable else "No interval excludes zero.")
    )
    return Figure(f"pilot_{split}_paired", svg, caption, (source,))


def _task_means(pilot: Mapping[str, Any], arm: str, metric: str) -> dict[str, float]:
    cells: dict[str, list[float]] = {}
    for row in pilot.get("trials") or []:
        if row.get("arm") == arm and row.get("ran") and not row.get("check_error"):
            cells.setdefault(str(row.get("task")), []).append(_num(row.get(metric)))
    return {task: statistics.fmean(values) for task, values in cells.items() if values}


def pilot_tasks_figure(pilot: Mapping[str, Any], *, arm: str | None = None, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/pilot_test.json", split: str | None = None, task_names: bool = True) -> Figure:
    """Context tokens per task, the baseline arm against one chosen arm. With ``task_names``
    False the rows are numbered instead of named, for a task set that is still held out."""
    t = get_theme(theme)
    split = split or str(pilot.get("split") or "test")
    baseline = str(pilot.get("baseline") or "")
    metric = _context_metric(pilot)
    heading, meaning = CONTEXT_METRICS[metric]
    base = _task_means(pilot, baseline, metric)
    candidates = [name for name in _pilot_arms(pilot) if name != baseline]
    if arm is None:
        arm = max(candidates, key=lambda name: len(set(_task_means(pilot, name, metric)) & set(base)), default=None)
    if arm is None or arm == baseline:
        raise ValueError("the pilot has no arm to compare with the baseline")
    other = _task_means(pilot, arm, metric)
    tasks = sorted(set(base) & set(other), key=lambda task: (-base[task], task))
    if not tasks:
        raise ValueError(f"no task ran under both {baseline} and {arm}")
    rows = []
    changes = []
    for number, task in enumerate(tasks, 1):
        change = (other[task] - base[task]) / base[task] if base[task] else 0.0
        changes.append(change)
        rows.append({"label": task if task_names else f"Task {number}", "start": base[task], "end": other[task], "note": fmt_signed(fmt_pct(change, 0))})
    title = f"Context per task: {_arm_label(baseline)} against {_arm_label(arm)}"
    subtitle = f"{heading[0].upper() + heading[1:].replace(' (tokens)', '')}, mean over runs, for {len(tasks)} tasks ({_pilot_name(pilot, split)}). Right: change."
    colors = (t.neutral, _arm_color(arm, pilot, t))
    svg = dumbbell_chart(rows, start_name=_arm_label(baseline), end_name=_arm_label(arm), colors=colors, title=title, subtitle=subtitle, source=source, theme=t, width=width, fmt=fmt_int, x_title="Tokens (as reported by the API)")
    lower = sum(1 for change in changes if change < 0)
    caption = (
        f"Each row is a task run under both {_arm_label(baseline)} and {_arm_label(arm)}: {meaning}, in tokens as reported by the API "
        f"(mean over runs), on a linear scale from zero, sorted by {_arm_label(baseline)}'s value. The right column is the relative change. "
        f"{_arm_label(arm)} used less context on {lower} of {len(tasks)} tasks"
        + (f"; the median change is {fmt_signed(fmt_pct(statistics.median(changes), 0))}." if changes else ".")
    )
    return Figure(f"pilot_{split}_tasks", svg, caption, (source,))


def pilot_context_figure(pilot: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/pilot_test.json", split: str | None = None) -> Figure:
    """What the context at the end of a trial is made of: the first request, and what the work added."""
    t = get_theme(theme)
    split = split or str(pilot.get("split") or "test")
    arms = _pilot_arms(pilot)
    parts = _context_parts(pilot)
    names = ["Shared start (harness prompt, tools, bare request)", "Added up front by the setup", "Added while working"]
    rows = [{"label": _arm_label(arm), "values": list(parts[arm]), "bold": arm != pilot.get("baseline")} for arm in arms]
    title = "What the context holds at the last request"
    subtitle = f"Mean tokens per trial as reported by the API ({_pilot_name(pilot, split)}). The shared start is the same for every setup."
    svg = stacked_bar_chart(rows, names, colors=[t.neutral, t.series[1], t.series[0]], title=title, subtitle=subtitle, source=source, theme=t, width=width, fmt=fmt_int, x_title="Tokens")
    caption = (
        "The prompt size of the agent's last request per setup (mean per scored trial, tokens as reported by the API, linear scale from zero), split in three: "
        "the shared start, which is the smallest first request any setup sent for the task (the harness's own prompt and tools and the bare request); "
        "what the setup put in up front beyond that (a pack, a map, an instruction); and what the work added before the last request (tool results and the agent's turns)."
    )
    if arms:
        front = max(arms, key=lambda arm: parts[arm][1])
        least = min(arms, key=lambda arm: parts[arm][2])
        most = max(arms, key=lambda arm: parts[arm][2])
        caption += (
            f" {_arm_label(front)} puts the most in up front ({fmt_int(parts[front][1])} tokens); {_arm_label(least)} adds the least while working "
            f"({fmt_int(parts[least][2])} tokens, against {fmt_int(parts[most][2])} for {_arm_label(most)})."
        )
    return Figure(f"pilot_{split}_context", svg, caption, (source,))


def _context_parts(pilot: Mapping[str, Any]) -> dict[str, tuple[float, float, float]]:
    """Per arm, the means over its scored trials of: the task's shared start (the smallest first
    request any arm sent for that task, as the scorer defines it), what the arm put in up front
    beyond that, and what the work added before the last request."""
    ran = [row for row in pilot.get("trials") or [] if row.get("ran")]
    floor: dict[str, float] = {}
    for row in ran:
        first = _num(row.get("first_prompt_tokens"))
        if first > 0:
            task = str(row.get("task"))
            floor[task] = min(floor.get(task, first), first)
    parts = {}
    for arm in _pilot_arms(pilot):
        mine = [row for row in ran if row.get("arm") == arm and not row.get("check_error")]
        if not mine:
            parts[arm] = (0.0, 0.0, 0.0)
            continue
        shared = [floor.get(str(row.get("task")), 0.0) for row in mine]
        front = [max(0.0, _num(row.get("first_prompt_tokens")) - start) for row, start in zip(mine, shared)]
        work = [max(0.0, _num(row.get("context_growth_tokens"))) for row in mine]
        parts[arm] = (statistics.fmean(shared), statistics.fmean(front), statistics.fmean(work))
    return parts


def pilot_long_context_figure(long: Mapping[str, Any], *, theme: str | Theme = "dark", width: int = 800, source: str = "evals/results/pilot_long_test.json") -> Figure:
    """Long sessions (``ucli bench pilot score-sessions``): what a session has added to the
    context after its first k tasks, one line per setup."""
    t = get_theme(theme)
    known = long.get("arms") or {}
    arms = [arm for arm in (long.get("arms_order") or known) if (known.get(arm) or {}).get("sessions")]
    if not arms:
        raise ValueError("the long-session result has no scored session")
    series, ends = [], []
    for arm in arms:
        rows = sorted(known[arm].get("by_part") or [], key=lambda row: int(row["part"]))
        if not rows:
            continue
        points = [(0, 0.0)] + [(int(row["part"]), _num(row["context_after_tokens"])) for row in rows]
        series.append({"name": _arm_label(arm), "points": points, "color": _arm_color(arm, long, t)})
        ends.append((arm, points[1][1], points[-1][0], points[-1][1]))
    if not series:
        raise ValueError("the long-session result has no request with a context size")
    last = max(count for _arm, _first, count, _value in ends)
    each = max(int((known[arm] or {}).get("sessions") or 0) for arm in arms)
    tasks = "held-out tasks" if str(long.get("split") or "") == "test" else "tasks"
    title = "Tokens a session has added to the context, by tasks done"
    subtitle = (
        f"One agent does {last} {tasks} in order in one session; mean over {each} session{'' if each == 1 else 's'} per setup. "
        "What a setup adds up front counts from the first task. Lower is better."
    )
    step = 1 if last <= 12 else 2
    svg = line_chart(
        series, title=title, subtitle=subtitle, source=source, theme=t, width=width, x_ticks=list(range(0, last + 1, step)), x_fmt=lambda v: f"{v:.0f}",
        y_fmt=fmt_int, x_title="Tasks done in the session", y_title="Tokens added so far",
    )
    first = "; ".join(f"{_arm_label(arm)} {fmt_int(value)}" for arm, value, _count, _end in ends)
    final = "; ".join(f"{_arm_label(arm)} {fmt_int(end)}" for arm, _value, _count, end in ends)
    caption = (
        f"Mean tokens a session had added to its context after each task, over {each} session{'' if each == 1 else 's'} of {last} {tasks} per setup: "
        f"the prompt size of the first request after a task was finished, minus the smallest first request any setup sent for the same tasks. "
        f"After the first task: {first}. After task {last}: {final}."
    )
    return Figure("pilot_long_context", svg, caption, (source,))


def social_card_figure(catalog: Mapping[str, Any], routing: Mapping[str, Any] | None = None, *, sources: Sequence[str] = ()) -> Figure:
    """The launch post's card, from the catalog sizes and the router's pack on a held-out split."""
    version = _engine_version(catalog)
    tools = int(catalog.get("tools") or 0)
    share = float(catalog.get("eager_share_of_1m_context") or 0.0)
    ratio = catalog.get("chars_per_token")
    router = _variant(routing, ROUTER)
    bars: list[dict[str, Any]] = [
        {"label": "All definitions up front", "value": int(catalog.get("eager_definitions_chars") or 0)},
        {"label": "Toolset listing", "value": int(catalog.get("list_toolsets_chars") or 0)},
        {"label": "One toolset described", "value": int(catalog.get("describe_toolsets_mean_chars") or 0)},
        {"label": "One tool described", "value": int(catalog.get("describe_tools_mean_chars") or 0)},
    ]
    headline = f"Unreal Engine {version} ships {tools:,} MCP tools."
    if router:
        # The pack is highlighted; the other bars go neutral (see _paint).
        bars.append({"label": "UnrealCLI pack", "value": router["pack_chars_mean"], "highlight": True})
        headline += f" UnrealCLI hands the model a pack of about {round(router['pack_tools_mean'])} per request."
    number = fmt_pct(share, 0)
    number_label = f"of a 1M-token context goes to tool definitions if all {tools:,} are loaded up front (estimated)"
    footer = "UnrealCLI" + (f" {DOT} numbers from {', '.join(sources)}" if sources else "")
    svg = social_card(headline=headline, number=number, number_label=number_label, bars=bars, bars_title="Characters of tool text, log scale (means)", footer=footer, log=True, fmt=fmt_int)
    caption = (
        f"Social card, 1200{TIMES}630, dark theme. Headline: {headline} Large number: {number} {number_label}"
        + (f", at {ratio:g} characters per token" if ratio else "")
        + ". Bars on a log scale: " + "; ".join(f"{bar['label']} {fmt_int(bar['value'])} characters" for bar in bars) + "."
    )
    return Figure("social_card", svg, caption, tuple(sources))


# -- the standard set -----------------------------------------------------------------------


def _load_json(path: str) -> dict[str, Any] | None:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def render_figures(
    results_dir: str,
    out_dir: str,
    theme: str = "dark",
    *,
    pilot_arm: str | None = None,
    pilot_task_names: bool = True,
    width: int = 800,
    source_prefix: str = "evals/results/",
) -> list[dict[str, Any]]:
    """Draw the standard figures from the result files in ``results_dir`` into ``out_dir``.

    Reads the catalog (``catalog_*.json``), the held-out routing results (``routing_test.json``,
    ``routing_fresh.json``) and, when present, end-to-end pilots (``pilot_test.json``,
    ``pilot_dev.json``, as written by ``ucli bench pilot score``). Never reads an eval set.
    ``pilot_arm`` picks the arm the per-task figure sets against the baseline, and
    ``pilot_task_names`` False numbers its rows instead of naming the tasks.
    Returns one entry per file written: ``path``, ``name``, ``caption``, ``alt``, ``sources``,
    ``width`` and ``height``. The social card is always drawn in the dark theme."""
    t = get_theme(theme)

    def load(name: str) -> dict[str, Any] | None:
        return _load_json(os.path.join(results_dir, name))

    def cite(name: str) -> str:
        return f"{source_prefix}{name}"

    figures: list[Figure] = []
    catalogs = sorted(os.path.basename(path) for path in glob.glob(os.path.join(glob.escape(results_dir), "catalog_*.json")))
    catalog_name = catalogs[-1] if catalogs else ""
    catalog = load(catalog_name) if catalog_name else None
    routing = {split: load(f"routing_{split}.json") for split in ("test", "fresh")}
    routing = {split: result for split, result in routing.items() if result and _variant(result, ROUTER)}
    lead_split = next(iter(routing), "")
    lead = routing.get(lead_split)
    lead_name = f"routing_{lead_split}.json"
    if catalog:
        figures.append(catalog_figure(catalog, lead, theme=t, width=width, source=cite(catalog_name), routing_source=cite(lead_name)))
    for split, result in routing.items():
        name = cite(f"routing_{split}.json")
        figures.append(pack_quality_figure(result, theme=t, width=width, source=name))
        figures.append(pack_size_figure(result, theme=t, width=width, source=name))
        if _recall_points(_variant(result, ROUTER)):
            figures.append(recall_figure(result, theme=t, width=width, source=name))
    for split in ("test", "dev"):
        name = f"pilot_{split}.json"
        pilot = load(name)
        if not pilot or not _pilot_arms(pilot):
            continue
        options = {"theme": t, "width": width, "source": cite(name), "split": split}
        figures.append(pilot_arms_figure(pilot, **options))
        if pilot.get("paired_vs_baseline"):
            figures.append(pilot_paired_figure(pilot, **options))
            try:
                figures.append(pilot_tasks_figure(pilot, arm=pilot_arm, task_names=pilot_task_names, **options))
            except ValueError:
                pass  # no task ran under both the baseline and another arm
        figures.append(pilot_context_figure(pilot, **options))
    long = load("pilot_long_test.json")
    if long and long.get("kind") == "sessions":
        try:
            figures.append(pilot_long_context_figure(long, theme=t, width=width, source=cite("pilot_long_test.json")))
        except ValueError:
            pass  # no session was scored
    if catalog:
        figures.append(social_card_figure(catalog, lead, sources=[cite(catalog_name)] + ([cite(lead_name)] if lead else [])))
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for figure in figures:
        path = os.path.join(out_dir, f"{figure.name}.svg")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(figure.svg)
        width_px, height_px = figure.size
        written.append({"path": path, "name": figure.name, "caption": figure.caption, "alt": figure.alt, "sources": list(figure.sources), "width": width_px, "height": height_px})
    return written


# -- checking a drawing ---------------------------------------------------------------------


def check_layout(svg: str, tolerance: float = 0.5) -> list[str]:
    """Text in ``svg`` that overlaps other text or leaves the canvas, judged with the same
    width estimate the layout used. An empty list means no problem was found."""
    root = ET.fromstring(svg)
    width, height = float(root.get("width") or 0), float(root.get("height") or 0)
    boxes = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "text":
            continue
        content = "".join(element.itertext())
        size = float(element.get("font-size") or 12)
        bold = (element.get("font-weight") or "") in ("bold", "600", "700")
        left = float(element.get("x") or 0)
        baseline = float(element.get("y") or 0)
        span = text_width(content, size, bold)
        anchor = element.get("text-anchor") or "start"
        left -= span / 2 if anchor == "middle" else span if anchor == "end" else 0.0
        boxes.append((left, baseline - ASCENT * size, left + span, baseline + DESCENT * size, content))
    problems = []
    for x0, y0, x1, y1, content in boxes:
        if x0 < -tolerance or y0 < -tolerance or x1 > width + tolerance or y1 > height + tolerance:
            problems.append(f"outside the canvas: {content!r}")
    for i, first in enumerate(boxes):
        for second in boxes[i + 1 :]:
            if first[0] < second[2] - tolerance and second[0] < first[2] - tolerance and first[1] < second[3] - tolerance and second[1] < first[3] - tolerance:
                problems.append(f"overlap: {first[4]!r} and {second[4]!r}")
    return problems


# -- command line ---------------------------------------------------------------------------


def run_charts_command(args: argparse.Namespace) -> int:
    written = render_figures(args.results, args.out, args.theme, pilot_arm=args.pilot_arm, pilot_task_names=not args.number_pilot_tasks, width=args.width)
    for entry in written:
        print(f"{entry['path']} ({entry['width']}x{entry['height']}): {entry['caption']}")
    print(f"{len(written)} figures in {args.out}")
    return 0


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--results", default="evals/results", help="folder with the result files")
    parser.add_argument("--out", required=True, help="folder for the SVG files")
    parser.add_argument("--theme", choices=sorted(THEMES), default="dark", help="dark for the website, light for GitHub (transparent)")
    parser.add_argument("--pilot-arm", help="the arm the per-task pilot figure compares with the baseline (default: the one sharing the most tasks)")
    parser.add_argument("--number-pilot-tasks", action="store_true", help="number the rows of the per-task pilot figure instead of naming the tasks (for a held-out task set)")
    parser.add_argument("--width", type=int, default=800)
    parser.set_defaults(run=run_charts_command)


def add_charts_parser(kinds: argparse._SubParsersAction) -> None:
    """Add ``charts`` to the ``ucli bench`` subcommands."""
    _add_arguments(kinds.add_parser("charts", help="draw the SVG figures (README, benchmark page, website, social card) from result files"))


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # captions hold a true minus sign, which some consoles cannot print
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    parser = argparse.ArgumentParser(prog="python -m ucli.bench.charts", description="Draw the SVG figures from result files.")
    _add_arguments(parser)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
