"""GPT-5.3-Codex standard token tariff, 2026-12-25. Integer nanodollars.

https://developers.openai.com/api/docs/models/gpt-5.3-codex
"""

MODEL = "gpt-5.3-codex"
BASE_URL = "https://api.openai.com/v1"
BILLION = 1_000_000_000
PRICE = (1750, 175, 14000)


def charge(total, cached, output):
    if not 0 <= cached <= total or output < 0:
        raise ValueError("Invalid usage")
    return (total - cached) * PRICE[0] + cached * PRICE[1] + output * PRICE[2]


def standard_estimate(config, total, cached, output):
    if (
        config.get("MODEL") == MODEL
        and config.get("BASE_URL", "").rstrip("/") == BASE_URL
        and cached is not None
    ):
        return charge(total, cached, output) / BILLION
    return None
