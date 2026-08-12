<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# pipeline

## Purpose

The "How it works" section on the landing page: a nine-node React Flow diagram of
the transcription pipeline plus a detail panel describing the selected stage.
Built so the same graph can later drive a **live per-page processing view** — it
takes a `statuses` map rather than a single "current stage" string, and the
landing page simply omits the prop, leaving every node `idle`.

## Key Files

| File | Description |
|------|-------------|
| `stages.js` | The nine stage descriptions (`id`, `label`, `scope`, `plain`, `technical`, `optional`) and the navigation helpers `stageById` / `stageIndex` / `nextStage` / `prevStage`. |
| `HowItWorks.jsx` | Owns `selectedId` so the graph and the detail panel — both otherwise stateless — stay in sync. Neither child knows the other exists. |
| `PipelineGraph.jsx` | The `<ReactFlow>` canvas: node/edge construction, responsive horizontal↔vertical layout, the self-check retry edge, and the props that stop it behaving like an interactive map. |
| `StageNode.jsx` | The custom `"stage"` node — step number, label, state colors, batch accent stripe, selection ring, and four handles. |
| `StageDetail.jsx` | Purely presentational panel: plain-language and technical description, Optional/Batch badge, Prev/Next. |
| `stages.test.js`, `HowItWorks.test.jsx`, `PipelineGraph.test.jsx`, `StageDetail.test.jsx` | Colocated tests. |

## For AI Agents

### Working In This Directory

- **`stages.js` is derived content, and says so at the top.** The authoritative
  description of the pipeline is the root `README.md`. Change a stage's behavior →
  update `README.md` first, then match it here. Entries 1–8 use ids that mirror the
  `emit(...)` stage strings in `src/scoreocr/pipeline.py` **exactly**, so a future
  live view can index this list by the SSE `stage` field with no translation layer.
  Keep that invariant. `merge` is the exception: it's `scope: "batch"`,
  user-triggered, not part of `run_pipeline()`, and emits no SSE event.
- **Never define `nodeTypes` or a `statuses = {}` default inside the component.** A
  fresh object each render gives `nodeTypes` a new identity (React Flow warns and
  remounts every node) and makes the `nodes` `useMemo` miss unconditionally. Both
  live at module scope (`nodeTypes`, `NO_STATUSES`).
- **The React Flow interaction props are the point, not boilerplate.**
  `zoomOnScroll` / `panOnScroll` / `preventScrolling` / `panOnDrag` etc. are all
  off: drop any one and scrolling the page with the cursor over the graph pans or
  zooms the graph instead — the component's worst failure mode.
- **`fitView` alone is not enough.** The prop fits once during init before the pane
  has settled (four of nine nodes ended up clipped at desktop width) and never
  refits when the layout flips at 700 px. Hence the held `instance` ref and the
  `setTimeout(…fitView…)` effect keyed on orientation. `FIT_PADDING = 0.03` is
  tightened from the 0.1 default, which cost ~20% of zoom and rendered labels below
  10 px.
- **Every node has two handle pairs.** `main-source`/`main-target` carry the
  sequential chain; `loop-source`/`loop-target` (both at `loopPosition`) carry the
  `selfcheck → interpret` retry edge, which arcs *below* the row horizontally and
  to the *right* vertically. Because more than one handle of each type exists,
  **every edge must name its `sourceHandle`/`targetHandle` explicitly** — default
  resolution no longer picks the right one, and using the main handles for the loop
  is what made it route as a flat line straight back through the node row.
- **`StageNode` needs `pointerEvents: "auto"` on the `Paper`.** React Flow puts
  `pointer-events: none` on the node wrapper unless the canvas is selectable,
  draggable, or has an `onNodeClick` — this diagram is none of those, so clicks
  never reach the node. Re-enable on the element, **not** via `onNodeClick`: wiring
  both paths fires `onSelect` twice per click.
