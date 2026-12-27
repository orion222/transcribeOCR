import io
import json as _json_mod
import time

import pytest
from fastapi.testclient import TestClient

from scoreocr import catalog
from scoreocr.catalog import DEFAULT_MODEL
from scoreocr.web.app import app_from_env, create_app
from tests.test_cli import StubInterpreter


def _png_bytes(path_drawer):
    buf = io.BytesIO()
    path_drawer().save(buf, format="PNG")
    return buf.getvalue()


def _client(tmp_path):
    app = create_app(tmp_path / "jobs", build_interpreter=StubInterpreter)
    return TestClient(app)


def _wait_complete(client, bid, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        m = client.get(f"/api/batches/{bid}").json()
        if m["status"] == "complete":
            return m
        time.sleep(0.1)
    raise AssertionError("batch did not complete in time")


def test_create_upload_start_snapshot(tmp_path):
    from tests.conftest import draw_page
    client = _client(tmp_path)

    bid = client.post("/api/batches", json={"self_check": False,
                                            "meta": {"title": "T"}}).json()["batch_id"]

    data = _png_bytes(draw_page)
    resp = client.post(
        f"/api/batches/{bid}/photos",
        files=[("files", ("p1.png", data, "image/png")),
               ("files", ("p2.png", data, "image/png"))],
    )
    assert resp.status_code == 200
    assert [p["order"] for p in resp.json()["photos"]] == [1, 2]

    assert client.post(f"/api/batches/{bid}/start").status_code == 200
    final = _wait_complete(client, bid)
    assert [p["status"] for p in final["photos"]] == ["done", "done"]
    base = f"/api/batches/{bid}/photos/{final['photos'][0]['photo_id']}/measures"
    assert client.get(f"{base}/1/crop").headers["content-type"] == "image/png"
    assert client.get(f"{base}/99999/crop").status_code == 404


def test_events_stream_reports_completion(tmp_path):
    from tests.conftest import draw_page
    client = _client(tmp_path)
    bid = client.post("/api/batches", json={}).json()["batch_id"]
    data = _png_bytes(draw_page)
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", data, "image/png"))])
    client.post(f"/api/batches/{bid}/start")

    lines = []
    with client.stream("GET", f"/api/batches/{bid}/events") as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            lines.append(line)
            if '"status": "complete"' in line or '"status":"complete"' in line:
                break
    body = "\n".join(lines)
    assert "snapshot" in body
    assert "complete" in body


def test_events_stream_ends_for_already_complete_batch(tmp_path):
    from tests.conftest import draw_page
    client = _client(tmp_path)
    bid = client.post("/api/batches", json={}).json()["batch_id"]
    data = _png_bytes(draw_page)
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", data, "image/png"))])
    client.post(f"/api/batches/{bid}/start")
    _wait_complete(client, bid)  # batch fully done BEFORE we subscribe

    lines = []
    with client.stream("GET", f"/api/batches/{bid}/events") as r:
        assert r.status_code == 200
        for line in r.iter_lines():   # MUST terminate (would hang forever without the fix)
            lines.append(line)
    body = "\n".join(lines)
    assert "snapshot" in body
    assert "complete" in body


def test_assets_merge_and_download(tmp_path):
    from tests.conftest import draw_page
    client = _client(tmp_path)
    bid = client.post("/api/batches", json={}).json()["batch_id"]
    data = _png_bytes(draw_page)
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", data, "image/png")),
                       ("files", ("p2.png", data, "image/png"))])
    client.post(f"/api/batches/{bid}/start")
    final = _wait_complete(client, bid)
    pid = final["photos"][0]["photo_id"]

    xml = client.get(f"/api/batches/{bid}/photos/{pid}/musicxml")
    assert xml.status_code == 200 and b"score-partwise" in xml.content

    svgs = client.get(f"/api/batches/{bid}/photos/{pid}/preview").json()["svgs"]
    assert svgs and "<svg" in svgs[0]

    midi = client.get(f"/api/batches/{bid}/photos/{pid}/midi")
    assert midi.status_code == 200 and midi.content[:4] == b"MThd"

    merged = client.post(f"/api/batches/{bid}/merge")
    assert merged.status_code == 200 and merged.json()["svg_count"] >= 1
    mx = client.get(f"/api/batches/{bid}/merged/musicxml")
    assert b"score-partwise" in mx.content


def test_retry_reprocesses_and_recomputes_complete(tmp_path):
    from tests.conftest import draw_page
    client = _client(tmp_path)
    bid = client.post("/api/batches", json={}).json()["batch_id"]
    data = _png_bytes(draw_page)
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", data, "image/png"))])
    client.post(f"/api/batches/{bid}/start")
    _wait_complete(client, bid)

    pid = client.get(f"/api/batches/{bid}").json()["photos"][0]["photo_id"]
    r = client.post(f"/api/batches/{bid}/photos/{pid}/retry")
    assert r.status_code == 200 and r.json()["status"] == "processing"

    final = _wait_complete(client, bid)   # recomputed back to complete after retry
    assert final["photos"][0]["status"] == "done"


