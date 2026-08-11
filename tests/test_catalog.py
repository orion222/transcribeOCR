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