- **`StageNode` clicks call `e.currentTarget.focus()` explicitly.** Safari doesn't
  focus a div on mousedown even with `tabIndex`, so without it a click selects the
  stage but leaves focus on `<body>` and the next Tab jumps to the top of the page.
  Keyboard activation (Enter, Space with `preventDefault`) is handled here too,
  because React Flow's own tab stop is disabled (`nodesFocusable={false}`) — its
  built-in handler is a dead end that also announces a description ("arrow keys to
  move, delete to remove") that is false for this canvas.
- **`selected` is our own flag, not React Flow's** — `elementsSelectable` is off, so
  built-in selection never fires and the highlight comes entirely from
  `StageNode`'s style logic.
- **Two ordering/sizing traps in `StageNode`'s style object:** the batch accent
  stripe uses `borderTopWidth`/`borderTopColor` longhands placed **after**
  `borderWidth` (a shorthand that covers `border-top-width` and would otherwise
  collapse the stripe to 1 px); and `NODE_HEIGHT = 96` is fixed so handles sit at
  the same offset on every node — vertical node spacing (110) must clear it.
- **Node width is fixed at 100 px on purpose.** A wider face makes `fitView` shrink
  the whole diagram until any added text is illegible; that's why the prose lives
  in `StageDetail`, not on the node. The width must stay an inline style — the jsdom
  `offsetWidth` stub reads `element.style.width` directly.
- **The graph's height must be an inline style too**, for the same reason: a
  Mantine `h` prop compiles to a CSS variable the test stubs can't see, so the pane
  would measure zero and React Flow would render nothing.
- **`StageDetail` disables a button on the *absence of a handler***, not a separate
  boolean — that's the single source of truth for "end of the chain", so passing a
  no-op from `HowItWorks` would leave the button wrongly enabled.
- **Color semantics are taken:** blue = `active` state and the selection ring;
  grape = `scope: "batch"`; green = done, red = failed, gray = idle. A new
  distinction needs a new hue, not a reused one.
- **`useComputedColorScheme`, not the raw Mantine setting**, feeds React Flow's
  `colorMode`. Mantine's `auto` would default it to light regardless of OS
  preference, shipping a bright white edge-label pill in dark mode.
- **`useMediaQuery` returns `undefined` before it resolves, and always in jsdom.**
  `matches ?? true` defaults to the horizontal layout explicitly rather than letting
  `undefined` fall through to the vertical branch.
- The `selfcheck` node's `dimmed` flag is guarded by `statuses` as well as the
  `selfCheck` prop: a live caller could pass an active status while `selfCheck`
  defaults to false, and a running stage must not render as "won't run".

### Testing Requirements

```bash
cd frontend && npm test -- src/pipeline
```

- Rendering React Flow under jsdom depends entirely on the shims in
  `../setupTests.js` (size, `DOMMatrixReadOnly`, `getBBox`). If a pipeline test
  starts rendering nothing, look there first.
- `stages.test.js` is pure and should assert the invariants above — id set, ordering
  helpers at the chain's ends. Extend it when adding a stage.
- `PipelineGraph.test.jsx` asserts the canvas renders and its nodes are present;
  `HowItWorks.test.jsx` covers selection wiring through to the detail panel.

### Common Patterns

- Each file opens with a header comment stating its role and its one structural
  constraint. Preserve that when editing.
- `stages.js` holds no React; the components hold no stage prose.
- `useMemo` on `nodes`/`edges` with exhaustive dependency lists — the memo is a
  correctness requirement here (node identity), not just an optimization.

## Dependencies

### Internal

- `../components/UploadScreen.jsx` renders `HowItWorks`
- Mirrors the root `README.md` and `src/scoreocr/pipeline.py`'s stage ids
- Depends on `../setupTests.js` shims under test

### External

`@xyflow/react` (+ its `dist/style.css`), `@mantine/core`
(`useComputedColorScheme`, `Paper`, `Card`, `Badge`), `@mantine/hooks`
(`useMediaQuery`), `react`.

<!-- MANUAL: -->
