<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# openrouter

## Purpose

The default inference path. `OpenRouterClient` exposes exactly the surface
`Interpreter` uses — `client.messages.create(**anthropic_kwargs)` returning an
object with `.content` / `.stop_reason` / `.usage` — and `translate.py` converts
to and from OpenRouter's OpenAI-compatible `/chat/completions`. This adapter
exists so `scoreocr/claude/` never learned about providers: `interpreter.py`,
`prompts.py`, and `tools.py` are untouched and identical on both paths.

## Key Files

| File | Description |
|------|-------------|
| `client.py` | `OpenRouterClient` — httpx transport, retry/backoff, `DEFAULT_MODEL = "anthropic/claude-opus-4.5"`, 600 s read timeout. `self.messages = self`, so `client.messages.create(...)` resolves. |
| `translate.py` | The pure conversion functions (`to_chat_request`, `from_chat_response`, `harden_schema`, `schema_name`) and the Anthropic-shaped response dataclasses (`TextBlock`, `ToolUseBlock`, `ReasoningBlock`, `Usage`, `Response`). |
| `__init__.py` | Re-exports `DEFAULT_BASE_URL`, `DEFAULT_MODEL`, `OpenRouterClient`, `OpenRouterError`. |

## For AI Agents

### Working In This Directory

Every non-obvious behavior here is load-bearing. Before changing any of it, read
the docstring above it:

- **OpenRouter reports many upstream failures as HTTP 200 with an `error`
  object.** Status-code-only retry logic would let the most common transient
  failure (rate limit, overload) skip the retry path entirely. `_payload_error_code`
  exists for that.
- **Backoff is jittered.** Four interpret workers share one client, so a rate
  limit hits all four at once; identical sleeps would retry in lockstep and
  re-trip the limit every round.
- **`reasoning_details` must round-trip verbatim.** It is provider-signed over
  its own payload; it rides back as a `ReasoningBlock` in `content` (first, before
  text) because the interpreter replays `response.content` wholesale. Never
  reconstruct it — store, return, forward.
- **Keep sending `tools` when `tool_choice` is `"none"`.** Dropping the list would
  also stop tool use, but OpenRouter maps onto each provider's native API and
  Anthropic's rejects any request whose history contains `tool_use`/`tool_result`
  blocks while `tools` is absent — exactly the state the forced-final turn is in.
- **A `role: "tool"` message carries a plain string and cannot hold an image.**
  Both tools return images, so `_user_messages` answers the tool call with a text
  acknowledgement (`TOOL_IMAGE_NOTE`) and attaches the images to the user turn
  immediately after (`TOOL_IMAGE_FOLLOWUP`). Parallel tool calls emit one `tool`
  message each *before* the shared image turn — OpenAI requires them to directly
  follow the assistant turn.
- **`harden_schema` promotes every property to `required` and strips
  `default`/`title`.** Strict `json_schema` validators demand the former and
  reject the latter; Pydantic emits both. Safe because each defaulted field in the
  IR models is nullable or has a value the model can state outright. It
  deep-copies, so the caller's schema is never mutated.
- **`schema_name` names the schema after its Pydantic class.** Providers key
  compiled-schema caches partly on this name; sending `MeasureIR`, `ScoreMeta`,
  and `DiscrepancyReport` all as `"result"` risks one shape being validated
  against another's compiled schema.
- **`provider: {require_parameters: true}`** on every request, so OpenRouter only
  routes to endpoints that honour `response_format` and `tools`. A provider
  silently ignoring the schema would return prose that fails IR validation much
  later, in a place that gives no hint why.
- **`finish_reason == "length"` raises by name.** The JSON payload and any
  tool-call arguments are both cut off; surfacing it here beats a bewildering
  `JSONDecodeError` from the interpreter.
- **`_field()` reads dicts *and* dataclasses.** Blocks arrive as dicts inbound,
  but the echoed assistant turn is the dataclass list a previous call returned.
  Both shapes must work.
- Tool-call ids are synthesized (`call_<index>`) when absent — some providers
  behind OpenRouter (Gemini) omit them, and `""` would collide across parallel
  calls.

### Testing Requirements

`tests/test_openrouter.py` is the largest test module in the repo (~600 lines) and
covers this package end to end: request mapping, strict-schema hardening and
naming, tool-choice translation, image tool-result splitting, response parsing,
reasoning round-trip, error payloads, and the retry ladder via
`httpx.MockTransport`. **Any behavior change here needs a test there** —
translation is pure precisely so it can be tested without a network call. Pass
`http_client=` to `OpenRouterClient` to inject a mock transport (that also skips
the API-key requirement).

### Common Patterns

- `translate.py` is split by direction with banner comments: request
  (Anthropic kwargs → OpenAI body) above, response (OpenAI completion →
  Anthropic-shaped) below.
- Response blocks are dataclasses with a `type` string field, so they duck-type
  as Anthropic SDK blocks for the interpreter's `b.type == "text"` checks.
- `OpenRouterError` is the single error type; every failure path names what went
  wrong and includes up to 500 chars of the offending payload.

## Dependencies

### Internal

Nothing. This package imports no other `scoreocr` module — it is a pure adapter.
`scoreocr.cli` wires it to `Interpreter`.

### External

`httpx` only.

<!-- MANUAL: -->
