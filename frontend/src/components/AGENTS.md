<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# components

## Purpose

The application's screens and cards. Two top-level screens (`UploadScreen`,
`ProcessingScreen`) selected by `../App.jsx`, the per-photo card they're built
from, and the batch-level merge panel. All presentational: state lives in
`../App.jsx`,
derived labels and progress come from `../state.js`, and every URL comes from
`../api.js`.

## Key Files

| File | Description |
|------|-------------|
| `UploadScreen.jsx` | Drag-and-drop + file input, reorderable file list, optional score-metadata fields, the self-check checkbox, Convert. Also renders `../pipeline/HowItWorks`. |
| `ProcessingScreen.jsx` | Splits photos into active and `done`, renders a `PhotoCard` for each, and titles itself `Processing N of M` / `All done`. |
| `PhotoCard.jsx` | One photo: label + progress bar while running, error + Retry on failure, SVG preview + MIDI player + download link when done. |
| `FinishedSection.jsx` | The "Finished (n)" group below the active cards; renders nothing when empty. |
| `MergePanel.jsx` | "Merge all into one score" — triggers the merge, then shows the combined preview, player, and download. |
| `AudioPlayer.jsx` | Thin wrapper over `html-midi-player`'s `<midi-player>` custom element with the Magenta soundfont URL. |
| `PhotoCard.test.jsx`, `UploadScreen.test.jsx`, `AudioPlayer.test.jsx` | Colocated tests. |

## For AI Agents

### Working In This Directory

- **`UploadScreen`'s native `<input type="file">` and hand-written drag handlers
  are deliberate** — the file says so. `@mantine/dropzone` would change upload
  behavior and break the test interaction. Don't swap it in.
- **Score-metadata fields are numeric-coerced before leaving the component**
  (`numericMeta()`), and empty strings become `undefined` so they're dropped. The
  backend then filters `None`/`""` again and merges what's left over
  `ScoreMeta()` defaults. Sending a raw string would fail Pydantic validation.
- **Verovio SVGs are injected with `dangerouslySetInnerHTML`.** They come from our
  own backend (Verovio's output for our own MusicXML), which is what makes it
  acceptable — do not extend this pattern to anything user- or third-party-supplied.
  They are also wider than the card, hence the `overflowX: "auto"` wrapper in both
  `PhotoCard` and `MergePanel`; keep it or the layout breaks horizontally.
- **`PhotoCard`'s preview fetch is guarded by an `alive` flag** in its effect
  cleanup, so a card unmounting mid-fetch (photos move between the active and
  finished lists as they complete) doesn't set state after unmount.
- **Retry is gated on `canRetry`**, which is `batchStatus === "complete"` — a retry
  while the sequential runner is still working would race it.
- **`photoLabel` / `photoProgress` come from `../state.js`.** Don't reimplement
  stage-name or percentage logic in a component; that mapping tracks the backend's
  stage strings and is unit-tested there.
- Aria labels on the reorder/remove controls (`Move <name> earlier`, `Remove
  <name>`) are how the tests find them. Renaming a label is a test change.
- `AudioPlayer` loads its soundfont from a Google Storage URL — the only external
  network dependency in the app, and the reason MIDI playback needs connectivity.

### Testing Requirements

```bash
cd frontend && npm test
```

Import `render` from `../testUtils.jsx` (Mantine provider). Query by role and
accessible name, matching the existing tests. A change to a card's done/failed/
running branch should get a case in `PhotoCard.test.jsx`.

`ProcessingScreen.jsx`, `FinishedSection.jsx`, and `MergePanel.jsx` have no
colocated test of their own; they are covered indirectly through
`../App.test.jsx`. Adding branching logic to one is a good reason to add a test
file.

### Common Patterns

- Mantine layout primitives (`Container`, `Stack`, `Group`, `Card`, `Paper`) with
  `size="md"` containers throughout; semantic elements via `component="section"` /
  `component="ol"` so the markup stays meaningful.
- Props in, callbacks out. `batchId` is threaded down rather than read from
  context.
- Inline `style` appears only where a Mantine prop can't express it, always with a
  comment naming the reason.

## Dependencies

### Internal

- `../state.js` — `photoLabel`, `photoProgress`
- `../api.js` — `mergeBatch` and every artifact URL builder
- `../upload.js` — `acceptFile`, `reorder`
- `../pipeline/HowItWorks.jsx` — rendered by `UploadScreen`

### External

`@mantine/core`, `react`, `html-midi-player`.

<!-- MANUAL: -->
