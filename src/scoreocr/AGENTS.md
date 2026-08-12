<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# scoreocr

## Purpose

The transcription package. Owns the data model shared by every stage
(`models.py`), the on-disk job layout (`workspace.py`), the stage sequencer
(`pipeline.py`), and the CLI that wires a provider to a pipeline run
(`cli.py`). The stages themselves, the two inference adapters, and the web app
live in the subpackages.

## Key Files

| File | Description |
|------|-------------|
| `models.py` | Every Pydantic model plus `DIVISIONS = 24` and `measure_total()`. The IR (`Pitch`/`Event`/`Direction`/`MeasureIR`), score metadata (`ScoreMeta`), detected geometry (`StaffBox`/`SystemBox`/`PageGeometry`), and job state (`PageEntry`/`JobState`). |
| `workspace.py` | `Workspace` — the only thing that knows the job directory layout. Creates job ids (`YYYYmmdd-HHMMSS-<hex4>`), loads/saves `job.json`, and hands out every path (`source_path`, `geometry_path`, `crops_dir`, `measure_ir_path`, `page_output_dir`, …). |
| `pipeline.py` | `run_pipeline()` — runs the stages in order, emits `ProgressEvent`s, and on any exception records `status: "failed:<stage>"` + `error` into `job.json` and returns rather than propagating. |
| `cli.py` | `score-transcribe` argparse entry point (`run`, `serve`) and `build_interpreter()`, which resolves provider/model precedence and constructs the `Interpreter`. |
| `verovio_util.py` | `new_toolkit()` — the *only* way to construct a Verovio toolkit in this codebase. |
| `__init__.py` | Empty; the package exports nothing at top level. |

## Subdirectories

| Directory | Purpose |
|-----------|---------|
| `claude/` | The vision `Interpreter`, prompts, tools, and structured-output schema munging (see `claude/AGENTS.md`) |
| `openrouter/` | An Anthropic-shaped client backed by OpenRouter's chat API (see `openrouter/AGENTS.md`) |
| `stages/` | The eight pipeline stages plus MusicXML serialization (see `stages/AGENTS.md`) |
| `web/` | FastAPI app, batch store, SSE broker, background runner (see `web/AGENTS.md`) |

## For AI Agents

### Working In This Directory

- **Never build a Verovio toolkit directly.** Always
  `from scoreocr.verovio_util import new_toolkit`. `verovio.setDefaultResourcePath()`
  runs at import time and only applies to toolkits built on the *importing*
  thread; one built on a worker thread (the batch runner, a FastAPI threadpool
  route) silently loses its fonts. `new_toolkit()` sets the resource path
  explicitly every time.
- **Path construction goes through `Workspace`.** Its helpers `mkdir(parents=True)`
  as a side effect, so callers never create directories themselves. Adding a new
  artifact means adding a method here, not joining paths at the call site.
- **`run_pipeline` swallows exceptions by design** so the caller (CLI or web
  runner) sees a `PipelineResult` instead of a traceback, and `job.json` records
  which stage died. Don't "fix" this into a raise; the stage-attributed status is
  what makes a failed run diagnosable.
- **Provider precedence is flags > env > default**, and is asserted by tests in
  `tests/test_cli.py`. `load_dotenv()` never overrides a real environment
  variable, which is what makes the ordering hold. The OpenRouter→Anthropic
  fallback fires *only* when openrouter was the default rather than an explicit
  `--provider` choice.
- **A `vendor/model` id is OpenRouter-namespaced** and meaningless to the
  Anthropic API. `cli.py` raises on it under `--provider anthropic` and drops it
  when falling back. Preserve that rather than silently rewriting a model the
  user named.

### Testing Requirements

`pytest` from the repo root. Most tests build a real `Workspace` under `tmp_path`
and drive it with the synthetic-page fixtures from `tests/conftest.py` plus a
`StubInterpreter`, so they exercise the genuine file layout without any network
call. A change to `Workspace`'s layout will surface as failures across many test
modules at once — that is intended.

### Common Patterns

- Optional/heavy imports are deferred into function bodies: `dotenv` and
  `anthropic` in `cli.py`, `uvicorn` in `_serve`, `cairosvg` in the self-check
  stage. Keeps the CLI importable and fast without cairo or an Anthropic install.
- `JobState.status` is a plain string that advances through
  `created → ingested → geometry → cropped → interpreted → assembled → rendered
  → selfchecked → done`, or `failed:<stage>`. It is the stage's own last act to
  set it.
- Token usage accumulates onto `JobState.input_tokens` / `output_tokens` as
  stages go; every interpreter method returns `(result, usage_dict)`.

## Dependencies

### Internal

- `stages/` and `web/` both consume `models`, `workspace`, and `pipeline`
- `cli` constructs from `claude/` and `openrouter/` but knows nothing of either's
  internals beyond the `Interpreter` constructor

### External

`pydantic`, `verovio` (via `verovio_util`), `python-dotenv` and `argparse` (CLI),
`uvicorn` (serve only).

<!-- MANUAL: -->
