<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# stages

## Purpose

The eight pipeline stages, in order, plus the MusicXML serializer they share.
Each `run_*(ws, ...)` function reads the previous stage's files out of the job
directory, writes its own, and sets `JobState.status`. `pipeline.py` sequences
them; nothing here calls anything downstream of itself except `selfcheck`, which
deliberately re-runs interpret → assemble → render.

## Key Files

| File | Description |
|------|-------------|
| `ingest.py` | `run_ingest` — every input becomes one grayscale PNG at `pages/pNN/source.png`, in reading order. PDFs rasterized at `RASTER_DPI = 300` via pypdfium2; images converted with Pillow. |
| `geometry.py` | `run_geometry` / `detect_page_geometry` — pure OpenCV staff-line and barline detection. Raises `GeometryConfidenceError` on implausible output. |
| `crop.py` | `run_crop` — writes `crops/systems/sNN.png` and `crops/measures/mNNN.png`. `system_crop_box()` and `measure_crop_box()` are shared with interpret, which derives its coordinate translation from them. Both crop to the system's measured content extent, never to a fixed margin. `crop_paths()` re-discovers them. |
| `interpret.py` | `run_interpret` — the vision stage. Score metadata once, then one concurrent `ThreadPoolExecutor` call per measure, plus the duration bounce-back retry. |
| `assemble.py` | `run_assemble` — writes the consolidated `output/score.musicxml` and a standalone `pages/pNN/output/page.musicxml`. `load_measures()` is reused by the web merge. |
| `serialize.py` | `to_musicxml()` — the deterministic IR → MusicXML 4.0 writer. No I/O, no Workspace. |
| `validate.py` | `validate_musicxml()` — returns a list of `Issue`s (never raises): parseability, measure count/numbering, per-voice duration sums, grace-note handling, final barline. |
| `render.py` | `run_render` / `render_file` — Verovio → SVG previews, `breaks: "encoded"` so layout tracks the source. |
| `selfcheck.py` | `run_selfcheck` + `Discrepancy` / `DiscrepancyReport` — render-vs-source comparison and up to 2 rounds of correction. Optional. |
| `__init__.py` | Empty. |

## For AI Agents

### Working In This Directory

