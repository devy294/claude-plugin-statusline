"""Model pricing table and per-message cost computation.

Rates are USD per million tokens, sourced from the claude-api skill's model
table (cached 2026-06-24). See DESIGN.md for provenance.
"""

MILLION = 1_000_000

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
    "claude-haiku-4-5-20251001": (1.0, 5.0),
    # Sentinel Claude Code emits for API-error / connection-closed assistant
    # messages. Carries no billable tokens; rate is irrelevant but explicit
    # here so it doesn't show up in unknown_models as noise.
    "<synthetic>": (0.0, 0.0),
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


def rate_for(model, fast=False):
    """Return (input_rate, output_rate, known) for a model id."""
    if fast and model in FAST_RATES:
        return (*FAST_RATES[model], True)
    if model in RATES:
        return (*RATES[model], True)
    return (*UNKNOWN_RATE, False)


def cost_for_usage(model, usage):
    """Return (cost_usd, known) for one assistant message's usage block."""
    in_rate, out_rate, known = rate_for(model, usage.get("speed") == "fast")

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
    cost = (
        billable_input * in_rate + usage.get("output_tokens", 0) * out_rate
    ) / MILLION
    return cost, known
