"""Builder: ``else_``/``elif_``, ``while_``, ``break_``/``continue_``, complex parts, combined discrimination."""

from typing import Any

import pytest

from eq1_pulse.builder import (
    assign,
    break_,
    build_document,
    build_sequence,
    continue_,
    discriminate,
    elif_,
    else_,
    expr,
    for_,
    if_,
    param_decl,
    play,
    repeat,
    square_pulse,
    store,
    unrolled,
    var,
    var_decl,
    wait,
    while_,
)
from eq1_pulse.models.control_flow import Break, Continue
from eq1_pulse.models.expressions import BinaryExpr
from eq1_pulse.models.reference_types import VariableRef
from eq1_pulse.models.sequence import Conditional, OpSequence, While


def _pulse() -> Any:
    return square_pulse(duration="20ns", amplitude="100mV")


class TestElse:
    def test_else_attaches_to_the_if_before(self) -> None:
        with build_sequence() as seq:
            var_decl("s", "bool")
            with if_("s"):
                play("q1_drive", _pulse())
            with else_():
                wait("q1_drive", duration="20ns")
        op = seq.items[-1]
        assert isinstance(op, Conditional)
        assert op.else_ is not None
        assert len(op.else_) == 1

    def test_elif_chain(self) -> None:
        with build_sequence() as seq:
            var_decl("n", "int")
            with if_(expr(var("n")).eq(0)):
                play("q1_drive", _pulse())
            with elif_(expr(var("n")).eq(1)):
                play("q1_drive", _pulse())
            with elif_(expr(var("n")).eq(2)):
                play("q1_drive", _pulse())
            with else_():
                wait("q1_drive", duration="20ns")
        first = seq.items[-1]
        assert isinstance(first, Conditional) and first.else_ is not None
        second = first.else_[0]
        assert isinstance(second, Conditional) and second.else_ is not None
        third = second.else_[0]
        assert isinstance(third, Conditional) and third.else_ is not None
        assert not isinstance(third.else_[0], Conditional)

    def test_else_inside_a_loop(self) -> None:
        with build_sequence() as seq:
            var_decl("s", "bool")
            with repeat(3, var="i"):
                with if_("s"):
                    pass
                with else_():
                    play("q1_drive", _pulse())
        loop = seq.items[-1]
        assert isinstance(loop.body[0], Conditional)  # type: ignore[union-attr]
        assert loop.body[0].else_ is not None  # type: ignore[union-attr]

    def test_else_without_if(self) -> None:
        with build_sequence(), pytest.raises(RuntimeError, match="must follow an if_"), else_():
            pass

    def test_else_after_another_operation(self) -> None:
        with build_sequence():
            var_decl("s", "bool")
            with if_("s"):
                pass
            wait("q1_drive", duration="20ns")
            with pytest.raises(RuntimeError, match="must follow an if_"), else_():
                pass

    def test_second_else(self) -> None:
        with build_sequence():
            var_decl("s", "bool")
            with if_("s"):
                pass
            with else_():
                pass
            with pytest.raises(RuntimeError, match="already has an else_"), else_():
                pass
            with pytest.raises(RuntimeError, match="already has an else_"), elif_("s"):
                pass


class TestLiteralConditions:
    def test_if_refuses_a_python_comparison(self) -> None:
        with build_sequence():
            var_decl("n", "int")
            with pytest.raises(TypeError, match=r"\.eq\("), if_(expr(var("n")) == 0):  # type: ignore[arg-type,comparison-overlap]
                pass

    def test_while_refuses_false(self) -> None:
        with build_sequence(), pytest.raises(TypeError, match="literal False"), while_(False, axis="x"):  # type: ignore[arg-type]
            pass


