import httpx
import pytest

from scoreocr import catalog


def _client(handler, base_url="https://openrouter.test/api/v1"):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url=base_url)


def _entry(model_id, prompt="0.000002", completion="0.000012"):
    return {"id": model_id, "pricing": {"prompt": prompt, "completion": completion}}


def _catalogue(*entries):
    def handler(request):
        assert request.url.path.endswith("/models")
        return httpx.Response(200, json={"data": list(entries)})

    return handler


def test_per_token_strings_become_per_million_floats():
    with _client(_catalogue(_entry("google/gemini-3.1-pro-preview"))) as http:
        prices = catalog.fetch_prices(http_client=http)

    price = prices["google/gemini-3.1-pro-preview"]
    assert price.input_per_mtok == pytest.approx(2.0)
    assert price.output_per_mtok == pytest.approx(12.0)


def test_models_outside_the_curated_list_are_ignored():
    handler = _catalogue(
        _entry("google/gemini-3.1-pro-preview"),
        _entry("liquid/lfm-2.5-2.6b:free", prompt="0", completion="0"),
    )
    with _client(handler) as http:
        prices = catalog.fetch_prices(http_client=http)

    assert set(prices) == {"google/gemini-3.1-pro-preview"}


def test_a_curated_id_absent_from_the_response_is_dropped_not_invented():
    """A wrong id is a 404 at the first inference call, not a warning, so a
    model we cannot price is a model we must not offer."""
    with _client(_catalogue(_entry("google/gemini-3.1-pro-preview"))) as http:
        prices = catalog.fetch_prices(http_client=http)

    assert "anthropic/claude-opus-5" in catalog.CURATED_IDS
    assert "anthropic/claude-opus-5" not in prices


@pytest.mark.parametrize("pricing", [
    {"prompt": "0.000002"},                        # completion missing
    {"prompt": "free", "completion": "0.000012"},  # non-numeric
    {"prompt": None, "completion": "0.000012"},    # null
    "not-a-dict",
])
def test_malformed_pricing_drops_only_that_model(pricing):
    handler = _catalogue(
        {"id": "anthropic/claude-opus-5", "pricing": pricing},
        _entry("google/gemini-3.1-pro-preview"),
    )
    with _client(handler) as http:
        prices = catalog.fetch_prices(http_client=http)

    assert set(prices) == {"google/gemini-3.1-pro-preview"}


def test_http_error_propagates_as_an_httpx_error():
    def handler(request):
        return httpx.Response(503, text="unavailable")

    with _client(handler) as http:
        with pytest.raises(httpx.HTTPStatusError):
            catalog.fetch_prices(http_client=http)


def test_every_curated_entry_is_well_formed():
    assert catalog.DEFAULT_MODEL in catalog.CURATED_IDS
    assert len(catalog.CURATED_IDS) == len(catalog.CURATED), "duplicate id"
    for model in catalog.CURATED:
        assert model.tier in catalog.TIERS
        assert "/" in model.id, "OpenRouter ids are vendor-namespaced"
        assert model.label


def test_openrouter_still_re_exports_the_moved_constants():
    from scoreocr.openrouter import DEFAULT_BASE_URL, DEFAULT_MODEL

    assert DEFAULT_MODEL == catalog.DEFAULT_MODEL
    assert DEFAULT_BASE_URL == catalog.DEFAULT_BASE_URL


@pytest.fixture(autouse=True)
def _clear_cache():
    """The cache is module state; without this a test inherits its neighbour's."""
    catalog.reset_price_cache()
    yield
    catalog.reset_price_cache()


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _counting_client(responses):
    """A client that returns `responses` in order and counts its calls."""
    calls = {"n": 0}

    def handler(request):
        response = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        return response()

    return _client(handler), calls


def _ok():
    return httpx.Response(200, json={
        "data": [_entry("google/gemini-3.1-pro-preview")]})


def _boom():
    return httpx.Response(503, text="unavailable")


def test_a_success_is_not_refetched_inside_the_success_ttl():
    clock = _Clock()
    http, calls = _counting_client([_ok])
    with http:
        first, error = catalog.cached_prices(time_fn=clock, http_client=http)
        assert error is None
        clock.advance(catalog.SUCCESS_TTL - 1)
        second, _ = catalog.cached_prices(time_fn=clock, http_client=http)

    assert calls["n"] == 1
    assert first == second


def test_a_success_is_refetched_once_past_the_success_ttl():
    clock = _Clock()
    http, calls = _counting_client([_ok])
    with http:
        catalog.cached_prices(time_fn=clock, http_client=http)
        clock.advance(catalog.SUCCESS_TTL + 1)
        catalog.cached_prices(time_fn=clock, http_client=http)

    assert calls["n"] == 2


def test_a_failure_becomes_an_error_string_not_an_exception():
    http, _ = _counting_client([_boom])
    with http:
        prices, error = catalog.cached_prices(time_fn=_Clock(), http_client=http)

    assert prices == {}
    assert error and "catalogue" in error


def test_a_failure_is_not_refetched_inside_the_failure_ttl():
    """A sustained outage must not become one upstream request per page view,
    each stalling a visitor for the full read timeout."""
    clock = _Clock()
    http, calls = _counting_client([_boom])
    with http:
        catalog.cached_prices(time_fn=clock, http_client=http)
        clock.advance(catalog.FAILURE_TTL - 1)
        _, error = catalog.cached_prices(time_fn=clock, http_client=http)

    assert calls["n"] == 1
    assert error is not None


def test_a_failure_retries_past_the_failure_ttl_and_a_success_replaces_it():
    """A one-second blip must clear on the next page load, not ten minutes on."""
    clock = _Clock()
    http, calls = _counting_client([_boom, _ok])
    with http:
        _, error = catalog.cached_prices(time_fn=clock, http_client=http)
        assert error is not None

        clock.advance(catalog.FAILURE_TTL + 1)
        assert clock.now < 1000.0 + catalog.SUCCESS_TTL, "still inside SUCCESS_TTL"
        prices, error = catalog.cached_prices(time_fn=clock, http_client=http)

    assert calls["n"] == 2
    assert error is None
    assert "google/gemini-3.1-pro-preview" in prices


def test_the_failure_ttl_is_much_shorter_than_the_success_ttl():
    assert catalog.SUCCESS_TTL == 600.0
    assert catalog.FAILURE_TTL == 30.0


def _empty():
    return httpx.Response(200, json={"data": []})


def test_a_successful_but_empty_catalogue_is_an_error_held_for_the_failure_ttl():
    """A fetch that succeeds but prices none of our curated ids is a catalogue
    we cannot use. It must be classified as an error at cache time -- cached as
    a success it would pin the dashed-price state for the full SUCCESS_TTL
    instead of the much shorter FAILURE_TTL a one-off blip deserves."""
    clock = _Clock()
    http, calls = _counting_client([_empty, _ok])
    with http:
        prices, error = catalog.cached_prices(time_fn=clock, http_client=http)
        assert prices == {}
        assert error, "an empty catalogue must be reported as an error"

        clock.advance(catalog.FAILURE_TTL - 1)
        _, error = catalog.cached_prices(time_fn=clock, http_client=http)
        assert calls["n"] == 1, "still inside FAILURE_TTL"
        assert error

        clock.advance(2)
        assert clock.now < 1000.0 + catalog.SUCCESS_TTL, "still inside SUCCESS_TTL"
        prices, error = catalog.cached_prices(time_fn=clock, http_client=http)

    assert calls["n"] == 2, "must be retried at FAILURE_TTL, not SUCCESS_TTL"
    assert error is None
    assert "google/gemini-3.1-pro-preview" in prices
