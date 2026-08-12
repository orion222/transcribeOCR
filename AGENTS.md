<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# scoreocr

## Purpose

Transcribes scanned piano sheet music (PNG/JPG pages or a PDF) into MusicXML
4.0. OpenCV detects staff/system/measure geometry, a vision model reads each
measure into a structured intermediate representation (IR), then deterministic
Python assembles, validates, and renders the score. Ships as a CLI
(`score-transcribe run`) and a FastAPI + React web app (`score-transcribe
serve`) that share the same pipeline.

**All state for a transcription is files on disk.** One job directory per run
(`data/jobs/<job-id>/`), no database. Each stage reads the previous stage's
files and writes its own, advancing `job.json`'s `status`. That property is
load-bearing, not incidental: it is what makes a run inspectable at every step
and a failed stage diagnosable from disk.

## Key Files

| File | Description |
|------|-------------|
| `README.md` | **The authoritative description of the pipeline.** Stage semantics, provider config, output layout, dev workflow. Update it *first* when changing behavior. |
| `pyproject.toml` | Package metadata, dependencies, the `score-transcribe` entry point, and pytest's `testpaths`. |
| `.env.example` | Template for `OPENROUTER_API_KEY` / `ANTHROPIC_API_KEY` and the `SCOREOCR_*` overrides. Copy to `.env` (git-ignored). |
| `.gitignore` | Ignores `data/` (job directories), `.env`, `.omc/`, `frontend/dist`, `frontend/node_modules`. |

## Subdirectories

| Directory | Purpose |
|-----------|---------|
| `src/` | Python package root, src-layout (see `src/AGENTS.md`) |
| `frontend/` | Vite + React + Mantine SPA (see `frontend/AGENTS.md`) |
| `tests/` | pytest suite for the Python side (see `tests/AGENTS.md`) |

Not documented here: `data/` (generated job directories) and `.omc/`
(operational agent state) — both git-ignored.

## For AI Agents

### Working In This Directory

- **README.md is the spec.** Three places restate pipeline behavior: `README.md`
  (authoritative), `frontend/src/pipeline/stages.js` (UI copy, explicitly
  documented as derived), and the `emit(...)` stage strings in
  `src/scoreocr/pipeline.py` (the wire contract). A stage change touches all
  three. Update the README first, then make the others match.
- **Stage id strings are a contract.** `pipeline.py`'s `emit("interpret")`
  values flow through SSE into `frontend/src/state.js` (`STAGE_WEIGHT`,
  `photoLabel`) and `frontend/src/pipeline/stages.js` (`id` fields). Renaming a
  stage silently breaks the progress UI — grep all three before renaming.
- **Fail loudly upstream, tolerantly downstream.** Geometry raises
  `GeometryConfidenceError` rather than feed garbage forward; interpret writes an
  `mNNN.error.json` sidecar and continues so one bad measure never kills a run;
  validate reports `Issue`s without raising. Preserve this asymmetry when adding
  error handling.
- The codebase carries unusually dense *why* comments over hard-won bugs
  (thread-unsafe PIL decode, Verovio resource paths, React Flow pointer events,
  OpenRouter's 200-with-error responses). Treat a comment explaining a
  non-obvious choice as a regression test in prose: don't "clean it up".

### Testing Requirements

```bash
pytest                      # Python suite; fully offline, no API key needed
cd frontend && npm test     # vitest run
```

- The whole suite is offline: the interpreter is exercised with a fake Anthropic
  client, the OpenRouter adapter with `httpx.MockTransport`.
- On stock macOS the cairosvg-dependent self-check tests need
  `export DYLD_LIBRARY_PATH=/opt/homebrew/lib` (and `brew install cairo`).
- Lint: `ruff check`.

### Common Patterns

- Pydantic models are the interchange format between stages; every artifact is
  `model_dump_json()` on the way out and `model_validate_json()` on the way in.
- Stage functions take `(ws: Workspace, ...)`, do their work through `Workspace`
  path helpers, and end by setting `state.status` and saving. No stage takes a
  raw path to write to.
- Optional heavy imports are deferred into function bodies (`cairosvg`,
  `anthropic`, `uvicorn`, `dotenv`) so the CLI starts without them installed.

## Dependencies

### External

- `pydantic` 2 — every model and every on-disk artifact
- `opencv-python-headless`, `pillow`, `pypdfium2` — geometry, cropping, ingest
- `lxml` — MusicXML serialization and validation
- `verovio` — MusicXML → SVG and MIDI
- `cairosvg` — SVG → PNG, self-check only (native cairo)
- `anthropic`, `httpx` — the two inference paths
- `fastapi`, `uvicorn`, `python-multipart` — the web app
- `pytest`, `music21` (dev)

<!-- MANUAL: Any manually added notes below this line are preserved on regeneration -->
