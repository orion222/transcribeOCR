<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# tests

## Purpose

The pytest suite for the Python side. **Fully offline** — no test makes a network
call or needs an API key. Model interaction is faked at two levels: a
`StubInterpreter` that returns canned IR (for anything downstream of the vision
step) and a scripted `FakeClient` / `httpx.MockTransport` (for the interpreter
and OpenRouter adapter themselves).

## Key Files

| File | Description |
|------|-------------|
| `conftest.py` | `draw_page()` and the three synthetic-page fixtures. The only shared fixture module. |
| `test_cli.py` | Provider/model resolution, the `.env` fallback ladder, end-to-end `run`. **Also defines the canonical `StubInterpreter`**, imported by several other modules. |
| `test_openrouter.py` | ~600 lines; the adapter's full contract — request mapping, strict schemas, tool-result splitting, response parsing, reasoning round-trip, retries. |
| `test_interpreter.py` | The tool loop against a `FakeClient`: direct answer, tool-then-answer, thinking-block echo, budget cap, schema safety. |
| `test_geometry.py` | Staff/barline detection, including the bracket and stacked-stem phantom-line cases. |
| `test_web_api.py` | `TestClient` over the FastAPI app: routes, both SSE paths, retry, SPA fallback. |
| `test_ingest.py`, `test_crop.py`, `test_interpret_stage.py`, `test_interpret_progress.py`, `test_assemble.py`, `test_serialize.py`, `test_validate.py`, `test_render.py`, `test_selfcheck.py` | One module per pipeline stage. |
| `test_batch.py`, `test_runner.py`, `test_broker.py`, `test_merge.py`, `test_audio.py` | One module per `web/` component. |
| `test_models.py`, `test_workspace.py`, `test_pipeline.py`, `test_tools.py` | The shared core. |

## For AI Agents

### Working In This Directory

- **`conftest.py` draws real sheet music, badly, on purpose.** `draw_page()`
  renders a 1200×800 grand-staff page — 2 systems × 4 measures, staff lines at
  12 px spacing — with two optional hazards:
  - `inter_staff_brackets=True` — short segments in the treble/bass gap, one per
    measure, all on the same row. No single one is staff-line-long; together they
    ink half the page width.
  - `stacked_stems=True` — a treble stem over a bass stem sharing an x, which with
    the staff lines inks more than `BARLINE_FRACTION` of the band.

  These two fixtures **are** the regression test for the continuous-run detection
  in `src/scoreocr/stages/geometry.py`. A geometry change that passes
  `synthetic_page` but not the other two has reintroduced the phantom-line bug.
  Keep the geometry constants here in sync with what the detector expects.
- **There is no `tests/__init__.py`**, yet modules do `from tests.test_cli import
  StubInterpreter` (a Python 3 namespace package, resolved via the repo root on
  `sys.path`). So test modules are importable helpers: `StubInterpreter` lives in
  `test_cli.py` and is reused by `test_web_api.py`, `test_audio.py`, and
  `test_interpret_progress.py`. Moving or renaming it breaks those imports.
  `test_interpret_stage.py` defines its own, factory-driven `StubInterpreter`
  deliberately — it needs per-measure control to assert bounce-back.
- **Prefer a real `Workspace` under `tmp_path` over mocking the filesystem.** The
  on-disk layout is the actual contract between stages; faking it away would test
  nothing. Nearly every module does `Workspace.create(tmp_path / "jobs")`.
- **Don't sleep on background work — poll with a deadline.** See
  `_wait_complete()` in `test_web_api.py`; batches run on daemon threads and fixed
  sleeps are flaky.
- Self-check tests load native cairo. On stock macOS:
  `brew install cairo && export DYLD_LIBRARY_PATH=/opt/homebrew/lib`.
- Real API keys must never be required. If a change makes a test need one, the
  seam is in the wrong place — inject a stub interpreter or an `httpx` transport
  instead.

### Testing Requirements

```bash
pytest                      # testpaths = ["tests"] per pyproject.toml
pytest tests/test_geometry.py -x
ruff check
```

### Common Patterns

- Module-per-unit naming mirrors the source tree: `test_<module>.py`.
- Response fixtures are built by small private factories (`_text_response`,
  `_tool_response`, `_completion`, `_anthropic_kwargs`) so each test states only
  what it varies.
- `monkeypatch.setattr(cli, "build_interpreter", ...)` is the standard way to keep
  a CLI test offline.
- `pytest.mark.parametrize` for table-driven mapping tests (schema-name
  sanitisation, tool-choice translation).

## Dependencies

### Internal

Imports the `scoreocr` package as installed (`pip install -e ".[dev]"`), plus
`tests.conftest` and `tests.test_cli` as helper modules.

### External

`pytest`, `PIL` (fixture drawing), `fastapi.testclient` + `httpx` (web and
adapter tests), `music21` (dev extra).

<!-- MANUAL: -->
