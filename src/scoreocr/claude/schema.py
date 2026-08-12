import copy

from pydantic import BaseModel

UNSUPPORTED_KEYS = {
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "multipleOf", "minLength", "maxLength", "minItems", "maxItems",
}


def _clean(node):
    if isinstance(node, dict):
        for key in list(node):
            if key in UNSUPPORTED_KEYS:
                del node[key]
            else:
                _clean(node[key])
        if node.get("type") == "object":
            node["additionalProperties"] = False
    elif isinstance(node, list):
        for item in node:
            _clean(item)


def _rewrite_voices(node) -> None:
    """Rewrite `voices: dict[str, list[Event]]` into an explicit object schema.

    Pydantic emits a `dict[str, list[Event]]` field as an object whose
    `additionalProperties` is the Event-array schema. The Anthropic
    structured-outputs API only accepts `additionalProperties: false`, so a
    dict-valued additionalProperties must be replaced before the generic
    cleaning pass runs (which would otherwise overwrite it with `false` and
    silently drop the value schema, forcing `voices` to always deserialize
    empty). The wire JSON shape is unchanged: a dict with treble/bass keys is
    the same JSON as an object with treble/bass properties.

    The whole tree is walked, not just the top level: when the schema is emitted
    for a model that only *contains* MeasureIR (SystemIR), `voices` sits under
    `$defs/MeasureIR` instead of `properties`, and missing it there would
    silently empty every voice in the batch.
    """
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            voices = properties.get("voices")
            if isinstance(voices, dict) and isinstance(
                voices.get("additionalProperties"), dict
            ):
                event_array_schema = voices["additionalProperties"]
                properties["voices"] = {
                    "type": "object",
                    "properties": {
                        "treble": copy.deepcopy(event_array_schema),
                        "bass": copy.deepcopy(event_array_schema),
                    },
                    "required": ["treble", "bass"],
                    "additionalProperties": False,
                }
        for value in node.values():
            _rewrite_voices(value)
    elif isinstance(node, list):
        for item in node:
            _rewrite_voices(item)


def to_output_schema(model_cls: type[BaseModel]) -> dict:
    schema = model_cls.model_json_schema()
    _rewrite_voices(schema)
    _clean(schema)
    return schema
