"""The result rules a document checks: loops as axes, folding, arrays, one key on several paths, sweeps."""

import re

import pytest

from eq1_pulse.builder import (
    assign,
    break_,
    build_program,
    discriminate,
    else_,
    expr,
    ext,
    extern_decl,
    external_pulse,
    for_,
    full_integration,
    if_,
    indices,
    len_,
    measure,
    measure_trace,
    param_decl,
    play,
    record,
    repeat,
    step_pulse,
    store,
    sub_sequence,
    sweep,
    sweep_decl,
    trace,
    unrolled,
    var,
    var_decl,
    wait,
    while_,
)
from eq1_pulse.models import PulseProgram
from eq1_pulse.models.channel_ops import Wait
from eq1_pulse.models.sequence import Repetition, Unrolled


def _refused(match: str):
    return pytest.raises(ValueError, match=re.escape(match))


class TestTheReadoutExample:
    """The example the 1.0 draft gives for results, loops and axes."""

    def test_builds_and_round_trips(self):
        with build_program() as doc:
            sweep_decl("vg", "float", unit="mV")
            var_decl("v", "float", unit="mV")
            var_decl("iq", "complex", unit="mV")
            var_decl("s", "bool")
            with repeat(1000, var="shot"):
                with for_("v", sweep("vg"), order="zigzag"):
                    play("p1", step_pulse(duration="40ns", amplitude=var("v")))
                    measure(
                        "q1_readout",
                        result_var="iq",
                        duration="1us",
                        amplitude="50mV",
                        integration=full_integration(),
                        time_of_flight="200ns",
                    )
                    discriminate("s", "iq", threshold="0.1mV")
                    store("iq_avg", "iq", mode="average", fold=["shot"])
                    store("shots", "s")

        wire = doc.model_dump(mode="json")
        loop = wire["body"][4]["repeat"]
        assert (loop["count"], loop["var"]) == (1000, "shot")
        inner = loop["body"][0]["for"]
        assert inner["order"] == "zigzag"
        assert inner["body"][1]["measure"]["time_of_flight"] == {"ns": 200}
        assert inner["body"][3] == {"store": {"key": "iq_avg", "source": "iq", "mode": "average", "fold": ["shot"]}}
        assert inner["body"][4] == {"store": {"key": "shots", "source": "s"}}
        assert PulseProgram.model_validate(wire) == doc


class TestAxes:
    def test_nested_loops_may_not_share_an_axis(self):
        with _refused("axis 'i' is used by two nested loops"):
            with build_program():
                with repeat(2, var="i"):
                    with repeat(2, var="j", axis="i"):
                        pass

    def test_sibling_loops_may_share_an_axis(self):
        with build_program():
            with repeat(2, var="i"):
                pass
            with repeat(3, var="i"):
                pass

    def test_an_explicit_axis_may_not_take_another_variables_name(self):
        with _refused("axis 'x' is the name of a variable"):
            with build_program():
                var_decl("x", "int")
                with repeat(2, var="i", axis="x"):
                    pass

    def test_a_zipped_loop_needs_an_axis(self):
        with pytest.raises(ValueError, match="give it an 'axis'"):
            with build_program():
                var_decl("a", "int")
                var_decl("b", "int")
                with for_(["a", "b"], [range(3), range(3)]):
                    pass

    def test_a_zipped_loop_with_an_axis(self):
        with build_program() as doc:
            var_decl("a", "int")
            var_decl("b", "int")
            with for_(["a", "b"], [range(3), range(3)], axis="ab"):
                pass
        assert doc.model_dump(mode="json")["body"][2]["for"]["axis"] == "ab"


