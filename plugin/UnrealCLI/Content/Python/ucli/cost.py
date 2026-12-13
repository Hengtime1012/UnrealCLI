"""Dollar cost of an agent session, with and without prompt caching.

An agent loop re-sends its whole history on every request, so a block of text added at
turn 1 (a tool catalog listing, say) is paid for again on every later turn. Prompt
caching makes those re-reads cheap but not free, and the first write costs a premium.
``session_cost`` models exactly that, so comparisons do not flatter either side:

* without caching every request pays full input price for its entire prompt;
* with caching the part of the prompt seen on the previous request is a cache read,
  and the newly appended part is a cache write.

Prices are list prices per million tokens and are data, not code: edit ``PRICES`` or
pass your own ``ModelPrice``. Source and date are recorded in ``PRICE_SOURCE``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

PRICE_SOURCE = "Anthropic list prices as published in the Claude API reference, cached 2026-11-03"

# Prompts shorter than this are not cached at all on the current models.
MIN_CACHEABLE_TOKENS = 512


@dataclass(frozen=True)
class ModelPrice:
    model: str
    input_per_mtok: float
    output_per_mtok: float
    cache_read_multiplier: float = 0.1
    cache_write_multiplier: float = 1.25  # 5-minute cache entries
    # Some models charge a whole request at a higher rate once its prompt passes a size.
    long_prompt_tokens: float = 0.0  # 0 = no such tier
    long_input_per_mtok: float = 0.0
    long_output_per_mtok: float = 0.0

    def _long(self, prompt_tokens: float) -> bool:
        return bool(self.long_prompt_tokens) and prompt_tokens > self.long_prompt_tokens

    def input_cost(self, tokens: float, prompt_tokens: float = 0.0) -> float:
        rate = self.long_input_per_mtok if self._long(prompt_tokens) else self.input_per_mtok
        return tokens * rate / 1_000_000

    def output_cost(self, tokens: float, prompt_tokens: float = 0.0) -> float:
        rate = self.long_output_per_mtok if self._long(prompt_tokens) else self.output_per_mtok
        return tokens * rate / 1_000_000


PRICES: dict[str, ModelPrice] = {
    # $0.10 / $0.50 while the prompt is 100K tokens or fewer, $0.50 / $2.50 above that.
    "claude-haiku-5-5": ModelPrice(
        "claude-haiku-5-5", 0.10, 0.50, cache_read_multiplier=0.1, long_prompt_tokens=100_000, long_input_per_mtok=0.50, long_output_per_mtok=2.50
    ),
    "claude-sonnet-5-5": ModelPrice("claude-sonnet-5-5", 2.00, 10.00, cache_read_multiplier=0.05),
    "claude-opus-5-5": ModelPrice("claude-opus-5-5", 4.00, 20.00, cache_read_multiplier=0.05),
    "claude-fable-5-2": ModelPrice("claude-fable-5-2", 8.00, 40.00, cache_read_multiplier=0.025),
}

# The decision engine's tiers map to concrete models here; change the mapping, not the engine.
TIER_MODELS: dict[str, str] = {
    "small": "claude-haiku-5-5",
    "medium": "claude-sonnet-5-5",
    "large": "claude-opus-5-5",
}


def price_for(model_or_tier: str) -> ModelPrice:
    model = TIER_MODELS.get(model_or_tier, model_or_tier)
    try:
        return PRICES[model]
    except KeyError:
        raise KeyError(f"no price for {model_or_tier!r}; known models: {sorted(PRICES)}") from None


@dataclass
class Turn:
    """One model request: tokens newly appended to the prompt, and tokens generated."""

    new_input_tokens: float
    output_tokens: float = 0.0
    label: str = ""


@dataclass
class SessionCost:
    model: str
    caching: bool
    requests: int = 0
    input_tokens_billed: float = 0.0  # every prompt token on every request, cached or not
    fresh_input_tokens: float = 0.0  # tokens that entered the prompt (each counted once)
    output_tokens: float = 0.0
    input_cost: float = 0.0
    output_cost: float = 0.0
    per_turn: list[dict[str, float]] = field(default_factory=list)

    @property
    def total_cost(self) -> float:
        return self.input_cost + self.output_cost


def session_cost(
    turns: list[Turn],
    price: ModelPrice,
    static_prefix_tokens: float = 0.0,
    caching: bool = True,
    warm_prefix_tokens: float = 0.0,
) -> SessionCost:
    """Price a sequence of requests that share a growing prompt.

    ``static_prefix_tokens`` is what is in the prompt before the first turn (system
    prompt and tool definitions). Each turn appends ``new_input_tokens`` (the user
    message or tool results) and then the model's ``output_tokens`` join the history.

    ``warm_prefix_tokens`` is how much of that prefix a cache already holds when the
    session starts, because an earlier session wrote it within the cache's lifetime.
    With 0 (the default) the first request writes the whole prefix at the write premium.
    """
    result = SessionCost(model=price.model, caching=caching)
    history = float(static_prefix_tokens)  # tokens already in the prompt before this request
    previously_sent = min(float(warm_prefix_tokens), history)  # what a cache can hold before the first request
    for turn in turns:
        prompt = history + turn.new_input_tokens
        if caching and prompt >= MIN_CACHEABLE_TOKENS:
            cached = min(previously_sent, prompt) if previously_sent >= MIN_CACHEABLE_TOKENS else 0.0
            written = prompt - cached
            cost = price.input_cost(cached, prompt) * price.cache_read_multiplier + price.input_cost(written, prompt) * price.cache_write_multiplier
        else:
            cached = 0.0
            cost = price.input_cost(prompt, prompt)
        out_cost = price.output_cost(turn.output_tokens, prompt)
        result.requests += 1
        result.input_tokens_billed += prompt
        result.output_tokens += turn.output_tokens
        result.input_cost += cost
        result.output_cost += out_cost
        result.per_turn.append(
            {"prompt_tokens": prompt, "cached_tokens": cached, "output_tokens": turn.output_tokens, "cost": cost + out_cost}
        )
        previously_sent = prompt
        history = prompt + turn.output_tokens
    result.fresh_input_tokens = static_prefix_tokens + sum(turn.new_input_tokens for turn in turns)
    return result
