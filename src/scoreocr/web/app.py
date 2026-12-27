import asyncio
import json as _json
import os
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from scoreocr.web.audio import musicxml_to_midi
from scoreocr.web.batch import BatchStore
from scoreocr.web.broker import EventBroker
from scoreocr.web.merge import merge_batch
from scoreocr.web.runner import run_batch


class CreateBatchBody(BaseModel):
    self_check: bool = False
    meta: dict = {}
    model: str | None = None


def _default_build_interpreter(model: str | None = None):
    from scoreocr.cli import build_interpreter
    return build_interpreter(model=model)


def app_from_env() -> FastAPI:
    """Build the app from the environment alone, for `serve --reload`.

    Reloading re-imports the app in a fresh child process on every edit, so
    uvicorn needs an import string rather than the instance the CLI builds —
    which means the CLI's arguments have to reach the child as environment
    instead. `SCOREOCR_JOBS_ROOT` carries the jobs root; `SCOREOCR_PROVIDER` /
    `SCOREOCR_MODEL` carry the provider and the server-level default model,
    which a batch's own `model` overrides when it has one.
    """
    return create_app(Path(os.environ.get("SCOREOCR_JOBS_ROOT", "data/jobs")))


def create_app(jobs_root: Path, build_interpreter=_default_build_interpreter,
               provider: str | None = None) -> FastAPI:
    app = FastAPI(title="scoreocr")
    store = BatchStore(Path(jobs_root))
    broker = EventBroker()
    app.state.store = store
    app.state.broker = broker
    # NOTE: the broker's event loop is bound lazily in the SSE events handler
    # (Task 9), so it works under Starlette's TestClient without a context
    # manager and avoids the deprecated on_event("startup") hook.

    @app.post("/api/batches")
    def create_batch(body: CreateBatchBody):
        from scoreocr.catalog import CURATED_IDS

        if body.model is not None and body.model not in CURATED_IDS:
            # Model ids must match OpenRouter's catalogue exactly; a near-miss
            # is a 404 at the first inference call, well after the user has
            # uploaded pages and started waiting.
            raise HTTPException(
                status_code=400,
                detail=(f"unknown model {body.model!r}; expected one of "
                        + ", ".join(sorted(CURATED_IDS))),
            )
        meta = {k: v for k, v in body.meta.items() if v not in (None, "")}
        m = store.create(self_check=body.self_check, meta_overrides=meta,
                         model=body.model)
        return {"batch_id": m.batch_id}

    @app.get("/api/models")
    def models():
        # Imported here rather than at module scope: scoreocr.web must not pull
        # in scoreocr.cli on import, same reason _default_build_interpreter
        # defers its own import.
        from scoreocr import catalog
        from scoreocr.cli import resolve_provider

        prices, error = catalog.cached_prices()
        try:
            resolved = resolve_provider(provider)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))

        # A curated id the catalogue did not price is dropped -- a wrong id is a
        # 404 at the first inference call, so a model we cannot price is one we
        # must not offer. When the whole fetch failed, nothing is priced and
        # that rule would empty the list, so the full list goes out with null
        # prices instead and the UI shows dashes.
        rows = [_model_row(m, prices.get(m.id)) for m in catalog.CURATED
                if error is not None or m.id in prices]

        # A batch that names no model falls back to SCOREOCR_MODEL, so the
        # dropdown must start there too or `serve --model X` would be silently
        # overridden by whatever the dropdown preselected. Guarded against ids
        # the filter above dropped: preselecting a model absent from `models`
        # leaves the Select unable to resolve its own value, and submitting it
        # would 404 at the first inference call.
        offered = {r["id"] for r in rows}
        env_default = os.environ.get("SCOREOCR_MODEL")
        if env_default in offered:
            default = env_default
        elif catalog.DEFAULT_MODEL in offered:
            default = catalog.DEFAULT_MODEL
        else:
            # The filter dropped DEFAULT_MODEL too (only possible when prices
            # are available and the catalogue didn't price it): fall back to
            # whatever the list does offer, curated order, or nothing at all.
            default = rows[0]["id"] if rows else None

        return {
            "provider": resolved,
            "default": default,
            "prices_available": error is None,
            "price_error": error,
            "models": rows,
        }

    @app.post("/api/batches/{bid}/photos")
    async def add_photos(bid: str, files: list[UploadFile]):
        _require(store, bid)
        refs = []
        for f in files:
            suffix = Path(f.filename or "upload.png").suffix.lower() or ".png"
            data = await f.read()
            refs.append(store.add_photo(bid, f.filename or "upload.png", data, suffix))
        return {"photos": [r.model_dump() for r in refs]}

    @app.post("/api/batches/{bid}/start")
    def start(bid: str):
        _require(store, bid)
        thread = threading.Thread(
            target=run_batch, args=(store, broker, bid, build_interpreter),
            daemon=True,
        )
        thread.start()
        return {"status": "processing"}

    @app.get("/api/batches/{bid}")
    def snapshot(bid: str):
        return JSONResponse(_require(store, bid).model_dump())

    @app.get("/api/batches/{bid}/events")
    async def events(bid: str, request: Request):
        # Bind the broker to the loop actually serving requests. Idempotent
        # (same loop under uvicorn/TestClient); guarantees worker-thread
        # publishes reach subscribers without a startup hook.
        broker.bind_loop(asyncio.get_running_loop())
        manifest = _require(store, bid)
        queue = broker.subscribe(bid)

        async def gen():
            try:
                yield f"event: snapshot\ndata: {manifest.model_dump_json()}\n\n"
                if manifest.status == "complete":
                    return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    yield f"event: message\ndata: {_json.dumps(event)}\n\n"
                    if event.get("type") == "batch" and event.get("status") == "complete":
                        break
            finally:
                broker.unsubscribe(bid, queue)

        return StreamingResponse(gen(), media_type="text/event-stream")

    def _photo_ref(bid: str, pid: str):
        manifest = _require(store, bid)
        try:
            return manifest, next(p for p in manifest.photos if p.photo_id == pid)
        except StopIteration:
            raise HTTPException(status_code=404, detail=f"unknown photo {pid}")

    @app.get("/api/batches/{bid}/photos/{pid}/musicxml")
    def photo_musicxml(bid: str, pid: str):
        _, ref = _photo_ref(bid, pid)
        path = store.workspace(bid, ref.job_id).output_dir / "score.musicxml"
        if not path.exists():
            raise HTTPException(status_code=404, detail="not transcribed yet")
        return FileResponse(path, media_type="application/vnd.recordare.musicxml+xml",
                            filename=f"{ref.source_name}.musicxml")

    @app.get("/api/batches/{bid}/photos/{pid}/measures/{number}/crop")
    def measure_crop(bid: str, pid: str, number: int):
        _, ref = _photo_ref(bid, pid)
        ws = store.workspace(bid, ref.job_id)
        try:
            page = ws.page_for_measure(number)
        except (KeyError, FileNotFoundError):
            raise HTTPException(404, "Unknown measure") from None
        path = ws.crops_dir(page) / "measures" / f"m{number:03d}.png"
        if not path.is_file():
            raise HTTPException(404, "Measure image unavailable")
        return FileResponse(path, media_type="image/png")

    @app.get("/api/batches/{bid}/photos/{pid}/preview")
    def photo_preview(bid: str, pid: str):
        _, ref = _photo_ref(bid, pid)
        preview = store.workspace(bid, ref.job_id).output_dir / "preview"
        svgs = [p.read_text() for p in sorted(preview.glob("*.svg"))]
        return {"svgs": svgs}

    @app.get("/api/batches/{bid}/photos/{pid}/midi")
    def photo_midi(bid: str, pid: str):
        _, ref = _photo_ref(bid, pid)
        path = store.workspace(bid, ref.job_id).output_dir / "score.musicxml"
        if not path.exists():
            raise HTTPException(status_code=404, detail="not transcribed yet")
        return Response(musicxml_to_midi(path.read_text()), media_type="audio/midi")

    @app.post("/api/batches/{bid}/photos/{pid}/retry")
    def retry_photo(bid: str, pid: str):
        _photo_ref(bid, pid)

        # A retry may follow a completed run; reopen the batch and requeue the
        # photo so clients see reprocessing in progress. Recompute to
        # "complete" once every photo is terminal again.
        def _reopen(m):
            m.status = "processing"
            pref = next(p for p in m.photos if p.photo_id == pid)
            pref.status = "queued"
            pref.error = None

        store.update(bid, _reopen)
        broker.publish(bid, {"type": "batch", "status": "processing"})

        def _work():
            from scoreocr.web.runner import process_photo
            interpreter = build_interpreter(store.load(bid).model)
            process_photo(store, broker, bid, pid, interpreter)

            def _finalize(m):
                if all(p.status == "done" or p.status.startswith("failed:")
                       for p in m.photos):
                    m.status = "complete"

            updated = store.update(bid, _finalize)
            if updated.status == "complete":
                broker.publish(bid, {"type": "batch", "status": "complete"})

        threading.Thread(target=_work, daemon=True).start()
        return {"status": "processing"}

    @app.post("/api/batches/{bid}/merge")
    def merge(bid: str):
        _require(store, bid)
        try:
            merge_batch(store, bid)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        svgs = list((store.merged_dir(bid) / "preview").glob("*.svg"))
        return {"musicxml_url": f"/api/batches/{bid}/merged/musicxml",
                "svg_count": len(svgs)}

    @app.get("/api/batches/{bid}/merged/musicxml")
    def merged_musicxml(bid: str):
        path = store.merged_dir(bid) / "score.musicxml"
        if not path.exists():
            raise HTTPException(status_code=404, detail="not merged yet")
        return FileResponse(path, media_type="application/vnd.recordare.musicxml+xml",
                            filename="merged.musicxml")

    @app.get("/api/batches/{bid}/merged/preview")
    def merged_preview(bid: str):
        preview = store.merged_dir(bid) / "preview"
        return {"svgs": [p.read_text() for p in sorted(preview.glob("*.svg"))]}

    @app.get("/api/batches/{bid}/merged/midi")
    def merged_midi(bid: str):
        path = store.merged_dir(bid) / "score.musicxml"
        if not path.exists():
            raise HTTPException(status_code=404, detail="not merged yet")
        return Response(musicxml_to_midi(path.read_text()), media_type="audio/midi")

    dist = Path(os.environ.get("SCOREOCR_FRONTEND_DIST",
                               Path(__file__).resolve().parents[3] / "frontend" / "dist"))
    index = dist / "index.html"
    if index.exists():
        from fastapi.staticfiles import StaticFiles

        assets = dist / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/")
        def _index():
            return FileResponse(index)

        @app.get("/{path:path}")
        def _spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(status_code=404, detail="not found")
            candidate = dist / path
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index)

    return app


def _require(store: BatchStore, bid: str):
    try:
        return store.load(bid)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"unknown batch {bid}")


def _model_row(model, price) -> dict:
    return {
        "id": model.id,
        "label": model.label,
        "tier": model.tier,
        "verified": model.verified,
        "input_per_mtok": price.input_per_mtok if price else None,
        "output_per_mtok": price.output_per_mtok if price else None,
    }