class TestFolding:
    def test_fold_must_name_an_enclosing_loop(self):
        with _refused("store 'x': 'fold' names ['nope'], which no enclosing loop is"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("x", "s", mode="average", fold=["nope"])

    @pytest.mark.parametrize("mode", ["last", "average", "count"])
    def test_a_mode_without_a_fold_is_refused(self, mode):
        with _refused(f"store 'x': 'mode' {mode!r} folds the loops 'fold' names, and it names none"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("x", "s", mode=mode)

    def test_a_fold_without_a_mode_is_refused(self):
        with _refused("store 'x': 'fold' names ['shot'], so 'mode' must say how they are folded"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("x", "s", fold=["shot"])

    def test_with_nothing_folded_the_result_follows_the_loops(self):
        with build_program() as doc:
            var_decl("s", "bool")
            with repeat(10, var="shot"):
                store("x", "s")
        assert doc.model_dump(mode="json")["body"][1]["repeat"]["body"] == [{"store": {"key": "x", "source": "s"}}]

    def test_a_buffered_loop_needs_a_length_known_before_the_run(self):
        with _refused("store 'p': loop 'i' has a length known only at run time"):
            with build_program():
                var_decl("n", "int")
                var_decl("s", "bool")
                with repeat(var("n"), var="i"):
                    record("ro", "s", duration="1us", integration=full_integration())
                    store("p", "s")

    def test_a_run_time_length_may_be_folded(self):
        with build_program():
            var_decl("n", "int")
            var_decl("s", "bool")
            with repeat(var("n"), var="i"):
                record("ro", "s", duration="1us", integration=full_integration())
                store("p", "s", mode="count", fold=["i"])

    def test_a_fold_name_given_twice_is_refused(self):
        with pytest.raises(ValueError, match="names an axis twice"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("x", "s", mode="average", fold=["shot", "shot"])


class TestArrays:
    def test_a_stored_array_needs_named_axes(self):
        with _refused("the array variable 'a' is stored, so its axes need names"):
            with build_program():
                var_decl("a", "float", shape=(3,))
                store("a", "a")

    def test_a_stored_array_with_named_axes(self):
        with build_program():
            var_decl("a", "float", shape=(3,), axes=("channel",))
            store("a", "a")

    def test_axes_must_match_the_shape(self):
        with pytest.raises(ValueError, match="one axis per entry of 'shape'"):
            with build_program():
                var_decl("a", "float", shape=(3, 4), axes=("x",))


class TestTraces:
    """A trace writes its result directly: its own axis is ``sample``, and it folds as a store does."""

    def test_a_time_of_flight_trace(self):
        with build_program() as doc:
            with repeat(500, var="shot"):
                trace("ro", "adc", duration="1us", time_of_flight="0ns", mode="average", fold=["shot"])
        assert doc.model_dump(mode="json")["body"][0]["repeat"]["body"] == [
            {
                "trace": {
                    "channel": "ro",
                    "key": "adc",
                    "duration": {"us": 1},
                    "time_of_flight": {"ns": 0},
                    "mode": "average",
                    "fold": ["shot"],
                }
            }
        ]
        assert doc.channels["ro"].direction == "in"

    def test_a_single_trace_needs_no_mode(self):
        with build_program() as doc:
            trace("ro", "adc", duration="1us", dtype="complex", unit="mV")
        assert doc.model_dump(mode="json")["body"] == [
            {"trace": {"channel": "ro", "key": "adc", "duration": {"us": 1}, "dtype": "complex", "unit": "mV"}}
        ]

    def test_a_trace_can_not_count(self):
        with pytest.raises(ValueError, match="mode"):
            with build_program():
                with repeat(10, var="shot"):
                    trace("ro", "adc", duration="1us", mode="count", fold=["shot"])  # type: ignore[arg-type]

    def test_a_trace_folds_a_while_loop(self):
        with _refused("trace 'adc': loop 'attempt' is a while loop"):
            with build_program():
                var_decl("s", "bool")
                with while_(True, axis="attempt", max_passes=10):
                    trace("ro", "adc", duration="1us")

    def test_the_last_trace_of_a_loop_left_by_break(self):
        with build_program():
            var_decl("s", "bool")
            with while_(True, axis="attempt", max_passes=1000):
                trace("ro", "adc", duration="1us", mode="last", fold=["attempt"])
                record("ro2", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    break_()

    def test_a_conditional_trace_under_a_folded_loop(self):
        with build_program():
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                record("ro2", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    trace("ro", "adc", duration="1us", mode="average", fold=["shot"])

    def test_a_conditional_trace_under_a_buffered_axis_is_refused(self):
        with _refused("trace 'adc' is on a path not always taken, under a buffered axis"):
            with build_program():
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    record("ro2", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        trace("ro", "adc", duration="1us")

    def test_one_key_on_both_branches_is_one_operation(self):
        with build_program():
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                record("ro2", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    trace("ro", "adc", duration="1us", mode="average", fold=["shot"])
                with else_():
                    trace("ro", "adc", duration="1us", mode="average", fold=["shot"])

    def test_traces_of_one_key_that_differ_are_refused(self):
        with _refused("every trace of one key is the same operation, apart from where it sits"):
            with build_program():
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    record("ro2", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        trace("ro", "adc", duration="1us", mode="average", fold=["shot"])
                    with else_():
                        trace("ro", "adc", duration="2us", mode="average", fold=["shot"])

    def test_traces_on_branches_fixed_before_the_run_may_differ(self):
        with build_program():
            param_decl("long", "bool")
            with repeat(100, var="shot"):
                with if_(var("long")):
                    trace("ro", "adc", duration="2us", mode="average", fold=["shot"])
                with else_():
                    trace("ro", "adc", duration="1us", mode="average", fold=["shot"])

    def test_a_key_both_stored_and_traced_is_refused(self):
        with _refused("key 'adc' is written by both a store and a trace"):
            with build_program():
                var_decl("s", "bool")
                trace("ro", "adc", duration="1us")
                store("adc", "s")

    def test_a_measure_trace_writes_a_trace(self):
        with build_program() as doc:
            with repeat(500, var="shot"):
                measure_trace(
                    "ro",
                    key="adc",
                    duration="1us",
                    amplitude="50mV",
                    time_of_flight="0ns",
                    mode="average",
                    fold=["shot"],
                )
        assert doc.model_dump(mode="json")["body"][0]["repeat"]["body"] == [
            {
                "measure_trace": {
                    "channel": "ro",
                    "pulse": {"pulse_type": "square", "duration": {"us": 1}, "amplitude": {"mV": 50}},
                    "key": "adc",
                    "time_of_flight": {"ns": 0},
                    "mode": "average",
                    "fold": ["shot"],
                }
            }
        ]
        assert doc.channels["ro"].direction == "inout"

    def test_a_measure_trace_follows_the_trace_rules(self):
        with _refused("measure_trace 'adc': loop 'attempt' is a while loop"):
            with build_program():
                with while_(True, axis="attempt", max_passes=10):
                    measure_trace("ro", key="adc", duration="1us", amplitude="50mV")

    def test_a_trace_and_a_measure_trace_of_one_key_are_refused(self):
        with _refused("every trace of one key is the same operation, apart from where it sits"):
            with build_program():
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    record("ro2", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        trace("ro", "adc", duration="1us", mode="average", fold=["shot"])
                    with else_():
                        measure_trace("ro", key="adc", duration="1us", amplitude="50mV", mode="average", fold=["shot"])

    def test_a_loop_axis_named_sample_is_refused(self):
        with _refused("trace 'adc': an enclosing loop's axis is named 'sample'"):
            with build_program():
                with repeat(10, var="sample"):
                    trace("ro", "adc", duration="1us")


class TestOneKeySeveralPaths:
    def test_stored_twice_in_one_pass_is_refused(self):
        with _refused("store 'p' is written twice in one pass of its axes"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("p", "s")
                    store("p", "s")

    def test_a_conditional_store_under_a_buffered_axis_is_refused(self):
        with _refused("store 'p' is on a path not always taken, under a buffered axis"):
            with build_program():
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    record("ro", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        store("p", "s")

    def test_post_selection_under_a_folded_loop(self):
        with build_program():
            sweep_decl("vg", "float", unit="mV")
            var_decl("v", "float", unit="mV")
            var_decl("s", "bool")
            with for_("v", sweep("vg")):
                with repeat(100, var="shot"):
                    record("ro", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        store("p", "s", mode="average", fold=["shot"])

    def test_a_conditional_outside_the_folded_loop_is_refused(self):
        with _refused("store 'p' is on a path not always taken"):
            with build_program():
                sweep_decl("vg", "float", unit="mV")
                var_decl("v", "float", unit="mV")
                var_decl("s", "bool")
                with for_("v", sweep("vg")):
                    with if_(var("s")):
                        with repeat(100, var="shot"):
                            store("p", "s", mode="average", fold=["shot"])

    def test_different_modes_for_one_key_are_refused(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    store("p", "s", mode="average", fold=["shot"])
                with repeat(10, var="shot"):
                    store("p", "s", mode="count", fold=["shot"])

    def test_a_scalar_stored_twice_outside_any_loop(self):
        with build_program():
            var_decl("s", "bool")
            store("p", "s")
            store("p", "s")

    def test_loops_of_different_lengths_are_different_axes(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    with repeat(2, var="i"):
                        store("p", "s")
                with else_():
                    with repeat(3, var="i"):
                        store("p", "s")

    def test_loops_over_different_coordinates_are_different_axes(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                var_decl("a", "float", unit="mV")
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    with for_("a", [1.0, 2.0], axis="x"):
                        store("p", "s")
                with else_():
                    with for_("a", [1.0, 3.0], axis="x"):
                        store("p", "s")

    def test_the_same_loop_written_twice_is_the_same_axis(self):
        with build_program():
            param_decl("n", "int")
            var_decl("s", "bool")
            record("ro", "s", duration="1us", integration=full_integration())
            with if_(var("s")):
                with repeat(var("n"), var="i"):
                    store("p", "s")
            with else_():
                with repeat(var("n"), var="i"):
                    store("p", "s")

    def test_sources_of_different_types_are_refused(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                var_decl("x", "float", unit="mV")
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    store("p", "s")
                with else_():
                    store("p", "x")

    def test_a_source_is_the_declaration_in_scope_at_the_store(self):
        # The inner s shadows the outer one only inside its sequence: the two stores differ in type.
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    with sub_sequence():
                        var_decl("s", "float", unit="mV")
                        store("p", "s")
                with else_():
                    store("p", "s")

    def test_a_declaration_ends_with_its_sequence(self):
        with build_program():
            var_decl("s", "bool")
            record("ro", "s", duration="1us", integration=full_integration())
            with sub_sequence():
                var_decl("s", "float", unit="mV")
            with if_(var("s")):
                store("p", "s")
            with else_():
                store("p", "s")

    def test_sources_of_different_types_on_fixed_branches(self):
        with build_program():
            param_decl("raw", "bool")
            var_decl("s", "bool")
            var_decl("x", "float", unit="mV")
            with if_(var("raw")):
                store("p", "x")
            with else_():
                store("p", "s")

    def test_arrays_of_different_shapes_are_refused(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("s", "bool")
                var_decl("a", "float", shape=(3,), axes=("x",))
                var_decl("b", "float", shape=(4,), axes=("x",))
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    store("p", "a")
                with else_():
                    store("p", "b")


class TestBranchesFixedBeforeTheRun:
    """A conditional that reads only parameters, external constants and literals is decided at bind time."""

    def test_branches_of_a_parameter_condition_may_store_differently(self):
        with build_program():
            param_decl("averaged", "bool")
            var_decl("s", "bool")
            with repeat(10, var="shot"):
                with if_(var("averaged")):
                    store("p", "s", mode="average", fold=["shot"])
                with else_():
                    store("p", "s")

    def test_branches_of_a_run_time_condition_may_not(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                var_decl("averaged", "bool")
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    with if_(var("averaged")):
                        store("p", "s", mode="average", fold=["shot"])
                    with else_():
                        store("p", "s")

    def test_an_external_constant_condition_is_fixed(self):
        with build_program():
            extern_decl("q0.amp", "float", unit="mV")
            var_decl("s", "bool")
            with repeat(10, var="shot"):
                with if_(expr(ext("q0.amp")) > 0):
                    store("p", "s", mode="average", fold=["shot"])
                with else_():
                    store("p", "s")

    def test_a_store_under_a_fixed_condition_needs_no_other_path(self):
        with build_program():
            param_decl("keep", "bool")
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                with if_(var("keep")):
                    store("p", "s")

    def test_a_loop_variable_makes_the_condition_run_time(self):
        with _refused("store 'p' is on a path not always taken, under a buffered axis"):
            with build_program():
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    with if_(expr(var("shot")) > 50):
                        store("p", "s")

    def test_a_store_outside_the_fixed_conditional_must_match_both_branches(self):
        with _refused("store 'p' is stored with different modes, folds, axes or source types"):
            with build_program():
                param_decl("averaged", "bool")
                var_decl("s", "bool")
                with repeat(10, var="shot"):
                    with if_(var("averaged")):
                        store("p", "s", mode="average", fold=["shot"])
                with repeat(10, var="shot"):
                    store("p", "s")

    def test_a_fixed_branch_does_not_cover_a_run_time_branch(self):
        # With keep false, a pass where s holds stores nothing.
        with _refused("store 'p' is on a path not always taken, under a buffered axis"):
            with build_program():
                param_decl("keep", "bool")
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    record("ro", "s", duration="1us", integration=full_integration())
                    with if_(var("s")):
                        with if_(var("keep")):
                            store("p", "s")
                    with else_():
                        store("p", "s")

    def test_a_fixed_conditional_storing_on_both_branches_covers(self):
        with build_program():
            param_decl("averaged", "bool")
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                record("ro", "s", duration="1us", integration=full_integration())
                with if_(var("s")):
                    with if_(var("averaged")):
                        store("p", "s")
                    with else_():
                        store("p", "s")
                with else_():
                    store("p", "s")

    def test_a_run_time_conditional_inside_a_fixed_one_is_still_checked(self):
        with _refused("store 'p' is on a path not always taken, under a buffered axis"):
            with build_program():
                param_decl("keep", "bool")
                var_decl("s", "bool")
                with repeat(100, var="shot"):
                    with if_(var("keep")):
                        with if_(var("s")):
                            store("p", "s")


class TestUnrolled:
    def test_a_key_in_every_body_gets_the_axis_and_per_copy_keys_do_not(self):
        with build_program() as doc:
            var_decl("s", "bool")
            with repeat(100, var="shot"):
                for q in unrolled("qubit", ["q1", "q2"]):
                    record(f"{q}_ro", "s", duration="1us", integration=full_integration())
                    store("p1", "s", mode="average", fold=["shot"])
                    store(f"own_{q}", "s", mode="average", fold=["shot"])
        loop = doc.body.items[1]
        assert isinstance(loop, Repetition)
        op = loop.body.items[0]
        assert isinstance(op, Unrolled)
        assert (op.axis, op.values, len(op.bodies)) == ("qubit", ["q1", "q2"], 2)
        assert set(doc.channels) == {"q1_ro", "q2_ro"}

    def test_a_key_in_some_bodies_but_not_all_is_refused(self):
        with _refused("store 'p1' is in 2 of an unrolled loop's 3 bodies"):
            with build_program():
                var_decl("s", "bool")
                for q in unrolled("qubit", ["q1", "q2", "q3"]):
                    record(f"{q}_ro", "s", duration="1us", integration=full_integration())
                    if q != "q3":
                        store("p1", "s")

    def test_a_break_keeps_the_copies_written(self):
        with build_program() as doc:
            for q in unrolled("qubit", ["q1", "q2", "q3"]):
                wait(f"{q}_drive", duration="1ns")
                if q == "q2":
                    break
        op = doc.body.items[0]
        assert isinstance(op, Unrolled)
        assert op.values == ["q1", "q2"]
        assert len(op.bodies) == 2

    def test_a_break_out_of_a_kept_iterable(self):
        with build_program() as doc:
            copies = unrolled("qubit", ["q1", "q2", "q3"])
            for q in copies:
                wait(f"{q}_drive", duration="1ns")
                if q == "q1":
                    break
            wait("after", duration="1ns")
        op = doc.body.items[0]
        assert isinstance(op, Unrolled)
        assert len(op.bodies) == 1
        after = doc.body.items[1]
        assert isinstance(after, Wait)
        assert after.channels == ["after"]

    def test_a_break_out_of_a_kept_iterator_is_refused(self):
        kept = None
        with pytest.raises(RuntimeError, match="its iterator was kept"):
            with build_program():
                kept = iter(unrolled("qubit", ["q1", "q2"]))
                for _ in kept:
                    break
                wait("after", duration="1ns")
        del kept
        with build_program() as doc:  # the builder is whole again
            wait("q1_drive", duration="1ns")
        assert len(doc.body.items) == 1

    def test_values_must_be_scalars(self):
        with pytest.raises(ValueError, match="is not a coordinate"):
            with build_program():
                for _ in unrolled("qubit", [object()]):  # type: ignore[type-var]
                    pass

    def test_values_must_differ(self):
        with pytest.raises(ValueError, match="values must all differ"):
            with build_program():
                for _ in unrolled("qubit", ["q1", "q1"]):
                    pass

    def test_each_copy_may_iterate_the_same_sweep(self):
        with build_program():
            sweep_decl("vg", "float", unit="mV")
            var_decl("v", "float", unit="mV")
            var_decl("s", "bool")
            for q in unrolled("qubit", ["q1", "q2"]):
                with for_("v", sweep("vg")):
                    record(f"{q}_ro", "s", duration="1us", integration=full_integration())
                    store("p1", "s")


class TestSweeps:
    def test_a_sweep_nothing_reads_is_refused(self):
        with _refused("sweep(s) ['vg'] declared but never read"):
            with build_program():
                sweep_decl("vg", "float", unit="mV")

    def test_a_sweep_read_in_external_pulse_params_is_read(self):
        with build_program():
            sweep_decl("beta", "float")
            var_decl("i", "int")
            with for_("i", indices(len_(sweep("beta")))):
                play(
                    "q1_drive",
                    external_pulse(
                        "lib.drag", duration="20ns", amplitude="100mV", params={"beta": sweep("beta")[var("i")]}
                    ),
                )

    def test_a_sweep_read_by_index_is_read(self):
        with build_program():
            sweep_decl("vg", "float", unit="mV")
            var_decl("i", "int")
            with for_("i", indices(len_(sweep("vg")))):
                play("gate", step_pulse(duration="40ns", amplitude=sweep("vg")[var("i")]))


class TestLoopFields:
    def test_unroll_and_order_are_written(self):
        with build_program() as doc:
            var_decl("a", "float", unit="mV")
            with for_("a", [1.0, 2.0], unroll=True, order="zigzag"):
                pass
        loop = doc.model_dump(mode="json")["body"][1]["for"]
        assert (loop["unroll"], loop["order"]) == (True, "zigzag")

    def test_defaults_are_not_written(self):
        with build_program() as doc:
            var_decl("a", "float", unit="mV")
            with for_("a", [1.0, 2.0]):
                pass
        assert set(doc.model_dump(mode="json")["body"][1]["for"]) == {"var", "items", "body"}

    def test_the_repeat_counter_is_readable(self):
        with build_program():
            var_decl("x", "int")
            with repeat(3, var="i"):
                assign("x", var("i"))

    def test_record_time_of_flight(self):
        with build_program() as doc:
            var_decl("iq", "complex", unit="mV")
            record("ro", "iq", duration="1us", integration=full_integration(), time_of_flight="180ns")
        assert doc.model_dump(mode="json")["body"][1]["record"]["time_of_flight"] == {"ns": 180}
