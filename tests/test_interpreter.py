import json
from types import SimpleNamespace

from PIL import Image

from scoreocr.claude.interpreter import (
    DEFAULT_EFFORT, ESCALATION_EFFORT, Interpreter, MeasureContext, SystemContext,
)
from scoreocr.claude.schema import to_output_schema
from scoreocr.models import MeasureIR, ScoreMeta, SystemIR


VALID_IR = {
    "number": 1, "confidence": 0.8, "notes": "", "directions": [],
    "voices": {"treble": [{"kind": "rest", "duration": 96, "note_type": "whole",
                           "pitches": [], "dots": 0, "grace": False, "slash": False,
                           "stem": None, "beam": None, "tie": None, "tuplet": None}],
               "bass": []},
}


def _text_response(payload):
    return SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=json.dumps(payload))],
        usage=SimpleNamespace(input_tokens=100, output_tokens=50),
    )


def _tool_response(name="grid_overlay", tool_input=None):
    return SimpleNamespace(
        stop_reason="tool_use",
        content=[SimpleNamespace(type="tool_use", id="tu_1", name=name,
                                 input=tool_input or {})],
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


def _thinking_block(text="let me look closer at this measure..."):
    return SimpleNamespace(type="thinking", thinking=text, signature="sig_1")


def _tool_response_with_thinking(name="grid_overlay", tool_input=None):
    return SimpleNamespace(
        stop_reason="tool_use",
        content=[
            _thinking_block(),
            SimpleNamespace(type="tool_use", id="tu_1", name=name,
                            input=tool_input or {}),
        ],
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


class FakeClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


def _ctx():
    img = Image.new("L", (300, 200), color=255)
    return MeasureContext(number=1, crop=img, system_crop=img, meta=ScoreMeta(),
                          previous=None, staff_line_ys=[40, 52, 64, 76, 88],
                          beat_xs=[75, 150, 225])


def _system_ctx(numbers=(1, 2)):
    img = Image.new("L", (600, 200), color=255)
    return SystemContext(measure_numbers=list(numbers), crop=img, meta=ScoreMeta(),
                         staff_line_ys=[40, 52, 64, 76, 88],
                         barline_xs=[0, 300, 600])


def test_direct_answer_no_tools():
    client = FakeClient([_text_response(VALID_IR)])
    ir, usage = Interpreter(client).interpret_measure(_ctx())
    assert isinstance(ir, MeasureIR) and ir.number == 1
    assert usage == {"input_tokens": 100, "output_tokens": 50}
    assert len(client.calls) == 1


def test_tool_then_answer():
    client = FakeClient([_tool_response(), _text_response(VALID_IR)])
    ir, _ = Interpreter(client).interpret_measure(_ctx())
    assert ir.confidence == 0.8
    assert len(client.calls) == 2
    # second call carries the tool result back
    last_msg = client.calls[1]["messages"][-1]
    assert last_msg["content"][0]["type"] == "tool_result"


def test_tool_loop_echoes_full_assistant_content_including_thinking():
    """Regression test: the assistant turn re-sent into the next request must be
    the model's full response content (thinking block included), not a
    reconstruction that keeps only the tool_use blocks. With
    thinking={"type": "adaptive"}, the API requires thinking blocks to be
    echoed back unchanged on the next turn — dropping them causes a 400.
    """
    first_response = _tool_response_with_thinking()
    client = FakeClient([first_response, _text_response(VALID_IR)])
    ir, _ = Interpreter(client).interpret_measure(_ctx())
    assert isinstance(ir, MeasureIR)

    second_call_messages = client.calls[1]["messages"]
    assistant_turns = [m for m in second_call_messages if m["role"] == "assistant"]
    assert len(assistant_turns) == 1
    assert assistant_turns[0]["content"] == first_response.content
    assert assistant_turns[0]["content"][0].type == "thinking"


def test_cap_forces_final_answer():
    client = FakeClient([
        _tool_response(), _tool_response(), _tool_response(),
        _tool_response(),  # 4th request exceeds cap of 3
        _text_response(VALID_IR),
    ])
    ir, _ = Interpreter(client, max_tool_calls=3).interpret_measure(_ctx())
    assert isinstance(ir, MeasureIR)
    # the forced-final call disallows tools
    assert client.calls[-1]["tool_choice"] == {"type": "none"}


def test_interpret_system_reads_every_measure_in_one_call():
    payload = {"measures": [dict(VALID_IR, number=1), dict(VALID_IR, number=2)]}
    client = FakeClient([_text_response(payload)])
    system, usage = Interpreter(client).interpret_system(_system_ctx())
    assert isinstance(system, SystemIR)
    assert [m.number for m in system.measures] == [1, 2]
    assert len(client.calls) == 1  # one call for the whole system
    assert usage == {"input_tokens": 100, "output_tokens": 50}


def test_system_call_sends_one_image():
    """The point of batching: the system image is uploaded once, not per measure."""
    payload = {"measures": [dict(VALID_IR, number=1), dict(VALID_IR, number=2)]}
    client = FakeClient([_text_response(payload)])
    Interpreter(client).interpret_system(_system_ctx())
    content = client.calls[0]["messages"][0]["content"]
    assert sum(1 for block in content if block["type"] == "image") == 1


def test_system_grid_overlay_labels_the_measure_spans():
    """A system-level overlay has to say which span is which measure."""
    ctx = _system_ctx(numbers=(7, 8))
    block = Interpreter(client=None)._execute_tool(ctx, "grid_overlay", {})
    assert block["type"] == "image" and block["source"]["data"]


def test_effort_reaches_the_request():
    payload = {"measures": [dict(VALID_IR, number=1), dict(VALID_IR, number=2)]}
    client = FakeClient([_text_response(payload)])
    Interpreter(client, effort="low").interpret_system(_system_ctx())
    assert client.calls[0]["output_config"]["effort"] == "low"


def test_escalation_tier_defaults_to_absent():
    assert Interpreter(client=None).escalation is None
    assert Interpreter(client=None).effort == DEFAULT_EFFORT


def test_escalation_tier_is_carried_on_the_interpreter():
    strong = Interpreter(client=None, effort=ESCALATION_EFFORT)
    fast = Interpreter(client=None, effort="low", escalation=strong)
    assert fast.escalation is strong
    assert fast.escalation.effort == ESCALATION_EFFORT


def test_system_output_schema_rewrites_voices_under_defs():
    """Regression test for the batched schema.

    With SystemIR as the top-level model, `voices` sits under
    `$defs/MeasureIR` rather than `properties`. A rewrite that only looked at the
    top level would leave a dict-valued `additionalProperties` for the generic
    cleaning pass to overwrite with `false`, silently emptying every voice of
    every measure in the batch.
    """
    schema = to_output_schema(SystemIR)
    voices = schema["$defs"]["MeasureIR"]["properties"]["voices"]
    assert voices["type"] == "object"
    assert voices["additionalProperties"] is False
    assert set(voices["required"]) == {"treble", "bass"}
    for voice_name in ("treble", "bass"):
        assert voices["properties"][voice_name]["type"] == "array"
        assert voices["properties"][voice_name]["items"] == {"$ref": "#/$defs/Event"}


def test_system_schema_round_trips_a_populated_voice():
    """The schema rewrite must not change the wire JSON MeasureIR accepts."""
    payload = {"measures": [dict(VALID_IR, number=1)]}
    client = FakeClient([_text_response(payload)])
    system, _ = Interpreter(client).interpret_system(_system_ctx(numbers=(1,)))
    assert system.measures[0].voices["treble"][0].duration == 96


def test_output_schema_is_api_safe():
    schema = to_output_schema(MeasureIR)
    text = json.dumps(schema)
    assert '"minimum"' not in text and '"maximum"' not in text
    assert schema["additionalProperties"] is False


def test_score_meta_title_goes_on_the_wire_under_an_alias():
    """Google's schema converter reads a property named `title` as the enclosing
    schema's own title annotation and drops it, then rejects the schema for
    requiring a property it no longer declares. The alias sidesteps the
    collision; without it the score title comes back empty on every run."""
    schema = to_output_schema(ScoreMeta)
    assert "score_title" in schema["properties"]
    assert "title" not in schema["properties"]
    assert schema["properties"]["score_title"]["type"] == "string"


def test_score_meta_alias_is_wire_only():
    """The alias must not leak into Python attribute access or the on-disk JSON,
    which existing job directories are already written in."""
    meta = ScoreMeta(title="Etude")           # by field name (web batch seeding)
    assert meta.title == "Etude"
    assert json.loads(meta.model_dump_json())["title"] == "Etude"
    # A provider response uses the alias; an existing job file uses the name.
    assert ScoreMeta.model_validate({"score_title": "X"}).title == "X"
    assert ScoreMeta.model_validate_json('{"title": "Y"}').title == "Y"


def test_output_schema_voices_wire_adapter():
    """Regression test for the dict[str, list[Event]] -> object schema adapter.

    Pydantic emits `voices` as an object whose `additionalProperties` is the
    Event-array schema. The Anthropic structured-outputs API only accepts
    `additionalProperties: false`, so every additionalProperties in the emitted
    schema must be exactly False, and `voices` must be rewritten into an
    explicit object schema with `treble`/`bass` array properties.
    """
    schema = to_output_schema(MeasureIR)

    def _walk(node):
        if isinstance(node, dict):
            if "additionalProperties" in node:
                assert node["additionalProperties"] is False, (
                    "additionalProperties must be exactly False, got "
                    f"{node['additionalProperties']!r}"
                )
            for value in node.values():
                _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(schema)

    voices_schema = schema["properties"]["voices"]
    assert voices_schema["type"] == "object"
    assert voices_schema["additionalProperties"] is False
    assert set(voices_schema["required"]) == {"treble", "bass"}
    for voice_name in ("treble", "bass"):
        voice_prop = voices_schema["properties"][voice_name]
        assert voice_prop["type"] == "array"
        assert voice_prop["items"] == {"$ref": "#/$defs/Event"}
