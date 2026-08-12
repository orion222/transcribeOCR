<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# claude

## Purpose

The vision layer. `Interpreter` speaks the **Anthropic Messages API shape
natively** and is the single caller of any model: it reads a page's metadata,
transcribes one measure at a time through a bounded tool loop, and compares a
render against its source for the self-check stage. Everything here is
provider-agnostic by construction — `scoreocr.openrouter` satisfies the same
`client.messages.create(**kwargs)` surface, so these three modules are
byte-identical on both providers.

## Key Files

| File | Description |
|------|-------------|
| `interpreter.py` | `Interpreter` (`interpret_measure`, `read_score_meta`, `compare_images`) and `MeasureContext`, the per-measure bundle of crop + system crop + metadata + optional prior attempt/feedback. Also `MODEL = "claude-opus-4-8"` and `MAX_TOOL_CALLS = 3`. |
| `prompts.py` | `SYSTEM_PROMPT` (duration conventions, sounding-`alter` rule, grace/chord encoding), `measure_message(ctx)`, `SCORE_META_PROMPT`. |
| `tools.py` | The two vision tools — `zoom` (4× LANCZOS crop) and `grid_overlay` (red staff-line + blue beat guides) — their `TOOL_DEFINITIONS`, and `image_to_content_block()`. |
| `schema.py` | `to_output_schema()` — turns a Pydantic model's JSON schema into one the Anthropic structured-outputs API accepts. |
| `__init__.py` | Empty. |

## For AI Agents

### Working In This Directory

- **Echo the whole assistant `content` back in the tool loop, not just the
  `tool_use` blocks.** With `thinking={"type": "adaptive"}` a tool-use turn opens
  with a thinking block the API requires replayed unchanged; dropping it is a 400.
- **The tool budget is enforced by answering, not by truncating.** Past
  `max_tool_calls`, each further call gets an `is_error` tool_result telling the
  model to commit, and `tool_choice` flips to `{"type": "none"}`. Do not drop the
  `tools` list to stop tool use — see `../openrouter/AGENTS.md` for why that breaks.
- **`schema.py` order matters.** `_rewrite_voices()` must run *before* `_clean()`.
  Pydantic emits `voices: dict[str, list[Event]]` as an object whose
  `additionalProperties` *is* the Event-array schema; `_clean()` overwrites
  `additionalProperties` with `false` on every object, which would silently
  discard that value schema and make `voices` always deserialize empty. The
  rewrite replaces it with explicit `treble`/`bass` properties first. Same wire
  JSON, valid schema.
- `UNSUPPORTED_KEYS` in `schema.py` prunes only what *Anthropic* rejects
  (numeric/length bounds). Strict validators behind OpenRouter reject more —
  that extra hardening lives in `openrouter/translate.py::harden_schema`, not
  here.
- `zoom()` defensively orders and clamps its box: model-generated coordinates
  arrive reversed or out of range, and PIL would raise on a degenerate crop.
- Adding a kwarg to `Interpreter._base_kwargs` is not enough to put it on the
  wire for OpenRouter users — `to_chat_request` drops anything it has no case
  for. Add the mapping there too.

### Testing Requirements

- `tests/test_interpreter.py` drives a `FakeClient` that returns scripted
  responses: direct answer, tool-then-answer, full-content echo including
  thinking, and the cap forcing a final answer. Add a case here for any change to
  the loop's control flow.
- `tests/test_tools.py` covers `zoom` clamping and `grid_overlay`.
- Schema changes are asserted from both sides: `test_interpreter.py`
  (`test_output_schema_is_api_safe`, `test_output_schema_voices_wire_adapter`)
  and `tests/test_openrouter.py` for the strict-mode variant.

### Common Patterns

- Every model-calling method returns `(parsed_pydantic_model, usage_dict)`; the
  caller accumulates usage onto `JobState`.
- `_final_text()` pulls the first text block; structured output is then
  `json.loads` + `model_validate`. A response with no text block is a bug the
  OpenRouter adapter raises on by name rather than letting `StopIteration` escape.
- `cache_control` sits on the stable system prefix. Below the model's minimum
  cacheable prefix it is a silent no-op — kept because it costs nothing and pays
  off as prompts grow.

## Dependencies

### Internal

- `scoreocr.models` — `MeasureIR`, `ScoreMeta`, `DIVISIONS`
- `scoreocr.stages.selfcheck` — `DiscrepancyReport`, imported *inside*
  `compare_images` to break a circular import (selfcheck imports `Interpreter`)

### External

`PIL` (Pillow) for tool image manipulation; `pydantic` for schema generation. No
HTTP client — the injected `client` owns transport.

<!-- MANUAL: -->