class TestWhile:
    def test_while_true_with_break(self) -> None:
        with build_sequence() as seq:
            var_decl("ok", "bool")
            with while_(True, axis="attempt", max_passes=3):
                with if_("ok"):
                    break_()
                play("q1_drive", _pulse())
        loop = seq.items[-1]
        assert isinstance(loop, While)
        assert loop.cond is True
        assert loop.max_passes == 3
        assert loop.body[0].body == OpSequence([Break()])  # type: ignore[union-attr]

    def test_while_on_a_variable_with_symbolic_max_passes(self) -> None:
        with build_sequence() as seq:
            var_decl("busy", "bool")
            param_decl("attempts", "int")
            with while_("busy", axis="attempt", max_passes=var("attempts")):
                continue_()
        loop = seq.items[-1]
        assert isinstance(loop, While)
        assert loop.body == OpSequence([Continue()])

    def test_store_in_a_while_must_fold_it(self) -> None:
        with pytest.raises(ValueError, match="while loop"), build_document():
            var_decl("s", "bool")
            with while_("s", axis="attempt"):
                store("k", "s")

    def test_store_folding_the_while(self) -> None:
        with build_document():
            var_decl("s", "bool")
            with while_("s", axis="attempt"):
                store("k", "s", mode="count", fold=["attempt"])


class TestBreakContinue:
    def test_break_outside_a_loop(self) -> None:
        with build_sequence(), pytest.raises(RuntimeError, match="outside every loop"):
            break_()

    def test_continue_in_an_if_outside_a_loop(self) -> None:
        with build_sequence():
            var_decl("s", "bool")
            with if_("s"), pytest.raises(RuntimeError, match="outside every loop"):
                continue_()

    def test_break_directly_in_unrolled(self) -> None:
        with build_sequence():
            for _ in unrolled("q", ["q1", "q2"]):
                with pytest.raises(RuntimeError, match="unrolled"):
                    break_()

    def test_break_in_a_loop_inside_unrolled(self) -> None:
        with build_sequence():
            var_decl("x", "float")
            for _ in unrolled("q", ["q1", "q2"]):
                with for_("x", [1.0, 2.0]):
                    break_()

    def test_unrolled_body_is_forgotten_after_the_loop(self) -> None:
        with build_sequence():
            for _ in unrolled("q", ["q1"]):
                pass
            with repeat(2, var="i"):
                break_()

    def test_store_in_a_loop_left_early_must_fold_it(self) -> None:
        with pytest.raises(ValueError, match="left early"), build_document():
            var_decl("s", "bool")
            with repeat(10, var="shot"):
                with if_("s"):
                    break_()
                store("k", "s")


class TestComplexParts:
    def test_real_imag_conj(self) -> None:
        a = expr(VariableRef("a"))
        assert a.real.unwrap().function == "real"  # type: ignore[union-attr]
        assert a.imag.unwrap().function == "imag"  # type: ignore[union-attr]
        assert a.conj().unwrap().function == "conj"  # type: ignore[union-attr]

    def test_flag_assigned_from_a_real_part(self) -> None:
        with build_document():
            var_decl("iq", "complex", unit="mV")
            var_decl("flag", "bool")
            assign("flag", expr(var("iq")).real > 0.1)

    def test_ordering_a_complex_value_is_refused(self) -> None:
        with pytest.raises(ValueError, match="compares a complex value"), build_document():
            var_decl("iq", "complex", unit="mV")
            var_decl("flag", "bool")
            assign("flag", expr(var("iq")) > 0.1)

    def test_discriminate_a_difference(self) -> None:
        with build_document() as doc:
            var_decl("a", "complex", unit="mV")
            var_decl("b", "complex", unit="mV")
            var_decl("s", "bool")
            discriminate("s", expr(var("a")) - var("b"), threshold="0.1mV")
        source = doc.body[-1].source  # type: ignore[union-attr]
        assert isinstance(source, BinaryExpr)
        assert source.binary_op == "-"

    def test_discriminate_a_product_is_refused(self) -> None:
        with pytest.raises(ValueError, match="linear combination"), build_document():
            var_decl("a", "complex", unit="mV")
            var_decl("b", "complex", unit="mV")
            var_decl("s", "bool")
            discriminate("s", expr(var("a")) * var("b"), threshold="0.1mV")
