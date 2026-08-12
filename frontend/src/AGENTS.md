<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# src

## Purpose

All frontend source. `App.jsx` owns the only real state machine — upload screen
until a batch exists, then processing screen, then the merge panel — and the three
non-component modules (`api.js`, `state.js`, `upload.js`) hold everything that can
be tested without rendering.

## Key Files

| File | Description |
|------|-------------|
| `main.jsx` | Entry point. `createRoot` inside `StrictMode` and `MantineProvider defaultColorScheme="auto"`, plus the Mantine CSS import. |
| `App.jsx` | Batch lifecycle: create → upload → open the SSE stream → start. Holds `batchId`, `state`, `error`, and the `EventSource` ref (closed on unmount and before reopening). |
| `api.js` | Every network call in one place — thin `fetch` wrappers plus `openEvents()` (EventSource) and the artifact URL builders. |
| `state.js` | Pure reducer-ish helpers: `initialState`, `applyEvent`, `photoLabel`, `photoProgress`, and the `STAGE_WEIGHT` table. No React. |
| `upload.js` | `acceptFile()` (PNG/JPG/PDF by MIME *or* extension) and `reorder()`. |
| `testUtils.jsx` | A `render` that wraps in `MantineProvider`, plus explicit re-exports of the Testing Library helpers. |
| `setupTests.js` | jsdom shims for `matchMedia`, `ResizeObserver`, `DOMMatrixReadOnly`, `offsetWidth`/`offsetHeight`, `getBoundingClientRect`, `SVGElement.getBBox`. |
| `*.test.js(x)` | Colocated tests: `App`, `state`, `upload`. |

## Subdirectories

| Directory | Purpose |
|-----------|---------|
| `components/` | Upload, processing, photo card, merge, audio (see `components/AGENTS.md`) |
| `pipeline/` | The "How it works" React Flow diagram (see `pipeline/AGENTS.md`) |

## For AI Agents

### Working In This Directory

- **Import `render` from `./testUtils.jsx`, never from `@testing-library/react`,**
  for any test that mounts a Mantine component — they throw outside a
  `MantineProvider`. Pure-logic tests (`state.test.js`, `upload.test.js`) don't
  need it. And note the comment in `testUtils.jsx`: **no `export * from
  "@testing-library/react"`** — a star export competes with the local `render` and
  wins under Vite's interop, silently dropping the provider wrapper. Add explicit
  re-exports instead.
- **`setupTests.js` shims are each load-bearing and two are deliberately
  unguarded.** jsdom *already* defines `offsetWidth`/`offsetHeight` as accessors,
  so `if (!HTMLElement.prototype.offsetWidth)` throws rather than returning falsy;
  and it already implements `getBoundingClientRect` as a real function returning an
  all-zero rect, so an `if (!X)` guard would leave the stub inert and React Flow
  would keep measuring zero. Both must be redefined unconditionally. The
  `ResizeObserver` stub must fire its callback at least once *with a `contentRect`*
  — `@xyflow/system`'s second observer reads `entry.contentRect.width/height`
  unguarded. Deleting any one shim brings back a specific failure; the comments
  name which.
- **`state.js` is the mapping from backend stage strings to UI.** `STAGE_WEIGHT`
  keys and `photoLabel`'s label map are the `emit(...)` stage ids from
  `src/scoreocr/pipeline.py`. A stage rename on the backend must land here too, or
  progress silently reads 0 and the label falls back to "Queued". Keep this module
  pure so it stays unit-testable.
- **Interpret progress is interpolated, not stepped.** `photoProgress` spreads
  `measures_done / measures_total` across the interval between the `interpret` and
  `assemble` weights, because interpret dominates wall-clock time.
- **Failure is `status.startsWith("failed:")`,** matching the backend's
  `failed:<stage>` convention. Never compare against a fixed `"failed"`.
- **`applyEvent` merges the event over the previous photo** rather than replacing
  it, so a partial tick can't drop `source_name` or `order`.
- **Close the `EventSource`.** `App.jsx` closes on unmount and before opening a
  new one; a leaked stream keeps the server's SSE generator alive.
- All fetch paths are relative (`/api/...`). See `../AGENTS.md` for why.

### Testing Requirements

```bash
cd frontend && npm test
```

`state.test.js` and `upload.test.js` are pure-function tests — extend them rather
than asserting progress or file filtering through the DOM. `App.test.jsx` stubs
`fetch` and `EventSource`.

### Common Patterns

- Function components with hooks; no class components, no state library. State
  flows down as props and back up as callbacks (`onConvert`, `onRetry`,
  `onSelect`).
- Async work goes in `api.js`; components `await` it and set local state.
- Non-obvious CSS/DOM workarounds carry a comment explaining the failure they
  prevent (see `UploadScreen.jsx`'s `display="block"` on an inline `<a>`).

## Dependencies

### Internal

`api.js` is the only module that talks to `src/scoreocr/web/app.py`.
`components/` and `pipeline/` both import from `state.js` / `api.js`, never from
each other's internals — except `UploadScreen`, which renders `pipeline/HowItWorks`.

### External

`react`, `react-dom`, `@mantine/core`, `@mantine/hooks`; `@testing-library/*` and
`jsdom` under test.

<!-- MANUAL: -->
