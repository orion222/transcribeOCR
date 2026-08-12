"""The models this app offers, and their prices from OpenRouter's catalogue.

Two decisions are worth knowing about. The list is curated by hand: a genuine
capability filter (image input, `tools`, `structured_outputs`) still leaves 195
of the catalogue's 406 models, far too many for a dropdown, and passing that
filter does not prove a model survives this pipeline's schemas. The prices,
by contrast, are read live -- hand-recorded prices drift, and a stale number
shown as a current one is worse than no number at all.

`/models` is public: no key, no auth.
"""

import os
import threading
import time
from dataclasses import dataclass

import httpx

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "google/gemini-3.1-pro-preview"

# This sits on a page load, not an inference call, so it gets a short timeout of
# its own rather than OpenRouterClient's 600s.
PRICES_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Prices move on the order of weeks, so a success holds for ten minutes. A
# failure holds for only thirty seconds, and the split is the point: one TTL
# cannot both stop a sustained outage from becoming one upstream request per
# page view -- each stalling a visitor for the full read timeout -- and let a
# one-second blip clear before ten minutes are up.
SUCCESS_TTL = 600.0
FAILURE_TTL = 30.0

TIERS = ("Frontier", "Mid", "Budget")


@dataclass(frozen=True)
class CuratedModel:
    id: str        # must match OpenRouter's catalogue exactly
    label: str     # short display name
    tier: str      # one of TIERS; drives the dropdown's option groups
    verified: bool = False


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float


# Every id below was checked against the live catalogue on 2026-08-11: each
# reports `image` in architecture.input_modalities and both `tools` and
# `structured_outputs` in supported_parameters.
#
# `verified=True` claims something stronger and rarer -- actually run end to end
# against ScoreMeta and MeasureIR. Only two models have that behind them (see
# commit 4743b26), which is why the flag exists at all: the UI marks the rest as
# untested rather than implying a test we never ran. Promote entries as they are
# verified.
CURATED: tuple[CuratedModel, ...] = (
    CuratedModel("anthropic/claude-opus-5", "Claude Opus 5", "Frontier"),
    CuratedModel("google/gemini-3.1-pro-preview", "Gemini 3.1 Pro", "Frontier",
                 verified=True),
    CuratedModel("openai/gpt-5.4", "GPT-5.4", "Frontier"),
    CuratedModel("anthropic/claude-opus-4.8", "Claude Opus 4.8", "Frontier"),
    # Kept despite not being the newest Anthropic entry: it is the prior default
    # and one of only two models with an end-to-end run behind it.
    CuratedModel("anthropic/claude-opus-4.5", "Claude Opus 4.5", "Frontier",
                 verified=True),
    CuratedModel("x-ai/grok-4.5", "Grok 4.5", "Frontier"),
    CuratedModel("anthropic/claude-sonnet-5", "Claude Sonnet 5", "Mid"),
    CuratedModel("openai/gpt-5.1", "GPT-5.1", "Mid"),
    CuratedModel("google/gemini-3.6-flash", "Gemini 3.6 Flash", "Mid"),
    CuratedModel("google/gemini-3.5-flash", "Gemini 3.5 Flash", "Mid"),
    CuratedModel("openai/gpt-5.4-mini", "GPT-5.4 Mini", "Budget"),
    CuratedModel("google/gemini-3-flash-preview", "Gemini 3 Flash", "Budget"),
    CuratedModel("google/gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", "Budget"),
    CuratedModel("qwen/qwen3-vl-235b-a22b-instruct", "Qwen3-VL 235B", "Budget"),
)

CURATED_IDS = frozenset(m.id for m in CURATED)


def base_url() -> str:
    return os.environ.get("OPENROUTER_BASE_URL") or DEFAULT_BASE_URL


def fetch_prices(http_client: httpx.Client | None = None) -> dict[str, Price]:
    """Prices for the curated models, in USD per million tokens.

    Raises httpx.HTTPError or ValueError on an unreachable or unusable
    catalogue; `cached_prices` is what turns those into a user-facing state.
    """
    if http_client is not None:
        payload = _get(http_client)
    else:
        with httpx.Client(base_url=base_url(), timeout=PRICES_TIMEOUT) as http:
            payload = _get(http)

    prices: dict[str, Price] = {}
    for entry in payload.get("data") or ():
        if not isinstance(entry, dict) or entry.get("id") not in CURATED_IDS:
            continue
        price = _price_of(entry.get("pricing"))
        if price is not None:
            prices[entry["id"]] = price
    return prices


def _get(http: httpx.Client) -> dict:
    response = http.get("/models")
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"unexpected catalogue payload: {str(payload)[:200]}")
    return payload


def _price_of(pricing) -> Price | None:
    """Per-token strings -> per-million-token floats, or None if unusable.

    Only `prompt` and `completion` are read. The catalogue also carries `image`,
    `internal_reasoning` (Gemini 3.1 Pro charges $12/M for reasoning tokens), and
    `overrides` that step prices up past 200k prompt tokens. Folding those in
    would be a cost model, not a price label.
    """
    if not isinstance(pricing, dict):
        return None
    try:
        return Price(
            input_per_mtok=float(pricing["prompt"]) * 1e6,
            output_per_mtok=float(pricing["completion"]) * 1e6,
        )
    except (KeyError, TypeError, ValueError):
        return None


_lock = threading.Lock()
_cached: tuple[float, dict[str, Price], str | None] | None = None


def cached_prices(time_fn=time.monotonic,
                  http_client: httpx.Client | None = None
                  ) -> tuple[dict[str, Price], str | None]:
    """(prices, error) for the curated models, memoized.

    `error` is None on success, and a message suitable for showing the user
    otherwise -- callers get a usable answer either way and never an exception,
    because a missing price must not stop someone converting a page.

    `time_fn` is injected so TTL tests advance a clock instead of sleeping.
    """
    global _cached

    now = time_fn()
    with _lock:
        if _cached is not None:
            expires, prices, error = _cached
            if now < expires:
                return prices, error

    try:
        prices = fetch_prices(http_client=http_client)
        # A catalogue that prices none of our curated ids is one we cannot use,
        # even though the request succeeded. Classifying it here rather than at
        # the endpoint is what earns it FAILURE_TTL: cached as a success it
        # would pin the dashed-price state for SUCCESS_TTL.
        error = None if prices else ("OpenRouter's catalogue did not list any "
                                     "of the models this app offers")
    except (httpx.HTTPError, ValueError, OSError) as exc:
        prices, error = {}, f"could not reach OpenRouter's model catalogue: {exc}"

    with _lock:
        _cached = (now + (FAILURE_TTL if error else SUCCESS_TTL), prices, error)
    return prices, error


def reset_price_cache() -> None:
    """Drop the memoized prices. For tests."""
    global _cached
    with _lock:
        _cached = None
