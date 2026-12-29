from cmath import pi as π
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from eq1_pulse.models.basic_types import Duration, Frequency, Magnitude, Phase
from eq1_pulse.models.channel_ops import (
    Barrier,
    ChannelOp,
    CompensateDC,
    DemodIntegration,
    FullIntegration,
    Play,
    Record,
    ResetPhase,
    SetFrequency,
    SetPhase,
    ShiftFrequency,
    ShiftPhase,
    Trace,
    Wait,
    WaitForTrigger,
)
from eq1_pulse.models.expressions import BinaryExpr, LiteralExpr, SymbolExpr
from eq1_pulse.models.pulse_types import SquarePulse
from eq1_pulse.models.reference_types import ChannelRef, ExternalRef, VariableRef


def test_barrier_creation():
    barrier = Barrier(ChannelRef("ch1"), ChannelRef("ch2"))
    assert barrier.channels == [ChannelRef("ch1"), ChannelRef("ch2")]

    barrier = Barrier("ch1", "ch2")
    assert barrier.channels == [ChannelRef("ch1"), ChannelRef("ch2")]


def test_wait_operation():
    wait_op = Wait(channels=[ChannelRef("ch1"), ChannelRef("ch2")], duration=Duration(s=10e-9))
    assert wait_op.channels == [ChannelRef("ch1"), ChannelRef("ch2")]
    assert wait_op.duration == Duration(s=10e-9)

    wait_op = Wait(channels=["ch3", "ch4"], duration=Duration(s=15e-9))
    assert wait_op.channels == [ChannelRef("ch3"), ChannelRef("ch4")]
    assert wait_op.duration == Duration(s=15e-9)

    wait_op = Wait("ch1", "ch2", duration={"ns": 10})
    assert wait_op.channels == [ChannelRef("ch1"), ChannelRef("ch2")]
    assert wait_op.duration == Duration(s=10e-9)


def test_play_operation():
    pulse = SquarePulse(duration=Duration(s=20e-9), amplitude={"V": 0.5})
    play = Play(channel="ch1", pulse=pulse, scale_amp=1.0)
    assert play.channel == "ch1"
    assert play.pulse == pulse
    assert play.scale_amp == 1.0


def test_record_operation():
    record = Record(
        channel="ch1", var=VariableRef("result"), duration=Duration(s=100e-9), integration=FullIntegration()
    )
    assert record.channel == "ch1"
    assert record.var.var == "result"
    assert record.integration.integration_type == "full"


def test_demod_integration():
    demod = DemodIntegration(phase=Phase(deg=90), scale_cos=1, scale_sin=-1)
    assert demod.phase == Phase(deg=90)
    assert demod.scale_cos == 1
    assert demod.scale_sin == -1


def test_set_frequency():
    set_freq = SetFrequency(channel="ch1", frequency=Frequency(Hz=5e6))
    assert set_freq.channel == "ch1"
    assert set_freq.frequency == Frequency(Hz=5e6)


def test_shift_frequency():
    shift_freq = ShiftFrequency(channel="ch1", frequency=Frequency(Hz=5e6))
    assert shift_freq.channel == "ch1"
    assert shift_freq.frequency == Frequency(Hz=5e6)


def test_barrier_json_serialization():
    barrier = Barrier("ch1", "ch2")
    barrier_json = barrier.model_dump_json()
    barrier_loaded = Barrier.model_validate_json(barrier_json)
    assert barrier_loaded == barrier


def test_wait_json_serialization():
    wait = Wait("ch1", "ch2", duration=Duration(s=10e-9))
    wait_json = wait.model_dump_json()
    wait_loaded = Wait.model_validate_json(wait_json)
    assert wait_loaded == wait


def test_invalid_play_validation():
    with pytest.raises(ValidationError):
        Play(channel="ch1", pulse=None)  # type: ignore[arg-type]


def test_trace_operation():
    trace = Trace(channel="ch1", key="adc", duration=Duration(s=1e-6))
    assert trace.channel == "ch1"
    assert trace.key == "adc"
    assert (trace.dtype, trace.unit, trace.mode, trace.fold) == ("float", "V", None, [])


