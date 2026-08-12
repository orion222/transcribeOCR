import json
from dataclasses import dataclass, field

from PIL import Image

from scoreocr.claude import prompts
from scoreocr.claude.schema import to_output_schema
from scoreocr.claude.tools import (
    TOOL_DEFINITIONS, grid_overlay, image_to_content_block, zoom,
)
from scoreocr.models import MeasureIR, ScoreMeta, SystemIR

MODEL = "claude-opus-4-8"
MAX_TOOL_CALLS = 3
MAX_TOKENS = 16000
# Effort for a first-pass read. Output tokens dominate the cost of this pipeline,
# and effort is the dial on them; `high` is reserved for the escalation tier,
# which only ever sees the measures the first pass could not read cleanly.
DEFAULT_EFFORT = "medium"
ESCALATION_EFFORT = "high"


@dataclass
class MeasureContext:
    number: int
    crop: Image.Image
    system_crop: Image.Image
    meta: ScoreMeta
    previous: MeasureIR | None
    staff_line_ys: list[int]
    beat_xs: list[int] = field(default_factory=list)
    prior_attempt: MeasureIR | None = None
    feedback: str | None = None


@dataclass
class SystemContext:
    """One grand-staff system, read as a single unit.

    `crop` is the system image; `staff_line_ys` and `barline_xs` are the geometry
    stage's findings translated into that crop's coordinate space, so the
    grid_overlay tool can draw them and label each measure span.
    """
    measure_numbers: list[int]
    crop: Image.Image
    meta: ScoreMeta
    staff_line_ys: list[int]
    barline_xs: list[int] = field(default_factory=list)
    beat_xs: list[int] = field(default_factory=list)
    feedback: str | None = None


class Interpreter:
    """Turns crops into measure IR via a vision model.

    `escalation` is an optional second, more capable (or higher-effort)
    Interpreter. The interpret stage reads whole systems on this instance and
    hands only the measures that fail validation to the escalation tier, so
    frontier-model tokens are spent on the hard measures rather than all of them.
    """

    def __init__(self, client, model: str = MODEL,
                 max_tool_calls: int = MAX_TOOL_CALLS, *,
                 effort: str = DEFAULT_EFFORT, max_tokens: int = MAX_TOKENS,
                 escalation: "Interpreter | None" = None):
        self.client = client
        self.model = model
        self.max_tool_calls = max_tool_calls
        self.effort = effort
        self.max_tokens = max_tokens
        self.escalation = escalation

    def _base_kwargs(self, schema: dict) -> dict:
        return {
            "model": self.model,
            "max_tokens": self.max_tokens,
            # cache_control on the stable prefix (tools + system). Note: below
            # the model's minimum cacheable prefix this is a silent no-op, but
            # it pays off as the prompt grows and costs nothing either way.
            "system": [{
                "type": "text",
                "text": prompts.SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": schema},
            },
            "tools": TOOL_DEFINITIONS,
        }

    def _execute_tool(self, ctx, name: str, tool_input: dict) -> dict:
        if name == "zoom":
            img = zoom(ctx.crop, tool_input["x0"], tool_input["y0"],
                       tool_input["x1"], tool_input["y1"])
        elif isinstance(ctx, SystemContext):
            img = grid_overlay(ctx.crop, ctx.staff_line_ys, ctx.beat_xs,
                               barline_xs=ctx.barline_xs,
                               measure_numbers=ctx.measure_numbers)
        else:
            img = grid_overlay(ctx.crop, ctx.staff_line_ys, ctx.beat_xs)
        return image_to_content_block(img)

    @staticmethod
    def _final_text(response) -> str:
        return next(b.text for b in response.content if b.type == "text")

    @staticmethod
    def _usage_of(responses) -> dict:
        return {
            "input_tokens": sum(r.usage.input_tokens for r in responses),
            "output_tokens": sum(r.usage.output_tokens for r in responses),
        }

    def _tool_loop(self, ctx, messages: list[dict], schema: dict) -> tuple[str, list]:
        """Run the bounded zoom/grid_overlay loop, returning its final text.

        Shared by the per-measure and per-system reads: only the prompt and the
        output schema differ between them.
        """
        kwargs = self._base_kwargs(schema)
        responses = []
        tool_calls_used = 0
        while True:
            response = self.client.messages.create(messages=messages, **kwargs)
            responses.append(response)
            if response.stop_reason != "tool_use":
                break
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            # Echo back the full response content (not just the tool_use blocks):
            # with thinking={"type": "adaptive"}, a tool-use turn starts with a
            # thinking block that the API requires to be replayed unchanged when
            # continuing the conversation. Dropping it causes a 400.
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in tool_uses:
                if tool_calls_used < self.max_tool_calls:
                    tool_calls_used += 1
                    results.append({
                        "type": "tool_result", "tool_use_id": block.id,
                        "content": [self._execute_tool(ctx, block.name, block.input)],
                    })
                else:
                    results.append({
                        "type": "tool_result", "tool_use_id": block.id, "is_error": True,
                        "content": "Tool budget exhausted — emit your final "
                                   "transcription now based on what you have seen.",
                    })
            messages.append({"role": "user", "content": results})
            if tool_calls_used >= self.max_tool_calls:
                kwargs["tool_choice"] = {"type": "none"}
        return self._final_text(response), responses

    def interpret_measure(self, ctx: MeasureContext) -> tuple[MeasureIR, dict]:
        text, responses = self._tool_loop(
            ctx, prompts.measure_message(ctx), to_output_schema(MeasureIR))
        return MeasureIR.model_validate(json.loads(text)), self._usage_of(responses)

    def interpret_system(self, ctx: SystemContext) -> tuple[SystemIR, dict]:
        """Read every measure of one system in a single call."""
        text, responses = self._tool_loop(
            ctx, prompts.system_message(ctx), to_output_schema(SystemIR))
        return SystemIR.model_validate(json.loads(text)), self._usage_of(responses)

    def read_score_meta(self, page_image: Image.Image) -> tuple[ScoreMeta, dict]:
        kwargs = self._base_kwargs(to_output_schema(ScoreMeta))
        kwargs.pop("tools")  # metadata call needs no tools
        response = self.client.messages.create(
            messages=[{"role": "user", "content": [
                image_to_content_block(page_image),
                {"type": "text", "text": prompts.SCORE_META_PROMPT},
            ]}],
            **kwargs,
        )
        meta = ScoreMeta.model_validate(json.loads(self._final_text(response)))
        return meta, self._usage_of([response])

    def compare_images(self, source: Image.Image, rendered: Image.Image,
                       measure_numbers: list[int]) -> tuple["DiscrepancyReport", dict]:
        from scoreocr.stages.selfcheck import DiscrepancyReport

        kwargs = self._base_kwargs(to_output_schema(DiscrepancyReport))
        kwargs.pop("tools")
        response = self.client.messages.create(
            messages=[{"role": "user", "content": [
                image_to_content_block(source),
                image_to_content_block(rendered),
                {"type": "text", "text": (
                    "First image: the ORIGINAL sheet music system. Second image: a "
                    "RENDERING of our transcription of the same measures "
                    f"({measure_numbers}). Compare measure by measure — pitches, "
                    "rhythms, accidentals, rests, ties, octaves, chord contents, "
                    "dynamics. Report every substantive mismatch (ignore font, "
                    "spacing, beam angles). Empty list if they match."
                )},
            ]}],
            **kwargs,
        )
        report = DiscrepancyReport.model_validate(
            json.loads(self._final_text(response)))
        return report, self._usage_of([response])
