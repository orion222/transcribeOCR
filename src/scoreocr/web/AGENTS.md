<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# web

## Purpose

The FastAPI app behind `score-transcribe serve`. Adds a *batch* concept on top of
the single-job pipeline: a batch holds many photos, each of which gets its own
`Workspace` and its own `run_pipeline` call, processed sequentially on a daemon
thread while the browser watches per-photo progress over SSE. Also serves the
built SPA from the same process, and merges finished pages into one score.

## Key Files

| File | Description |
|------|-------------|
| `app.py` | `create_app(jobs_root, build_interpreter)` — every `/api/...` route, plus the static-SPA mount. `app_from_env()` is the factory `serve --reload` imports by string. |
| `batch.py` | `BatchStore` and the `BatchManifest` / `PhotoRef` models. Owns `batch.json`, per-photo workspaces under `photos/<job-id>/`, and the `merged/` dir. |
| `runner.py` | `run_batch` (the thread body) and `process_photo` — drives `run_pipeline` and translates `ProgressEvent`s into manifest updates + SSE publishes. |
| `broker.py` | `EventBroker` — per-batch `asyncio.Queue` fan-out, published to from worker threads via `loop.call_soon_threadsafe`. |
| `merge.py` | `merge_batch` — concatenates every `done` photo's measure IR into one renumbered score plus previews. |
| `audio.py` | `musicxml_to_midi` — Verovio's MIDI export, base64-decoded. |
| `__init__.py` | Empty. |

## API Surface

| Route | Purpose |
|-------|---------|
| `POST /api/batches` | Create a batch; optional `self_check` and `meta` overrides |
| `POST /api/batches/{bid}/photos` | Multipart upload; one `PhotoRef` + `Workspace` per file |
| `POST /api/batches/{bid}/start` | Spawn the daemon runner thread |
| `GET /api/batches/{bid}` | Manifest snapshot |
| `GET /api/batches/{bid}/events` | SSE: one `snapshot` event, then `message` events until complete |
| `GET .../photos/{pid}/musicxml` \| `/preview` \| `/midi` | Per-photo artifacts |
| `POST .../photos/{pid}/retry` | Re-run one photo, reopening a completed batch |
| `POST /api/batches/{bid}/merge`, `GET .../merged/{musicxml,preview,midi}` | Batch merge and its artifacts |
| `GET /` and `GET /{path:path}` | SPA index + catch-all (mounted only when `frontend/dist/index.html` exists) |

## For AI Agents

### Working In This Directory

- **All manifest writes go through `BatchStore.update(bid, mutate)`.** It holds an
  `RLock` around load → mutate → save so the runner thread and a concurrent retry
  thread can't lose each other's status updates. Readers use `load()` lock-free
  because `save()` is atomic (tmp file + `os.replace`). A bare `load()` /
  mutate / `save()` at a call site is a lost-update bug.
- **The broker's event loop is bound lazily**, inside the SSE `events` handler
  (`broker.bind_loop(asyncio.get_running_loop())`), not in a startup hook. That is
  what makes it work under Starlette's `TestClient` without a context manager. A
  `publish()` before any bind is a silent no-op by design.
- **Progress persists on stage transitions only, but publishes every tick.**
  Per-measure interpret progress would otherwise hammer the disk. Both paths emit
  the same `_photo_event` shape.
- **One photo's failure never aborts the batch.** `run_batch` catches around
  `process_photo` and marks that photo `failed:runner`; `run_pipeline` already
  catches inside. The batch always reaches `status: "complete"`.
- **Retry reopens a completed batch**, sets the photo back to `queued`, publishes
  `processing`, and recomputes `complete` once every photo is terminal again. It
  builds a *fresh* interpreter — don't share the runner's.
- **The SPA mount is conditional and order-sensitive.** `GET /{path:path}` is a
  catch-all registered last; it 404s `api/`-prefixed paths explicitly so real API
  404s don't fall through to `index.html`. `SCOREOCR_FRONTEND_DIST` overrides the
  dist location (the test uses a fake dist so it runs without `npm run build`).
  When `frontend/dist` doesn't exist, `/` simply 404s and the API still works.
- **`serve --reload` needs config as environment, not arguments** — the app is
  re-imported in a child process on every edit. `SCOREOCR_JOBS_ROOT` carries the
  jobs root; provider/model ride `SCOREOCR_PROVIDER`/`SCOREOCR_MODEL`, which
  `build_interpreter` reads anyway. Reload watches `src/scoreocr/` only, not the
  cwd (which contains `data/jobs`, i.e. every file a running job writes). **A
  reload kills in-flight transcriptions** — daemon-thread batches are left at
  `processing` forever; discard that job directory.
- **`merge.py` renumbers measures from 1 across the whole batch**, tracking which
  were system starts and which were page starts so `to_musicxml` can re-emit the
  breaks. It raises `ValueError` (→ HTTP 400) when nothing is mergeable.
- Interpreter construction is injected (`build_interpreter=`) so tests can pass
  `StubInterpreter` and no route ever needs an API key.

### Testing Requirements

- `tests/test_web_api.py` — `TestClient` over `create_app(..., build_interpreter=StubInterpreter)`.
  Covers create/upload/start/snapshot, both SSE paths (live and already-complete),
  asset download + merge, retry recomputing `complete`, the SPA fallback via
  `SCOREOCR_FRONTEND_DIST`, and `app_from_env`.
- In the same `tests/` directory, `test_batch.py`, `test_runner.py`,
  `test_broker.py`, `test_merge.py`, and `test_audio.py` cover the modules
  individually. `test_runner.py` specifically
  asserts failure isolation, including an unexpected exception via monkeypatch.
- Async tests poll the snapshot endpoint with a deadline (`_wait_complete`) rather
  than sleeping a fixed interval — background threads make timing nondeterministic.

### Common Patterns

- Mutations are little named closures passed to `store.update` (`_start`, `_tick`,
  `_final`, `_reopen`, `_finalize`), which keeps the critical section obvious.
- `_require(store, bid)` and `_photo_ref(bid, pid)` translate missing ids into
  `HTTPException(404)`; routes never touch `FileNotFoundError` or `StopIteration`.
- `PhotoRef.status` mirrors `PipelineResult.status` verbatim — `"done"` or
  `"failed:<stage>"` — so the frontend's `status.startsWith("failed:")` check
  works uniformly.

## Dependencies

### Internal

- `scoreocr.pipeline` — `run_pipeline`, `ProgressEvent`
- `scoreocr.workspace`, `scoreocr.models` — per-photo jobs, `ScoreMeta` overrides
- `scoreocr.stages.{assemble,render,serialize}` — via `merge.py`
- `scoreocr.verovio_util` — via `audio.py`
- `scoreocr.cli.build_interpreter` — the default factory, imported lazily

### External

`fastapi`, `uvicorn` (started by the CLI), `python-multipart` (uploads),
`pydantic`. Standard library `threading` + `asyncio` for the worker/broker seam.

<!-- MANUAL: -->