def test_compensate_dc():
    comp = CompensateDC(channels=["ch1"], duration=Duration(s=50e-9), max_amp=Magnitude(V=0.5))
    assert comp.channels == ["ch1"]
    assert isinstance(comp.duration, Duration)
    assert comp.duration.ns == 50
    assert isinstance(comp.max_amp, Magnitude)
    assert comp.max_amp.V == 0.5

    # Test reset case
    reset_comp = CompensateDC(channels=["ch1"], duration="reset")
    assert reset_comp.duration == "reset"


def test_compensate_dc_alt():
    comp = CompensateDC("ch1", duration={"ns": 50}, max_amp={"V": 0.5})
    assert comp.channels == ["ch1"]
    assert isinstance(comp.duration, Duration)
    assert comp.duration.ns == 50
    assert isinstance(comp.max_amp, Magnitude)
    assert comp.max_amp.V == 0.5

    # Test reset case
    reset_comp = CompensateDC(channels=["ch1"], duration="reset")
    assert reset_comp.duration == "reset"


def test_compensate_dc_reset_and_auto():
    assert CompensateDC("ch1", duration="reset").model_dump(mode="json") == {
        "dc_comp": {"channels": ["ch1"], "duration": "reset"}
    }
    auto = CompensateDC("ch1", duration="auto", max_amp={"mV": 150})
    assert auto.model_dump(mode="json") == {
        "dc_comp": {"channels": ["ch1"], "duration": "auto", "max_amp": {"mV": 150}}
    }
    assert CompensateDC.model_validate(auto.model_dump(mode="json")) == auto


def test_compensate_dc_none_is_no_longer_a_reset():
    with pytest.raises(ValidationError):
        CompensateDC("ch1", duration=None)  # type: ignore[call-overload]


def test_compensate_dc_auto_needs_max_amp():
    with pytest.raises(ValidationError, match="'auto' duration is the shortest one within max_amp"):
        CompensateDC("ch1", duration="auto")


def test_compensate_dc_reset_takes_nothing_else():
    with pytest.raises(ValidationError, match="a 'reset' plays nothing"):
        CompensateDC("ch1", duration="reset", max_amp={"mV": 150})


def test_compensate_dc_several_channels():
    comp = CompensateDC("p1", "p2", duration={"ns": 200}, max_amp={"mV": 150})
    assert comp.model_dump(mode="json")["dc_comp"]["channels"] == ["p1", "p2"]
    assert CompensateDC.model_validate(comp.model_dump(mode="json")) == comp


def test_compensate_dc_needs_a_channel():
    with pytest.raises(ValidationError, match="at least one channel"):
        CompensateDC(channels=[], duration="reset")


def test_compensate_dc_names_each_channel_once():
    with pytest.raises(ValidationError, match="names a channel twice"):
        CompensateDC("p1", "p1", duration="reset")


def test_compensate_dc_var():
    comp = CompensateDC("ch1", duration={"var": "dur"}, max_amp={"V": 0.5})
    assert comp.channels == ["ch1"]
    assert isinstance(comp.duration, VariableRef)
    assert comp.duration.var == "dur"
    assert isinstance(comp.max_amp, Magnitude)
    assert comp.max_amp.V == 0.5


def test_phase_operations():
    set_phase = SetPhase(channel="ch1", phase=Phase(rad=0.25 * π))
    assert set_phase.channel == "ch1"
    assert set_phase.phase == Phase(rad=0.25 * π)

    shift_phase = ShiftPhase(channel="ch1", phase=Phase(rad=0.1 * π))
    assert shift_phase.channel == "ch1"
    assert shift_phase.phase == Phase(rad=0.1 * π)


def test_record_with_demod_validation():
    record_dict = {
        "record": {
            "channel": "ch1",
            "var": "result",
            "duration": {"s": 100e-9},
            "integration": {"integration_type": "demod", "phase": {"deg": 45}},
        }
    }
    record: Any = TypeAdapter(ChannelOp).validate_python(record_dict)
    assert isinstance(record, Record)
    assert isinstance(record.integration, DemodIntegration)
    assert record.integration.phase == Phase(deg=45)