def test_root_serves_spa_when_built(tmp_path, monkeypatch):
    # simulate a built frontend
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>spa</title>")
    monkeypatch.setenv("SCOREOCR_FRONTEND_DIST", str(dist))

    app = create_app(tmp_path / "jobs", build_interpreter=StubInterpreter)
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200 and "spa" in r.text


def test_app_from_env_reads_jobs_root(tmp_path, monkeypatch):
    """`serve --reload` re-imports the app, so env has to carry the jobs root."""
    monkeypatch.setenv("SCOREOCR_JOBS_ROOT", str(tmp_path / "elsewhere"))
    client = TestClient(app_from_env())
    bid = client.post("/api/batches",
                      json={"self_check": False, "meta": {}}).json()["batch_id"]
    assert (tmp_path / "elsewhere" / bid).is_dir()


def test_create_batch_persists_the_chosen_model(tmp_path):
    client = _client(tmp_path)
    bid = client.post("/api/batches",
                      json={"model": "openai/gpt-5.1"}).json()["batch_id"]

    assert client.get(f"/api/batches/{bid}").json()["model"] == "openai/gpt-5.1"
    on_disk = _json_mod.loads(
        (tmp_path / "jobs" / bid / "batch.json").read_text())
    assert on_disk["model"] == "openai/gpt-5.1"


def test_create_batch_without_a_model_leaves_it_unset(tmp_path):
    """An absent model must fall through to the server's own default chain,
    not be pinned to whatever the registry default happens to be today."""
    client = _client(tmp_path)
    bid = client.post("/api/batches", json={}).json()["batch_id"]

    assert client.get(f"/api/batches/{bid}").json()["model"] is None


def test_create_batch_rejects_a_model_outside_the_curated_list(tmp_path):
    """A bad id is a 404 at the first inference call. Catch it before upload."""
    client = _client(tmp_path)
    resp = client.post("/api/batches", json={"model": "google/gemini-3-pro"})

    assert resp.status_code == 400
    assert "google/gemini-3-pro" in resp.json()["detail"]
    assert DEFAULT_MODEL in resp.json()["detail"], "the error should name valid ids"
    assert not list((tmp_path / "jobs").glob("batch-*")), "nothing was created"


def test_the_batchs_model_reaches_the_interpreter_factory(tmp_path):
    from tests.conftest import draw_page

    seen = []

    def factory(model):
        seen.append(model)
        return StubInterpreter(model)

    app = create_app(tmp_path / "jobs", build_interpreter=factory)
    client = TestClient(app)

    bid = client.post("/api/batches",
                      json={"model": "openai/gpt-5.1"}).json()["batch_id"]
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", _png_bytes(draw_page), "image/png"))])
    client.post(f"/api/batches/{bid}/start")
    _wait_complete(client, bid)

    assert seen == ["openai/gpt-5.1"]


def test_no_model_on_the_batch_leaves_the_factorys_default_in_place(tmp_path):
    """None must mean "you decide" so --model and SCOREOCR_MODEL still work."""
    from tests.conftest import draw_page

    seen = []

    def factory(model):
        seen.append(model)
        return StubInterpreter(model)

    app = create_app(tmp_path / "jobs", build_interpreter=factory)
    client = TestClient(app)

    bid = client.post("/api/batches", json={}).json()["batch_id"]
    client.post(f"/api/batches/{bid}/photos",
                files=[("files", ("p1.png", _png_bytes(draw_page), "image/png"))])
    client.post(f"/api/batches/{bid}/start")
    _wait_complete(client, bid)

    assert seen == [None]


def test_retry_rebuilds_the_interpreter_with_the_batchs_model(tmp_path):
    from tests.conftest import draw_page

    seen = []

    def factory(model):
        seen.append(model)
        return StubInterpreter(model)

    app = create_app(tmp_path / "jobs", build_interpreter=factory)
    client = TestClient(app)

    bid = client.post("/api/batches",
                      json={"model": "openai/gpt-5.1"}).json()["batch_id"]
    pid = client.post(
        f"/api/batches/{bid}/photos",
        files=[("files", ("p1.png", _png_bytes(draw_page), "image/png"))],
    ).json()["photos"][0]["photo_id"]
    client.post(f"/api/batches/{bid}/start")
    _wait_complete(client, bid)

    client.post(f"/api/batches/{bid}/photos/{pid}/retry")
    _wait_complete(client, bid)

    assert seen == ["openai/gpt-5.1", "openai/gpt-5.1"]


@pytest.fixture
def stub_prices(monkeypatch):
    """Replace the module attribute, not an imported name — app.py calls
    `catalog.cached_prices()` through the module so this reaches it."""
    def install(prices, error=None):
        monkeypatch.setattr(catalog, "cached_prices",
                            lambda *a, **kw: (prices, error))

    return install


