"""Token counting.

Characters are exact and are always reported. Tokens need a tokenizer, and the only
authoritative one for Claude models is the Messages ``count_tokens`` endpoint. Three
counters share one interface:

``RatioCounter`` (default, ``--tokenizer ratio``)
    characters / 2.5. Anthropic's model overview equates one million tokens with roughly
    2.5 million Unicode characters on the current tokenizer. It is an ESTIMATE, applied
    identically to every arm of a comparison, so ratios between arms equal the exact
    character ratios; absolute token and dollar figures carry its error.

``StructuralCounter`` (``--tokenizer structural``)
    a tokenizer-shaped estimate (about one token per short word or identifier fragment,
    one per one-to-two punctuation characters). JSON is punctuation heavy and compact
    signatures are not, so this shows how sensitive a result is to that difference.

``AnthropicCounter`` (``--tokenizer anthropic``)
    exact, model-specific counts from ``count_tokens``. Needs the ``anthropic`` package
    and credentials. Results produced with it are the only ones that should be called
    "tokens" without the word "estimated".
"""

from __future__ import annotations

import math
import re
from typing import Protocol

CHARS_PER_TOKEN = 2.5

_PIECE_RE = re.compile(r"[A-Za-z]+|[0-9]+|[ \t]*\n[ \t\n]*|[ \t]+|[^\sA-Za-z0-9]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+")


class TokenCounter(Protocol):
    name: str

    def count(self, text: str) -> int:
        """How many tokens ``text`` takes, exactly or by estimate."""
        ...


class RatioCounter:
    """Characters divided by a fixed ratio (default 2.5 characters per token)."""

    def __init__(self, chars_per_token: float = CHARS_PER_TOKEN) -> None:
        self.chars_per_token = chars_per_token
        self.name = f"estimate (chars/{chars_per_token:g})"

    def count(self, text: str) -> int:
        return int(math.ceil(len(text) / self.chars_per_token))


def structural_estimate(text: str) -> int:
    """Estimate tokens by walking the text the way a subword tokenizer would split it."""
    total = 0.0
    for match in _PIECE_RE.finditer(text):
        piece = match.group()
        first = piece[0]
        if first.isalpha():
            for fragment in _CAMEL_RE.findall(piece) or [piece]:
                total += 1 if len(fragment) <= 8 else math.ceil(len(fragment) / 5)
        elif first.isdigit():
            total += math.ceil(len(piece) / 3)
        elif "\n" in piece:
            total += 1  # a line break and its indentation
        elif first in " \t":
            continue  # single spaces ride along with the next token
        else:
            total += math.ceil(len(piece) / 2)
    return int(math.ceil(total))


class StructuralCounter:
    name = "estimate (structural)"

    def count(self, text: str) -> int:
        return structural_estimate(text)


class AnthropicCounter:
    """Exact counts from the Messages ``count_tokens`` endpoint, cached per text.

    Each count includes a few tokens of message framing, the same for every text, so
    comparisons between payloads stay fair.
    """

    def __init__(self, model: str = "claude-opus-5-5") -> None:
        try:
            import anthropic  # type: ignore[import-not-found]
        except ImportError as error:  # pragma: no cover - depends on the environment
            raise RuntimeError("the 'anthropic' package is required for --tokenizer anthropic (pip install anthropic)") from error
        self._client = anthropic.Anthropic()
        self.model = model
        self.name = f"count_tokens ({model})"
        self._cache: dict[str, int] = {}

    def count(self, text: str) -> int:
        if not text:
            return 0
        cached = self._cache.get(text)
        if cached is None:
            response = self._client.messages.count_tokens(model=self.model, messages=[{"role": "user", "content": text}])
            cached = int(response.input_tokens)
            self._cache[text] = cached
        return cached


# Kept as an alias so callers can ask for "the default estimator" without naming it.
EstimatingCounter = RatioCounter


def make_counter(kind: str | None = "ratio", model: str = "claude-opus-5-5") -> TokenCounter:
    if kind in ("ratio", "estimate", "", None):
        return RatioCounter()
    if kind == "structural":
        return StructuralCounter()
    if kind == "anthropic":
        return AnthropicCounter(model)
    raise ValueError(f"unknown tokenizer {kind!r}; use ratio, structural or anthropic")
