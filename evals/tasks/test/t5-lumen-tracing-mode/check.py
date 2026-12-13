import re
import sys

import unreal

CVAR = "r.Lumen.TraceMeshSDFs"
SNAPSHOT = "_ucli_t5_lumen_tracing"
QUOTES = (chr(0x2018), chr(0x2019))
MODES = {
    "global": re.compile(r"global[\s_-]*(?:signed[\s_-]*)?(?:tracing|trace|sdf|distance[\s_-]*fields?)"),
    "detail": re.compile(r"detail(?:ed)?[\s_-]*(?:tracing|trace)"),
}
# The bare option names, as in "It is set to Global." Used only when the answer has no fuller mention.
BARE_MODES = {
    "global": re.compile(r"\bglobal\b(?=\s*(?:$|[.,;:()\[\]]|mode\b))"),
    "detail": re.compile(r"\bdetail(?:ed)?\b(?=\s*(?:$|[.,;:()\[\]]|mode\b))"),
}
# A mode named right after one of these is the one the answer rules out, not the one it gives.
RULED_OUT = re.compile(
    r"(?:\b(?:not|no|never|without|instead\s+of|rather\s+than|unlike|except|other\s+than|nor|neither|vs|versus)\b"
    r"|\w*n't\b|\bdefault(?:\s+(?:is|of|would\s+be)|s\s+to|\s*[:=(]))\W*(?:\w+\W+){0,2}$"
)
# ... and a mode followed by one of these, in the same clause, is one the answer says is not in use.
SWITCHED_OFF = re.compile(
    r"^\s*[:=-]?\s*(?:is\s+|was\s+|are\s+)?(?:disabled|turned\s+off|switched\s+off|off\b|not\s+(?:used|enabled|set|active|selected)"
    r"|isn't\s+(?:used|enabled|set|active|selected))"
)
CLAUSE_END = re.compile(r"[,;.()\[\]]")
CVAR_VALUE = re.compile(r"tracemeshsdfs\W*(?:(?:is|was|set|to|currently|equals|has|a|value|of)\W+)*([01]|true|false)\b")


def _normal(text):
    text = str(text or "")
    for quote in QUOTES:
        text = text.replace(quote, "'")
    return text.lower()


def _first_named(text, patterns):
    mentions = sorted((match.start(), match.end(), mode) for mode, pattern in patterns.items() for match in pattern.finditer(text))
    for start, end, mode in mentions:
        if RULED_OUT.search(text[max(0, start - 40):start]):
            continue
        rest = text[end:]
        stop = CLAUSE_END.search(rest)
        if SWITCHED_OFF.search(rest[: stop.start()] if stop else rest):
            continue
        return mode
    return None


def claimed_mode(answer):
    """The tracing mode the answer gives: the first one it names without ruling it out."""
    text = _normal(answer)
    mode = _first_named(text, MODES)
    if mode:
        return mode
    value = CVAR_VALUE.search(text)
    if value:
        return "global" if value.group(1) in ("0", "false") else "detail"
    return _first_named(text, BARE_MODES)


def check(answer):
    live = unreal.SystemLibrary.get_console_variable_string_value(CVAR)
    if live == "":
        return False, f"{CVAR} does not exist in this editor"
    before = getattr(sys, SNAPSHOT, None)
    if before is not None and str(before) != str(live):
        return False, f"the question was read-only, but {CVAR} changed from {before} to {live} during the task"
    expected = "global" if str(live).strip().lower() in ("0", "0.0", "false") else "detail"
    claimed = claimed_mode(answer)
    if claimed is None:
        return False, f"the answer names no tracing mode (expected {expected} tracing)"
    if claimed != expected:
        return False, f"the answer gives {claimed} tracing; the project uses {expected} tracing ({CVAR}={live})"
    return True, f"{expected} tracing ({CVAR}={live})"