**geometry.py — a line has to be *continuous* to be a line.** This is the
subtlest code in the repo and a fixed regression (commit `6a522f5`). Scoring a
row or column by its *total* dark pixels cannot distinguish one long line from
many short collinear ones, and engraved music is full of the latter: a row of
tuplet/pedal brackets between the staves sums to half the page width and passes
for a staff line (leaving a count that isn't a multiple of 5); a treble stem
stacked over a bass stem inks three quarters of a system band and passes for a
barline (splitting one measure in two and shifting every measure number after
it). `_line_mask` therefore *erodes* along the line's own axis, so a surviving
row/column is exactly one that held a run that long.

Two details in there are non-negotiable:
- `borderType=cv2.BORDER_CONSTANT, borderValue=0` — OpenCV erodes against a
  border of max by default, which scores a run reaching the edge as if it
  continued past it. A system band's first and last rows *are* staff lines that
  stems land on, so stem pairs would keep passing for barlines.
- The system's horizontal extent (`left`/`right`) still uses **total ink per
  column**, not erosion — any mark counts there, continuous or not.

Other stage-specific traps:

- **`interpret.py` must eagerly `.load()` every PIL image.** The system crop is
  shared across every `MeasureContext` in a system and consumed concurrently by
  `ThreadPoolExecutor` workers; PIL's lazy first-decode is not thread-safe.
- **A failed measure is a sidecar, not an exception.** `run_interpret` catches per
  measure and writes `mNNN.error.json`. `Workspace.page_ir_paths()` globs
  `m[0-9][0-9][0-9].json` specifically to exclude those.
- **Bounce-back is exactly one retry.** `_duration_feedback` compares each voice's
  non-grace duration sum against `measure_total(meta)`; mismatches are re-run once
  with the discrepancy as `feedback` and `prior_attempt`, reported=False so
  progress doesn't double-count.
- `_contexts_for_page` carries a known descope: `previous=None` always, so
  accidental/voice continuity between measures is not fed to the model under
  concurrent interpretation. The comment marks it Phase 2 — don't remove the
  comment while the gap stands.
- **`serialize.py` child order is MusicXML-mandated:** grace, chord, pitch,
  duration, tie, voice, type, dot, time-modification, stem, staff, beam,
  notations. Reordering produces XML that parses but renders wrong. Grace notes
  emit no `<duration>`; chord members after the first emit `<chord>` and no
  duration of their own; `<backup>` between voices carries the treble's written
  duration.
- **`assemble.py` writes two flavors of the same measures.** The standalone page
  file re-states clef/key/time at its own first measure so it renders alone, and
  treats its first measure as a page break rather than a system break. Get the
  `new_page_measures` / `new_system_measures` sets wrong and Verovio's layout
  stops tracking the source.
- **`validate.py` reports, never raises.** `run_pipeline` turns issues into a
  non-zero exit code, not a failure status.
- **`selfcheck.py` defers `import cairosvg` into the function body** so the CLI
  works without native cairo present. It also writes scratch files
  (`output/_selfcheck.musicxml`, `output/_selfcheck/`) into the job dir.
- Use `render_file()` from `render.py` rather than a bare Verovio toolkit — and
  see `../verovio_util.py` for why toolkit construction is centralized.

### Testing Requirements

One test module per stage, all under the repo-root `tests/` directory:
`test_ingest.py`, `test_geometry.py`, `test_crop.py`, `test_interpret_stage.py`,
`test_interpret_progress.py`, `test_assemble.py`, `test_serialize.py`,
`test_validate.py`, `test_render.py`, `test_selfcheck.py`.

- Geometry tests run against the `synthetic_page`, `synthetic_page_with_brackets`,
  `synthetic_page_with_stems`, `synthetic_page_with_ledger_notes`, and
  `synthetic_page_mixed_scale` fixtures in `tests/conftest.py`. **All but the
  first exist solely to reproduce a specific bug** — the phantom-line ones above,
  then notes cropped off outside the staves, then the two systems of differing
  staff size that no single pixel margin can serve. A geometry or crop change
  that passes only the plain fixture is not verified.
- Interpret tests inject a local `StubInterpreter` whose per-measure IR is
  supplied by a factory, which is how bounce-back is asserted.
- Self-check tests need cairo (`DYLD_LIBRARY_PATH=/opt/homebrew/lib` on macOS).

### Common Patterns

- Signature is `run_<stage>(ws: Workspace, ...) -> None`, ending in
  `state.status = "<past-tense>"` + `ws.save_state(state)`.
- Tunable thresholds are module-level named constants with a unit comment
  (`ROW_LINE_FRACTION`, `BARLINE_FRACTION`, `CONTENT_GAP_SPACES`, `RASTER_DPI`).
  Anything sized against the page is expressed as a fraction or in staff spaces,
  never in pixels: staff size varies with scan resolution and down a single
  page, so a pixel constant that fits one score shears notes off the next.
- Pure functions are factored out of the `run_*` wrapper so they can be tested
  without a workspace: `detect_page_geometry`, `measure_crop_box`, `to_musicxml`,
  `validate_musicxml`, `render_file`.

## Dependencies

### Internal

- `scoreocr.models`, `scoreocr.workspace` — everywhere
- `scoreocr.claude.interpreter` — `interpret`, `selfcheck`
- `scoreocr.verovio_util` — `render`
- `scoreocr.stages.serialize` — `assemble`, `selfcheck`, and `web.merge`

### External

`opencv-python-headless` + `numpy` (geometry), `Pillow` (ingest/crop/interpret),
`pypdfium2` (ingest), `lxml` (serialize/validate), `verovio` (render),
`cairosvg` (selfcheck, deferred import).

<!-- MANUAL: -->