def test_record_with_demod_serialization():
    original = Record(
        channel="ch1",
        var=VariableRef("result"),
        duration=Duration(s=100e-9),
        integration=DemodIntegration(phase=Phase(deg=45)),
    )
    serialized = original.model_dump_json()
    deserialized: Any = TypeAdapter(ChannelOp).validate_json(serialized)
    assert isinstance(deserialized, Record)
    assert deserialized == original


def test_trace_has_no_integration():
    # A trace is the raw samples; integration over a window is record's.
    with pytest.raises(ValidationError):
        TypeAdapter(ChannelOp).validate_python(
            {
                "trace": {
                    "channel": "ch1",
                    "key": "adc",
                    "duration": {"s": 1e-6},
                    "integration": {"integration_type": "full"},
                }
            }
        )


def test_trace_folds_with_a_mode():
    trace = Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), mode="average", fold=["shot"])
    assert (trace.mode, trace.fold) == ("average", ["shot"])
    with pytest.raises(ValidationError, match="'fold' names \\['shot'\\], so 'mode' must say how they are folded"):
        Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), fold=["shot"])
    with pytest.raises(ValidationError, match="'mode' 'last' folds the loops 'fold' names, and it names none"):
        Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), mode="last")
    with pytest.raises(ValidationError):
        Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), mode="count", fold=["shot"])  # type: ignore[arg-type]


def test_trace_validation():
    trace_dict = {
        "trace": {
            "channel": "ch1",
            "key": "adc",
            "duration": {"s": 1e-6},
            "dtype": "complex",
            "unit": "mV",
            "mode": "last",
            "fold": ["attempt"],
        }
    }
    trace: Any = TypeAdapter(ChannelOp).validate_python(trace_dict)
    assert isinstance(trace, Trace)
    assert (trace.dtype, trace.unit, trace.mode) == ("complex", "mV", "last")
    assert trace.model_dump(mode="json") == trace_dict


def test_trace_serialization():
    original = Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), time_of_flight=Duration(ns=0))
    serialized = original.model_dump_json()
    deserialized: Any = TypeAdapter(ChannelOp).validate_json(serialized)
    assert isinstance(deserialized, Trace)
    assert deserialized == original


@pytest.mark.parametrize("field", [{"unit": "Hz"}, {"unit": "mV/s"}, {"dtype": "int"}, {"dtype": "bool"}])
def test_trace_unit_is_a_voltage_and_dtype_float_or_complex(field):
    with pytest.raises(ValidationError):
        Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), **field)


def test_wait_duration_accepts_external_ref():
    wait_op = Wait("ch1", "ch2", duration=ExternalRef(ext="q0.dur"))
    assert isinstance(wait_op.duration, ExternalRef)
    assert wait_op.duration.ext == "q0.dur"


def test_play_cond_and_scale_amp_accept_external_ref():
    pulse = SquarePulse(duration=Duration(s=20e-9), amplitude={"V": 0.5})
    play = Play(channel="ch1", pulse=pulse, scale_amp=ExternalRef(ext="q0.scale"), cond=ExternalRef(ext="q0.cond"))
    assert isinstance(play.scale_amp, ExternalRef)
    assert isinstance(play.cond, ExternalRef)


def test_set_frequency_accepts_external_ref():
    set_freq = SetFrequency(channel="ch1", frequency=ExternalRef(ext="q0.freq"))
    assert isinstance(set_freq.frequency, ExternalRef)


def test_phase_operations_accept_external_ref():
    set_phase = SetPhase(channel="ch1", phase=ExternalRef(ext="q0.phase"))
    assert isinstance(set_phase.phase, ExternalRef)


def test_record_duration_accepts_external_ref():
    record = Record(
        channel="ch1", var=VariableRef("result"), duration=ExternalRef(ext="q0.dur"), integration=FullIntegration()
    )
    assert isinstance(record.duration, ExternalRef)


def test_compensate_dc_accepts_external_ref():
    comp = CompensateDC("ch1", duration=ExternalRef(ext="q0.dur"))
    assert isinstance(comp.duration, ExternalRef)


def test_record_var_rejects_external_ref():
    with pytest.raises(ValidationError):
        Record(
            channel="ch1",
            var=ExternalRef(ext="q0"),  # type: ignore[arg-type]
            duration=Duration(s=100e-9),
            integration=FullIntegration(),
        )


