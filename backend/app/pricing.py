"""Standard short-context prices, in nanodollars per token (2026-12-28).

https://developers.openai.com/api/docs/models/gpt-6-luna
https://developers.openai.com/api/docs/models/gpt-5.3-codex
"""

MODEL = "gpt-6-luna"
LEGACY_MODEL = "gpt-5.3-codex"
BASE_URL = "https://api.openai.com/v1"
BILLION = 1_000_000_000
# Ordinary input, cache read, output, cache write (default 30-minute lifetime).
PRICES = {MODEL: (100, 10, 500, 125), LEGACY_MODEL: (1750, 175, 14000, 0)}


def charge(total, cached, output, written=0, *, model=MODEL):
    if (
        any(type(v) is not int or v < 0 for v in (total, cached, output, written))
        or cached + written > total
        or (model == LEGACY_MODEL and written)
    ):
        raise ValueError("Invalid usage")
    ordinary, read, generated, write = PRICES[model]
    return (
        (total - cached - written) * ordinary
        + cached * read
        + output * generated
        + written * write
    )


def standard_estimate(config, total, cached, output, written=0):
    model = config.get("MODEL")
    if (
        model in PRICES
        and config.get("BASE_URL", "").rstrip("/") == BASE_URL
        and cached is not None
        and written is not None
    ):
        return charge(total, cached, output, written, model=model) / BILLION
    return None
