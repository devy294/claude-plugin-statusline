"""Model pricing table and per-message cost computation.

Rates are USD per million tokens, sourced from the claude-api skill's model
table (cached 2026-06-24). See DESIGN.md for provenance.
"""

import re

MILLION = 1_000_000

# Sentinel Claude Code emits as the "model" for API-error / connection-closed
# assistant messages. Not a real model id, so it has no rate of its own —
# see cost_for_usage, which special-cases it only when it carries no tokens.
SYNTHETIC_MODEL = "<synthetic>"

# model id -> (input rate, output rate)
RATES = {
    "claude-fable-5": (10.0, 50.0),
    "claude-mythos-5": (10.0, 50.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-opus-4-5": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}

# Fast mode is a premium tier on the Opus 5 / 4.8 models only.
FAST_RATES = {
    "claude-opus-5": (10.0, 50.0),
    "claude-opus-4-8": (10.0, 50.0),
}

# Applied to unrecognised model ids. Overestimating is safer than
# underestimating for a cost display, and the caller flags it.
UNKNOWN_RATE = (5.0, 25.0)

CACHE_READ_MULT = 0.1
CACHE_5M_MULT = 1.25
CACHE_1H_MULT = 2.0

# Transcripts sometimes carry a dated snapshot id, e.g.
# "claude-haiku-4-5-20251001" for "claude-haiku-4-5". Matched only when the
# suffix is exactly 8 digits so short numeric suffixes like the "-8" in
# "claude-opus-4-8" are never mistaken for a date.
_DATE_SUFFIX_RE = re.compile(r"-\d{8}$")


def _lookup(table, model):
    """Look up `model` in `table`, retrying with a trailing date stripped."""
    if model in table:
        return table[model]
    base = _DATE_SUFFIX_RE.sub("", model)
    if base != model and base in table:
        return table[base]
    return None


def rate_for(model, fast=False):
    """Return (input_rate, output_rate, known) for a model id."""
    if fast:
        rates = _lookup(FAST_RATES, model)
        if rates is not None:
            return (*rates, True)
    rates = _lookup(RATES, model)
    if rates is not None:
        return (*rates, True)
    return (*UNKNOWN_RATE, False)


def cost_for_usage(model, usage):
    """Return (cost_usd, known) for one assistant message's usage block."""
    creation = usage.get("cache_creation") or {}
    if creation:
        cache_write = (
            creation.get("ephemeral_5m_input_tokens", 0) * CACHE_5M_MULT
            + creation.get("ephemeral_1h_input_tokens", 0) * CACHE_1H_MULT
        )
    else:
        # Older entries only carry the flat total; assume the 5m tier.
        cache_write = usage.get("cache_creation_input_tokens", 0) * CACHE_5M_MULT

    billable_input = (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0) * CACHE_READ_MULT
        + cache_write
    )
    output_tokens = usage.get("output_tokens", 0)

    # The synthetic sentinel is free only when it actually carries no
    # tokens (the API-error case observed in practice). A synthetic row
    # with real usage is priced and flagged like any other unknown model —
    # overestimating and flagging is safer than trusting a $0 rate blind.
    if model == SYNTHETIC_MODEL and billable_input == 0 and output_tokens == 0:
        return 0.0, True

    in_rate, out_rate, known = rate_for(model, usage.get("speed") == "fast")
    cost = (billable_input * in_rate + output_tokens * out_rate) / MILLION
    return cost, known
