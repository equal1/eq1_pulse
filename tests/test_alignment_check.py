"""The alignment lint the example tests use (:mod:`tests.alignment_check`)."""

from eq1_pulse.builder import (
    barrier,
    build_sequence,
    compensate_dc,
    discriminate,
    full_integration,
    if_,
    measure,
    nested_sequence,
    play,
    repeat,
    square_pulse,
    sub_sequence,
    unrolled,
    var_decl,
)

from .alignment_check import unaligned


def _pulse():
    return square_pulse(duration="20ns", amplitude="100mV")


def _measure(channel: str = "readout") -> None:
    measure(channel, result_var="iq", duration="1us", amplitude="30mV", integration=full_integration())


def test_a_measurement_after_a_pulse_on_another_channel_is_reported():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        _measure()
    assert unaligned(seq) == ["measure on 'readout' after a play on 'drive', with no barrier between"]


def test_a_barrier_between_them_aligns_them():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        barrier("drive", "readout")
        _measure()
    assert unaligned(seq) == []


def test_a_loop_aligns_its_channels_at_each_pass_and_at_its_end():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        with repeat(10, var="shot"):
            play("drive", _pulse())
            barrier("drive", "readout")
            _measure()
        play("drive", _pulse())
    assert unaligned(seq) == []


def test_the_operations_of_one_pass_are_not_aligned_by_the_loop():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        with repeat(10, var="shot"):
            play("drive", _pulse())
            _measure()
    assert unaligned(seq) == ["measure on 'readout' after a play on 'drive', with no barrier between"]


def test_a_loop_does_not_align_a_channel_it_does_not_use():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        with repeat(10, var="shot"):
            _measure()
        play("drive", _pulse())
    assert unaligned(seq) == ["play on 'drive' after a measurement on 'readout', with no barrier between"]


def test_the_copies_of_an_unrolled_loop_run_one_after_another():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        for q in unrolled("qubit", ["q1", "q2"]):
            play(f"{q}_drive", _pulse())
            barrier(f"{q}_drive", f"{q}_readout")
            _measure(f"{q}_readout")
    assert unaligned(seq) == []


def test_simultaneous_readouts_are_not_reported():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        _measure("readout_q0")
        _measure("readout_q1")
    assert unaligned(seq) == []


def test_a_branch_on_the_result_waits_for_it():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        var_decl("state", "bool")
        _measure()
        discriminate("state", "iq", threshold="0.5mV")
        with if_("state"):
            play("drive", _pulse())
    assert unaligned(seq) == []


def test_a_sub_sequence_is_walked_inline():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        with sub_sequence():
            _measure()
    assert unaligned(seq) == ["measure on 'readout' after a play on 'drive', with no barrier between"]


def test_a_nested_sequence_block_is_walked_inline():
    @nested_sequence
    def readout() -> None:
        _measure()

    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        readout()
    assert unaligned(seq) == ["measure on 'readout' after a play on 'drive', with no barrier between"]


def test_an_accumulator_reset_aligns_nothing():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        compensate_dc("drive", "readout", duration="reset")
        _measure()
    assert unaligned(seq) == ["measure on 'readout' after a play on 'drive', with no barrier between"]


def test_a_compensation_pulse_aligns_its_channels():
    with build_sequence() as seq:
        var_decl("iq", "complex", unit="mV")
        play("drive", _pulse())
        compensate_dc("drive", "readout", duration="20ns")
        _measure()
    assert unaligned(seq) == []