def test_models_endpoint_reports_prices_per_million_tokens(tmp_path, stub_prices):
    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0)})
    body = _client(tmp_path).get("/api/models").json()

    assert body["default"] == DEFAULT_MODEL
    assert body["prices_available"] is True
    assert body["price_error"] is None

    row = next(m for m in body["models"] if m["id"] == DEFAULT_MODEL)
    assert row == {"id": DEFAULT_MODEL, "label": "Gemini 3.1 Pro",
                   "tier": "Frontier", "verified": True,
                   "input_per_mtok": 2.0, "output_per_mtok": 12.0}


def test_models_endpoint_drops_curated_ids_the_catalogue_did_not_price(
        tmp_path, stub_prices):
    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0)})
    body = _client(tmp_path).get("/api/models").json()

    assert [m["id"] for m in body["models"]] == [DEFAULT_MODEL]


def test_models_endpoint_still_lists_everything_when_the_fetch_failed(
        tmp_path, stub_prices):
    """Prices are unavailable, but the ids are known statically and conversion
    still works, so the dropdown must still be usable."""
    stub_prices({}, error="could not reach OpenRouter's model catalogue: boom")
    body = _client(tmp_path).get("/api/models").json()

    assert body["prices_available"] is False
    assert "boom" in body["price_error"]
    assert len(body["models"]) == len(catalog.CURATED)
    assert all(m["input_per_mtok"] is None for m in body["models"])
    assert all(m["output_per_mtok"] is None for m in body["models"])


def test_models_endpoint_preserves_the_curated_order(tmp_path, stub_prices):
    stub_prices({}, error="offline")
    body = _client(tmp_path).get("/api/models").json()

    assert [m["id"] for m in body["models"]] == [m.id for m in catalog.CURATED]


def test_models_endpoint_reports_the_resolved_provider(tmp_path, monkeypatch,
                                                       stub_prices):
    stub_prices({})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    app = create_app(tmp_path / "jobs", build_interpreter=StubInterpreter,
                     provider="anthropic")
    body = TestClient(app).get("/api/models").json()

    assert body["provider"] == "anthropic"


def test_models_endpoint_needs_no_api_key(tmp_path, monkeypatch, stub_prices):
    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0)})
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    resp = _client(tmp_path).get("/api/models")
    assert resp.status_code == 200
    assert resp.json()["provider"] == "openrouter"


def test_models_endpoint_default_honours_scoreocr_model(
        tmp_path, monkeypatch, stub_prices):
    """`serve --model X` exports SCOREOCR_MODEL; an untouched dropdown must
    preselect it too, or the flag would be silently overridden for every
    batch created through the UI."""
    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0),
                 "openai/gpt-5.1": catalog.Price(1.0, 3.0)})
    monkeypatch.setenv("SCOREOCR_MODEL", "openai/gpt-5.1")

    body = _client(tmp_path).get("/api/models").json()
    assert body["default"] == "openai/gpt-5.1"


def test_models_endpoint_default_falls_back_when_scoreocr_model_is_not_offered(
        tmp_path, monkeypatch, stub_prices):
    """SCOREOCR_MODEL naming a model the filter dropped (or that isn't
    curated at all) must not be preselected -- the Select couldn't resolve
    its own value, and submitting it untouched would 404."""
    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0)})
    monkeypatch.setenv("SCOREOCR_MODEL", "openai/gpt-5.1")

    body = _client(tmp_path).get("/api/models").json()
    assert body["default"] != "openai/gpt-5.1"
    assert body["default"] == DEFAULT_MODEL


def test_models_endpoint_default_is_always_an_offered_model(
        tmp_path, monkeypatch, stub_prices):
    monkeypatch.delenv("SCOREOCR_MODEL", raising=False)

    stub_prices({DEFAULT_MODEL: catalog.Price(2.0, 12.0)})
    body = _client(tmp_path).get("/api/models").json()
    offered = {m["id"] for m in body["models"]}
    assert body["models"]
    assert body["default"] in offered

    stub_prices({}, error="could not reach OpenRouter's model catalogue: boom")
    body = _client(tmp_path).get("/api/models").json()
    offered = {m["id"] for m in body["models"]}
    assert body["models"]
    assert body["default"] in offered

    # A successful fetch that prices everything except DEFAULT_MODEL itself:
    # the filter drops DEFAULT_MODEL from `models`, so naming it as `default`
    # regardless -- as the unconditional pre-fix code did -- would leave the
    # dropdown unable to resolve its own preselected value.
    stub_prices({"openai/gpt-5.1": catalog.Price(1.0, 3.0)})
    body = _client(tmp_path).get("/api/models").json()
    offered = {m["id"] for m in body["models"]}
    assert body["models"]
    assert DEFAULT_MODEL not in offered, "premise: the filter drops it here"
    assert body["default"] in offered
