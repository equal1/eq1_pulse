"""The ``x-eq1-*`` marks: derived from annotations, and present wherever the exported schema needs them."""

import json
from collections.abc import Iterator
from typing import Any

import pytest

from eq1_pulse.models.basic_types import Amplitude, Duration, Frequency, Phase
from eq1_pulse.models.expressions import ValueRef
from eq1_pulse.models.reference_types import ChannelTarget, ExternalRef, SymbolRef, VarName
from eq1_pulse.models.schema_marks import DIMENSION_KEY, RESOURCE_KEY, STAGE_KEY, field_marks
from eq1_pulse.schema import JSON_SCHEMA_FILE, schema_files

QUANTITY_DEFS = {
    "Duration": "time",
    "Time": "time",
    "Frequency": "frequency",
    "Phase": "angle",
    "Angle": "angle",
    "Voltage": "voltage",
    "ComplexVoltage": "voltage",
    "Amplitude": "voltage",
    "Threshold": "voltage",
    "Magnitude": "voltage",
}


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (Duration | ValueRef, {DIMENSION_KEY: "time", STAGE_KEY: "run"}),
        (Frequency | ValueRef, {DIMENSION_KEY: "frequency", STAGE_KEY: "run"}),
        (Phase, {DIMENSION_KEY: "angle"}),
        (Amplitude | ValueRef | None, {DIMENSION_KEY: "voltage", STAGE_KEY: "run"}),
        (ChannelTarget, {RESOURCE_KEY: "channel", STAGE_KEY: "bind"}),
        (list[ChannelTarget], {RESOURCE_KEY: "channel", STAGE_KEY: "bind"}),
        (int | ValueRef, {DIMENSION_KEY: "none", STAGE_KEY: "run"}),
        (Duration | ExternalRef, {DIMENSION_KEY: "time", STAGE_KEY: "bind"}),
        (SymbolRef, {STAGE_KEY: "run"}),
        (VarName, {}),
        (int, {}),
        (str, {}),
    ],
)
def test_field_marks(annotation, expected):
    assert field_marks(annotation) == expected


def _properties(node: Any, path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield every object property schema in *node*, with a readable path."""
    if isinstance(node, dict):
        for name, prop in node.get("properties", {}).items():
            if isinstance(prop, dict):
                yield f"{path}.{name}", prop
        for key, value in node.items():
            yield from _properties(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _properties(value, f"{path}[{index}]")


def _refs(node: Any) -> set[str]:
    """The definition names *node* references, through unions and arrays but not into definitions."""
    if isinstance(node, dict):
        found = {node["$ref"].rsplit("/", 1)[-1]} if "$ref" in node else set()
        for key in ("anyOf", "oneOf", "allOf", "items", "additionalProperties"):
            if key in node:
                found |= _refs(node[key])
        return found
    if isinstance(node, list):
        return set().union(*(_refs(item) for item in node))
    return set()


@pytest.fixture(scope="module")
def exported() -> dict[str, Any]:
    schema: dict[str, Any] = json.loads(schema_files()[JSON_SCHEMA_FILE])
    return schema


def test_every_quantity_field_has_its_dimension(exported):
    unmarked = []
    for path, prop in _properties(exported):
        dimensions = {QUANTITY_DEFS[ref] for ref in _refs(prop) if ref in QUANTITY_DEFS}
        if len(dimensions) == 1 and prop.get(DIMENSION_KEY) != dimensions.pop():
            unmarked.append(path)
    assert not unmarked


def test_every_channel_field_is_a_channel_resource(exported):
    unmarked = [
        path
        for path, prop in _properties(exported)
        if _refs(prop) & {"ChannelRef", "ChannelTarget"} and prop.get(RESOURCE_KEY) != "channel"
    ]
    assert not unmarked


def test_every_reference_field_has_a_stage(exported):
    unmarked = [
        path
        for path, prop in _properties(exported)
        if _refs(prop) & {"ValueRef", "SymbolRef", "ExternalRef"} and STAGE_KEY not in prop
    ]
    assert not unmarked


def test_mark_values_are_from_their_sets(exported):
    allowed = {
        RESOURCE_KEY: {"channel", "stream"},
        DIMENSION_KEY: {"time", "frequency", "voltage", "angle", "none"},
        STAGE_KEY: {"compile", "bind", "run"},
    }
    found: dict[str, set[str]] = {key: set() for key in allowed}
    for _, prop in _properties(exported):
        for key in allowed:
            if key in prop:
                found[key].add(prop[key])
    for key, values in found.items():
        assert values <= allowed[key], key
    assert found[RESOURCE_KEY] == {"channel", "stream"}


def test_the_store_key_is_a_stream(exported):
    store = exported["$defs"]["Store"]["properties"]["store"]["properties"]
    assert store["key"][RESOURCE_KEY] == "stream"


def test_external_params_have_no_dimension(exported):
    params = exported["$defs"]["ExternalPulse"]["properties"]["params"]
    assert DIMENSION_KEY not in params
    assert params[STAGE_KEY] == "run"


def test_max_passes_is_known_before_the_run(exported):
    loop = exported["$defs"]["While"]["properties"]["while"]["properties"]
    assert loop["max_passes"][STAGE_KEY] == "bind"


def test_a_repeat_needs_a_var_in_the_schema(exported):
    loop = exported["$defs"]["Repetition"]["properties"]["repeat"]
    assert "var" in loop["required"]
