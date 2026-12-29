"""The document object: version, channel declarations, and the builder that fills them in."""

import pytest
from pydantic import ValidationError

from eq1_pulse.builder import (
    build_program,
    ext,
    extern_decl,
    external_block,
    full_integration,
    measure,
    play,
    record,
    reset_phase,
    set_frequency,
    square_pulse,
    var_decl,
    wait,
)
from eq1_pulse.models import FORMAT_VERSION, ChannelDirection, DurationPolicy, PulseProgram
from eq1_pulse.models.basic_types import op_tag_of
from eq1_pulse.utilities.openapi_generator import get_all_pydantic_models


def _readout_program() -> PulseProgram:
    with build_program() as doc:
        var_decl("iq", "complex", unit="mV")
        play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
        measure("q1_readout", result_var="iq", duration="1us", amplitude="50mV", integration=full_integration())
    return doc


class TestBuildProgram:
    def test_directions_are_inferred(self):
        doc = _readout_program()
        assert {name: decl.direction for name, decl in doc.channels.items()} == {
            "q1_drive": ChannelDirection.Out,
            "q1_readout": ChannelDirection.InOut,
        }

    def test_input_only_channel(self):
        with build_program() as doc:
            var_decl("iq", "complex", unit="mV")
            record("q1_acq", "iq", duration="1us", integration=full_integration())
        assert doc.channels["q1_acq"].direction is ChannelDirection.In

    def test_channel_needing_no_direction_is_out(self):
        with build_program() as doc:
            wait("q2_drive", duration="10ns")
            set_frequency("q3_drive", "5GHz")
        assert doc.channels["q2_drive"].direction is ChannelDirection.Out
        assert doc.channels["q3_drive"].direction is ChannelDirection.Out

    def test_explicit_declarations_add_and_widen(self):
        with build_program(channels={"q1_drive": "inout", "spare": "in"}) as doc:
            play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
        assert doc.channels["q1_drive"].direction is ChannelDirection.InOut
        assert doc.channels["spare"].direction is ChannelDirection.In

    def test_explicit_declaration_too_narrow_is_refused(self):
        with pytest.raises(ValueError, match="declared 'in' but an operation needs it 'out'"):
            with build_program(channels={"q1_drive": "in"}):
                play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))

    def test_external_block_channels_are_declared(self):
        with build_program() as doc:
            external_block("q1_drive", "q1_readout", program="cal.mixer", duration="1us")
        assert set(doc.channels) == {"q1_drive", "q1_readout"}

    def test_external_names_with_numeric_segments_round_trip(self):
        with build_program() as doc:
            extern_decl("qubits.0.f01", "float", unit="GHz")
            set_frequency("q0_drive", ext("qubits.0.f01"))
        text = doc.model_dump_json()
        assert text.count('"qubits.0.f01"') == 2
        assert PulseProgram.model_validate_json(text) == doc

    def test_version_is_written(self):
        assert _readout_program().eq1_pulse == FORMAT_VERSION == "1.0"


