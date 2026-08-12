<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# frontend

## Purpose

The browser front end: drag-and-drop a batch of page photos, watch each page
transcribe with per-photo progress over SSE, preview/play/download finished pages
as they land, and merge the batch into one score at the end. Vite + React 18 +
Mantine 8, built to `frontend/dist/`, which FastAPI then serves at `/` from the
same process.

## Key Files

| File | Description |
|------|-------------|
| `package.json` | Scripts (`dev`, `build`, `preview`, `test`) and deps: Mantine 8, `@xyflow/react` (the pipeline diagram), `html-midi-player`, React 18; vitest + Testing Library + jsdom for tests. |
| `vite.config.js` | React plugin; dev-server proxy `/api → http://127.0.0.1:8000`; the vitest block (jsdom, globals, `setupFiles`). |
| `postcss.config.cjs` | `postcss-preset-mantine` + the Mantine breakpoint variables. Required for Mantine styles to compile. |
| `index.html` | Vite entry; mounts `#root` from `/src/main.jsx`. |
| `.gitignore` | `node_modules/`, `dist/`. |

## Subdirectories

| Directory | Purpose |
|-----------|---------|
| `src/` | All application source and tests (see `src/AGENTS.md`) |

## For AI Agents

### Working In This Directory

- **Build before serving from FastAPI.** `npm --prefix frontend run build` writes
  `dist/`, which `src/scoreocr/web/app.py` mounts only if `dist/index.html`
  exists. Without it, `/` 404s and the API still works.
- **Two ways to run, and they behave differently.** For development run both
  `score-transcribe serve --jobs-root data/jobs --reload` and
  `npm --prefix frontend run dev`, then open the Vite URL (≈5173) — its proxy
  forwards `/api` to the real backend, so edits on both sides take effect live.
  Opening `:8000` instead serves the last *built* bundle.
- **`/api` is proxied only by the dev server.** All frontend fetches use
  same-origin relative paths (`/api/...`); there is no base-URL config and no CORS
  setup. Keep it that way — an absolute URL would break the production single-origin
  deployment.
- Tests use `vitest run` with jsdom; there is no browser or e2e harness here. The
  manual end-to-end smoke test is documented in the root `README.md`.

### Testing Requirements

```bash
cd frontend && npm test          # vitest run
npm test -- src/pipeline         # single directory
```

Tests are colocated (`Foo.jsx` beside `Foo.test.jsx`), not in a separate tree.
`passWithNoTests: true` is set, so an empty run is green — check that your new
test file is actually being picked up.

### Common Patterns

- ESM throughout (`"type": "module"`); `.cjs` only for the PostCSS config.
- Explicit `.jsx` / `.js` extensions on every relative import.
- Mantine components for all layout and chrome; inline `style` only where a
  Mantine prop can't express it, and with a comment saying why.

## Dependencies

### Internal

Consumes the `/api/...` surface of `src/scoreocr/web/app.py`. The stage list in
`src/pipeline/stages.js` mirrors the root `README.md` and the stage strings in
`src/scoreocr/pipeline.py`.

### External

`@mantine/core` + `@mantine/hooks`, `@xyflow/react`, `html-midi-player`, `react`,
`react-dom`; `vite`, `vitest`, `jsdom`, `@testing-library/*` in dev.

<!-- MANUAL: -->