def test_trace_has_no_var():
    with pytest.raises(ValidationError):
        TypeAdapter(ChannelOp).validate_python(
            {"trace": {"channel": "ch1", "var": "raw", "key": "adc", "duration": {"s": 1e-6}}}
        )


def test_record_time_of_flight_accepts_variable_and_external_ref():
    record = Record(
        channel="ch1",
        var=VariableRef("result"),
        duration=Duration(s=100e-9),
        integration=FullIntegration(),
        time_of_flight=VariableRef("tof"),
    )
    assert isinstance(record.time_of_flight, VariableRef)

    record = Record(
        channel="ch1",
        var=VariableRef("result"),
        duration=Duration(s=100e-9),
        integration=FullIntegration(),
        time_of_flight=ExternalRef(ext="q0.tof"),
    )
    assert isinstance(record.time_of_flight, ExternalRef)

    # Still accepts its literal form.
    record = Record(
        channel="ch1",
        var=VariableRef("result"),
        duration=Duration(s=100e-9),
        integration=FullIntegration(),
        time_of_flight=Duration(ns=20),
    )
    assert isinstance(record.time_of_flight, Duration)


def test_trace_time_of_flight_accepts_variable_and_external_ref():
    trace = Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), time_of_flight=VariableRef("tof"))
    assert isinstance(trace.time_of_flight, VariableRef)

    trace = Trace(channel="ch1", key="adc", duration=Duration(s=1e-6), time_of_flight=ExternalRef(ext="q0.tof"))
    assert isinstance(trace.time_of_flight, ExternalRef)


def test_compensate_dc_max_amp_accepts_variable_and_external_ref():
    comp = CompensateDC("ch1", duration=Duration(s=50e-9), max_amp=VariableRef("amp"))
    assert isinstance(comp.max_amp, VariableRef)

    comp = CompensateDC("ch1", duration=Duration(s=50e-9), max_amp=ExternalRef(ext="q0.max_amp"))
    assert isinstance(comp.max_amp, ExternalRef)

    # Still accepts its literal form.
    comp = CompensateDC("ch1", duration=Duration(s=50e-9), max_amp=Magnitude(V=0.5))
    assert isinstance(comp.max_amp, Magnitude)


def test_demod_integration_phase_accepts_variable_and_external_ref():
    demod = DemodIntegration(phase=VariableRef("phi"))
    assert isinstance(demod.phase, VariableRef)

    demod = DemodIntegration(phase=ExternalRef(ext="q0.phase"))
    assert isinstance(demod.phase, ExternalRef)


def test_demod_integration_scale_cos_sin_accept_variable_and_external_ref():
    demod = DemodIntegration(scale_cos=VariableRef("sc"), scale_sin=ExternalRef(ext="q0.ss"))
    assert isinstance(demod.scale_cos, VariableRef)
    assert isinstance(demod.scale_sin, ExternalRef)


def test_demod_integration_scale_cos_sin_default_still_elided():
    """Widening scale_cos/scale_sin to accept a SymbolRef must not perturb LeanModel's default elision."""
    demod = DemodIntegration()
    assert demod.model_dump() == {"integration_type": "demod"}


def test_wait_for_trigger_creation():
    wait_for_trigger = WaitForTrigger(channel="ch1")
    assert wait_for_trigger.channel == "ch1"

    wait_for_trigger = WaitForTrigger(channel=ChannelRef("ch1"))
    assert wait_for_trigger.channel == ChannelRef("ch1")


def test_wait_for_trigger_json_serialization():
    wait_for_trigger = WaitForTrigger(channel="ch1")
    wait_for_trigger_json = wait_for_trigger.model_dump_json()
    wait_for_trigger_loaded = WaitForTrigger.model_validate_json(wait_for_trigger_json)
    assert wait_for_trigger_loaded == wait_for_trigger


def test_wait_for_trigger_discriminates_in_channel_op():
    document = {"wait_for_trigger": {"channel": "ch1"}}
    op: Any = TypeAdapter(ChannelOp).validate_python(document)
    assert isinstance(op, WaitForTrigger)
    assert op.channel == "ch1"