class TestProgramValidation:
    def test_round_trip(self):
        doc = _readout_program()
        wire = doc.model_dump(mode="json")
        assert list(wire) == ["eq1_pulse", "channels", "body"]
        assert wire["channels"]["q1_drive"] == {"direction": "out"}
        assert PulseProgram.model_validate(wire) == doc

    def test_durations_default_to_round_and_are_not_written(self):
        doc = PulseProgram.model_validate({"eq1_pulse": "1.0", "channels": {}, "body": []})
        assert doc.durations is DurationPolicy.ROUND
        assert "durations" not in doc.model_dump(mode="json")

    def test_exact_durations_round_trip(self):
        wire = {"eq1_pulse": "1.0", "channels": {}, "durations": "exact", "body": []}
        doc = PulseProgram.model_validate(wire)
        assert doc.durations is DurationPolicy.EXACT
        assert doc.model_dump(mode="json") == wire

    def test_unknown_durations_policy_is_refused(self):
        with pytest.raises(ValidationError, match="'round' or 'exact'"):
            PulseProgram.model_validate({"eq1_pulse": "1.0", "durations": "nearest", "body": []})

    def test_builder_writes_exact_durations(self):
        with build_program(durations="exact") as doc:
            wait("q1_drive", duration="20500ps")
        assert doc.model_dump(mode="json")["durations"] == "exact"

    def test_reset_phase_needs_no_direction(self):
        with build_program() as doc:
            var_decl("iq", "complex", unit="mV")
            reset_phase("q1_drive", "q1_readout")
            play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
            record("q1_readout", "iq", duration="1us", integration=full_integration())
        assert doc.channels["q1_drive"].direction is ChannelDirection.Out
        assert doc.channels["q1_readout"].direction is ChannelDirection.In

    def test_reset_phase_names_declared_channels(self):
        with pytest.raises(ValidationError, match="not declared"):
            PulseProgram.model_validate({"eq1_pulse": "1.0", "body": [{"reset_phase": {"channels": ["q9"]}}]})

    def test_bare_sequence_is_refused(self):
        with pytest.raises(ValidationError, match="a bare operation sequence is not a program; wrap it"):
            PulseProgram.model_validate([])

    @pytest.mark.parametrize(
        ("version", "message"),
        [("2.0", "is not supported"), ("0.9", "is not supported"), ("1.1", "is newer than")],
    )
    def test_unsupported_versions_are_refused(self, version, message):
        with pytest.raises(ValidationError, match=message):
            PulseProgram.model_validate({"eq1_pulse": version, "body": []})

    @pytest.mark.parametrize("version", ["1", "1.0.0", "v1.0", ""])
    def test_malformed_versions_are_refused(self, version):
        with pytest.raises(ValidationError):
            PulseProgram.model_validate({"eq1_pulse": version, "body": []})

    def test_undeclared_channel_is_refused(self):
        wire = _readout_program().model_dump(mode="json")
        del wire["channels"]["q1_drive"]
        with pytest.raises(ValidationError, match="channel 'q1_drive' is used but not declared"):
            PulseProgram.model_validate(wire)

    @pytest.mark.parametrize(
        ("channel", "direction", "needed"),
        [("q1_drive", "in", "out"), ("q1_readout", "out", "inout"), ("q1_readout", "in", "inout")],
    )
    def test_direction_mismatch_is_refused(self, channel, direction, needed):
        wire = _readout_program().model_dump(mode="json")
        wire["channels"][channel] = {"direction": direction}
        with pytest.raises(ValidationError, match=f"declared '{direction}' but an operation needs it '{needed}'"):
            PulseProgram.model_validate(wire)

    def test_unused_declared_channel_is_allowed(self):
        wire = _readout_program().model_dump(mode="json")
        wire["channels"]["spare"] = {"direction": "inout"}
        assert "spare" in PulseProgram.model_validate(wire).channels

    def test_unknown_direction_is_refused(self):
        wire = _readout_program().model_dump(mode="json")
        wire["channels"]["q1_drive"] = {"direction": "both"}
        with pytest.raises(ValidationError):
            PulseProgram.model_validate(wire)


class TestDottedOperationNames:
    """1.0 reserves dotted ``op_type`` names for extensions (F22) and refuses them."""

    def test_no_core_operation_name_has_a_dot(self):
        tags = [tag for model in get_all_pydantic_models() if (tag := _tag(model)) is not None]
        assert tags, "found no operation models"
        assert not [tag for tag in tags if "." in tag]

    def test_dotted_operation_is_refused(self):
        with pytest.raises(ValidationError, match=r"acme\.foo"):
            PulseProgram.model_validate({"eq1_pulse": "1.0", "body": [{"acme.foo": {"channel": "q1_drive"}}]})


def _tag(model):
    wire_tag = getattr(model, "_wire_tag", None)
    if wire_tag is None or getattr(model, "_wire_tag_source_", None) != "op_type":
        return None
    tag = wire_tag()
    assert tag is None or op_tag_of(tag) == tag
    return tag
