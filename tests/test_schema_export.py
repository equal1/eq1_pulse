"""The committed schema files are current, deterministic, and describe the program object."""

import json
from pathlib import Path

import jsonschema
import pytest

from eq1_pulse.builder import build_program, full_integration, measure, play, square_pulse, var_decl
from eq1_pulse.models import PulseProgram
from eq1_pulse.schema import JSON_SCHEMA_FILE, OPENAPI_FILE, main, schema_files

SCHEMA_DIR = Path(__file__).parent.parent / "schema"


@pytest.mark.parametrize("name", [JSON_SCHEMA_FILE, OPENAPI_FILE])
def test_committed_schema_is_current(name):
    """Regenerating changes nothing: run ``python -m eq1_pulse.schema`` if this fails."""
    committed = (SCHEMA_DIR / name).read_text(encoding="utf-8")
    assert committed == schema_files()[name], f"schema/{name} is stale: run python -m eq1_pulse.schema"


def test_generation_is_deterministic():
    assert schema_files() == schema_files()


def test_check_mode(tmp_path, capsys):
    assert main(["--out", str(tmp_path), "--check"]) == 1
    assert "stale" in capsys.readouterr().err
    assert main(["--out", str(tmp_path)]) == 0
    assert main(["--out", str(tmp_path), "--check"]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {JSON_SCHEMA_FILE, OPENAPI_FILE}


def test_json_schema_root_is_the_program():
    schema = json.loads(schema_files()[JSON_SCHEMA_FILE])
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "urn:eq1-pulse:document:1.0"
    assert schema["title"] == "PulseProgram"
    assert set(schema["properties"]) == {"eq1_pulse", "channels", "durations", "body"}
    assert schema["required"] == ["body"]


def test_openapi_names_the_program():
    openapi = json.loads(schema_files()[OPENAPI_FILE])
    assert openapi["openapi"] == "3.1.0"
    assert openapi["info"]["version"] == "1.0"
    assert "PulseProgram" in openapi["components"]["schemas"]


def test_a_built_program_validates_against_the_exported_schema():
    with build_program() as doc:
        var_decl("iq", "complex", unit="mV")
        play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
        measure("q1_readout", result_var="iq", duration="1us", amplitude="50mV", integration=full_integration())

    schema = json.loads(schema_files()[JSON_SCHEMA_FILE])
    jsonschema.Draft202012Validator(schema).validate(doc.model_dump(mode="json"))


def test_the_schema_requires_a_pulse_s_type():
    """Validation refuses a pulse without its ``pulse_type``, so the published schema does too."""
    case = json.loads((Path(__file__).parent / "corpus" / "invalid" / "pulse_without_pulse_type.json").read_text())
    schema = json.loads(schema_files()[JSON_SCHEMA_FILE])
    assert not jsonschema.Draft202012Validator(schema).is_valid(case["document"])


def test_program_arguments_are_defined_and_exported():
    from eq1_pulse.models import ProgramArguments

    schema = json.loads(schema_files()[JSON_SCHEMA_FILE])
    arguments = ProgramArguments(parameters={"amp": {"mV": 1}}, sweeps=[{"tau": [4, 8]}])

    jsonschema.validate(
        arguments.model_dump(mode="json"), {"$ref": "#/$defs/ProgramArguments", "$defs": schema["$defs"]}
    )


@pytest.mark.parametrize("value", [{"mV": 1}, {"mV": [1, 2]}, {"ns": 4}, 1, 1.5, True])
def test_every_symbol_value_passes_the_exported_schema(value):
    """Branches of the value unions overlap as schemas: a real voltage is also a complex one."""
    schema = json.loads(schema_files()[JSON_SCHEMA_FILE])
    pulse = {
        "pulse_type": "external",
        "function": "lib.shape",
        "duration": {"ns": 4},
        "amplitude": {"mV": 1},
        "params": {"a": value},
    }
    document = {
        "eq1_pulse": "1.0",
        "channels": {"d": {"direction": "out"}},
        "body": [
            {"param_decl": {"name": "p", "dtype": "float", "default": value}},
            {"play": {"channel": "d", "pulse": pulse}},
        ],
    }

    PulseProgram.model_validate(document)
    jsonschema.validate(document, schema)