def test_wait_duration_accepts_expression():
    """``Wait.duration`` accepts an ``Expression``, not just a bare ``SymbolRef``."""
    duration = BinaryExpr(binary_op="+", lhs=SymbolExpr(symbol=VariableRef("d")), rhs=LiteralExpr(value={"ns": 10}))
    wait_op = Wait("ch1", "ch2", duration=duration)
    assert isinstance(wait_op.duration, BinaryExpr)

    document = wait_op.model_dump()
    reloaded: Any = TypeAdapter(ChannelOp).validate_python(document)
    assert isinstance(reloaded, Wait)
    assert isinstance(reloaded.duration, BinaryExpr)


class TestResetPhase:
    ADAPTER: TypeAdapter[Any] = TypeAdapter(ChannelOp)

    def test_every_channel_is_the_bare_tag(self):
        op = ResetPhase()
        assert op.channels == []
        assert op.duration is None
        assert self.ADAPTER.dump_python(op, mode="json") == "reset_phase"
        assert self.ADAPTER.validate_python("reset_phase") == op

    def test_listed_channels_and_duration_round_trip(self):
        wire = {"reset_phase": {"channels": ["q1_drive", "q2_drive"], "duration": {"ns": 8}}}
        op = self.ADAPTER.validate_python(wire)
        assert isinstance(op, ResetPhase)
        assert op.channels == [ChannelRef("q1_drive"), ChannelRef("q2_drive")]
        assert op.duration == Duration(ns=8)
        assert self.ADAPTER.dump_python(op, mode="json") == wire

    def test_positional_channels(self):
        assert ResetPhase("q1", "q2").channels == [ChannelRef("q1"), ChannelRef("q2")]

    def test_duration_may_be_a_variable(self):
        op = ResetPhase("q1", duration=VariableRef("t"))
        assert op.duration == VariableRef("t")

    def test_a_channel_named_twice_is_refused(self):
        with pytest.raises(ValidationError, match="twice"):
            ResetPhase("q1", "q1")

    def test_a_negative_duration_is_refused(self):
        with pytest.raises(ValidationError):
            ResetPhase("q1", duration={"ns": -8})


class TestFrequencyDuration:
    ADAPTER: TypeAdapter[Any] = TypeAdapter(ChannelOp)

    @pytest.mark.parametrize("tag", ["set_frequency", "shift_frequency"])
    def test_without_duration_writes_none(self, tag: str):
        wire = {tag: {"channel": "q", "frequency": {"MHz": 1}}}
        op = self.ADAPTER.validate_python(wire)
        assert op.duration is None
        assert self.ADAPTER.dump_python(op, mode="json") == wire

    @pytest.mark.parametrize("tag", ["set_frequency", "shift_frequency"])
    def test_with_duration_round_trips(self, tag: str):
        wire = {tag: {"channel": "q", "frequency": {"GHz": 5.1}, "duration": {"ns": 4}}}
        op = self.ADAPTER.validate_python(wire)
        assert op.duration == Duration(ns=4)
        assert self.ADAPTER.dump_python(op, mode="json") == wire


def test_compensate_dc_with_ramps():
    """The ramps are part of the duration, may fill it, and round-trip."""
    comp = CompensateDC("ch1", duration={"ns": 40}, rise_time={"ns": 10}, fall_time={"ns": 30})
    dumped = comp.model_dump(mode="json")
    assert dumped == {
        "dc_comp": {"channels": ["ch1"], "duration": {"ns": 40}, "rise_time": {"ns": 10}, "fall_time": {"ns": 30}}
    }
    assert CompensateDC.model_validate(dumped) == comp


def test_compensate_dc_ramps_that_fill_the_duration_across_units():
    """0.1 us + 0.2 us is a rounding step past 0.3 us, and fits it."""
    ramps = {"duration": {"us": 0.3}, "rise_time": {"us": 0.1}, "fall_time": {"us": 0.2}}
    CompensateDC.model_validate({"dc_comp": {"channels": ["ch1"], **ramps}})
    SquarePulse.model_validate({"pulse_type": "square", "amplitude": {"mV": 1}, **ramps})


def test_compensate_dc_ramps_longer_than_the_duration_are_refused():
    with pytest.raises(ValidationError, match="may not exceed it"):
        CompensateDC("ch1", duration={"ns": 40}, rise_time={"ns": 20}, fall_time={"ns": 21})
