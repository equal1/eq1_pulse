"""The strict block (F4): timing exactly as written, an aligned start, any contents."""

import re

import pytest

from eq1_pulse.builder import (
    barrier,
    build_document,
    build_sequence,
    for_,
    full_integration,
    if_,
    play,
    record,
    repeat,
    square_pulse,
    step_pulse,
    store,
    strict,
    sweep,
    sweep_decl,
    var,
    var_decl,
    wait,
)
from eq1_pulse.models import Document
from eq1_pulse.models.arguments import ProgramArguments
from eq1_pulse.models.sequence import OpSequence, Strict
from eq1_pulse.utilities.check_arguments import check_arguments


def _readout() -> None:
    play("ro_out", square_pulse(duration="2us", amplitude="50mV"))
    wait("ro_in", duration="200ns")
    record("ro_in", "s", duration="1.6us", integration=full_integration())


class TestWireForm:
    def test_a_strict_block_is_a_single_key_object_holding_its_body(self):
        block = Strict(body=OpSequence([]))
        assert block.model_dump(mode="json") == {"strict": {"body": []}}

    def test_round_trips_inside_a_document(self):
        with build_document() as doc:
            var_decl("s", "bool")
            with strict():
                _readout()
        wire = doc.model_dump(mode="json")
        assert [next(iter(op)) for op in wire["body"][1]["strict"]["body"]] == ["play", "wait", "record"]
        assert Document.model_validate(wire) == doc

    def test_strict_blocks_nest(self):
        with build_sequence() as seq:
            with strict() as outer:
                with strict() as inner:
                    wait("g", duration="10ns")
        assert seq.items == [outer]
        assert outer.body.items == [inner]


class TestContents:
    """Anything may sit inside; a consumer refuses what it cannot keep gapless."""

    def test_barriers_loops_conditionals_and_ramps_are_accepted(self):
        with build_document():
            var_decl("s", "bool")
            with strict():
                barrier("g1", "g2", "ro_out", "ro_in")
                play("g1", step_pulse(duration="40ns", amplitude="120mV", ramp_time="20ns"))
                with repeat(4, var="k"):
                    play("g2", square_pulse(duration="20ns", amplitude="10mV"))
                _readout()
                with if_(var("s")):
                    play("g1", step_pulse(duration="16ns", amplitude=0, ramp_time="16ns"))

    def test_strict_needs_a_sequence_context(self):
        with pytest.raises(RuntimeError, match=re.escape("strict()")):
            with strict():
                pass


class TestTransparent:
    """A strict block is neither a loop nor a branch: the result rules see through it."""

    def test_a_store_inside_keeps_the_enclosing_axes(self):
        with build_document():
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                with strict():
                    _readout()
                    store("p", "s", mode="average", fold=["shot"])

    def test_a_store_inside_is_not_on_a_conditional_path(self):
        with build_document():
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                with strict():
                    _readout()
                store("p", "s")

    def test_two_stores_of_one_key_are_still_one_pass(self):
        with pytest.raises(ValueError, match=re.escape("store 'p' is written twice in one pass of its axes")):
            with build_document():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    with strict():
                        store("p", "s")
                    store("p", "s")

    def test_channels_inside_are_declared(self):
        with build_document() as doc:
            var_decl("s", "bool")
            with strict():
                _readout()
        assert {name: decl.direction for name, decl in doc.channels.items()} == {"ro_out": "out", "ro_in": "in"}

    def test_a_sweep_iterated_inside_is_read_and_gathered(self):
        with build_document() as doc:
            sweep_decl("vg", "float", unit="mV")
            var_decl("v", "float", unit="mV")
            with strict():
                with for_("v", sweep("vg")):
                    play("g", step_pulse(duration="40ns", amplitude=var("v")))
        payload = {"sweeps": [{"vg": {"start": 0, "stop": 1, "num": 5}}]}
        assert check_arguments(doc.body, ProgramArguments.model_validate(payload)) == []
