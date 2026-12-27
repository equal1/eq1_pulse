"""Declarations return their references, and references take part in expressions as ``expr()`` of them does."""

import operator
from collections.abc import Callable
from typing import Any

import pytest

from eq1_pulse.builder import (
    assign,
    build_sequence,
    expr,
    ext,
    extern_decl,
    if_,
    param_decl,
    play,
    pulse_decl,
    pulse_ref,
    square_pulse,
    sweep,
    sweep_decl,
    sweep_group,
    var,
    var_decl,
)
from eq1_pulse.models import Amplitude, ExternalRef, VariableRef

REFERENCES = [VariableRef("a"), ExternalRef("q0.f01")]
OTHERS: list[Any] = [2, 1.5, VariableRef("b"), ExternalRef("q0.t2"), expr(VariableRef("c")) + 1]

BINARY = [
    operator.add,
    operator.sub,
    operator.mul,
    operator.truediv,
    operator.mod,
    operator.lt,
    operator.le,
    operator.gt,
    operator.ge,
]
METHODS = ["eq", "ne", "lt", "le", "gt", "ge", "and_", "or_"]
UNARY: list[Callable[[Any], Any]] = [
    operator.neg,
    abs,
    lambda x: x.not_(),
    lambda x: x.conj(),
    lambda x: x.real,
    lambda x: x.imag,
]


@pytest.mark.parametrize("reference", REFERENCES)
@pytest.mark.parametrize("other", OTHERS)
@pytest.mark.parametrize("op", BINARY)
def test_operator_on_either_side_matches_expr(reference, other, op):
    assert op(reference, other).unwrap() == op(expr(reference), other).unwrap()
    assert op(other, reference).unwrap() == op(other, expr(reference)).unwrap()


@pytest.mark.parametrize("reference", REFERENCES)
@pytest.mark.parametrize("other", OTHERS)
@pytest.mark.parametrize("name", METHODS)
def test_method_matches_expr(reference, other, name):
    assert getattr(reference, name)(other).unwrap() == getattr(expr(reference), name)(other).unwrap()


@pytest.mark.parametrize("reference", REFERENCES)
@pytest.mark.parametrize("op", UNARY)
def test_unary_matches_expr(reference, op):
    assert op(reference).unwrap() == op(expr(reference)).unwrap()


@pytest.mark.parametrize(("name", "op"), [("lt", "<"), ("le", "<="), ("gt", ">"), ("ge", ">=")])
def test_named_comparison_is_the_operator(name, op):
    assert getattr(expr(1), name)(2).unwrap().compare_op == op


def test_equality_of_references_still_compares_the_objects():
    assert (var_a := VariableRef("a")) == VariableRef("a")
    assert var_a != VariableRef("b")
    assert var_a == "a"


@pytest.mark.parametrize(
    "condition",
    [
        lambda a: expr(a) > 0 and expr(a) < 1,  # pyright: ignore[reportGeneralTypeIssues]
        lambda a: 0 < a < 1,  # pyright: ignore[reportGeneralTypeIssues]
        lambda a: not expr(a) > 0,  # pyright: ignore[reportGeneralTypeIssues]
        lambda a: a > 0 or a < -1,
    ],
)
def test_an_expression_has_no_truth_value(condition):
    with pytest.raises(TypeError, match=r"\.and_\(\), \.or_\(\) and \.not_\(\)"):
        condition(VariableRef("a"))


@pytest.mark.parametrize("reference", REFERENCES)
@pytest.mark.parametrize(
    "condition",
    [bool, lambda a: not a, lambda a: a and a, lambda a: a or a],
)
def test_a_reference_has_no_truth_value(reference, condition):
    with pytest.raises(TypeError, match=r"\.and_\(\), \.or_\(\) and \.not_\(\)"):
        condition(reference)


def test_declarations_return_their_references():
    with build_sequence():
        assert var_decl("a", "float") == var("a")
        assert param_decl("b", "float") == var("b")
        assert extern_decl("q0.f01", "float") == ext("q0.f01")
        assert pulse_decl("x90", square_pulse(duration="10ns", amplitude="10mV")) == pulse_ref("x90")
        assert sweep_decl("vg", "float").unwrap() == sweep("vg").unwrap()
        with sweep_group():
            assert sweep_decl("t", "float").unwrap() == sweep("t").unwrap()
            assert sweep_decl("f", "float").unwrap() == sweep("f").unwrap()


def test_a_program_written_with_returned_references_is_the_same_document():
    with build_sequence() as short:
        w1, w2, diff = (var_decl(name, "complex", unit="V") for name in ("w1", "w2", "diff"))
        limit = extern_decl("q0.limit", "float", unit="V")
        x90 = pulse_decl("x90", square_pulse(duration="10ns", amplitude=Amplitude(mV=10)))
        assign(diff, w1 - w2)
        with if_(diff.real > limit):
            play("drive", x90)

    with build_sequence() as long:
        for name in ("w1", "w2", "diff"):
            var_decl(name, "complex", unit="V")
        extern_decl("q0.limit", "float", unit="V")
        pulse_decl("x90", square_pulse(duration="10ns", amplitude=Amplitude(mV=10)))
        assign("diff", expr(var("w1")) - expr(var("w2")))
        with if_(expr(var("diff")).real > ext("q0.limit")):
            play("drive", pulse_ref("x90"))

    assert short.model_dump_json() == long.model_dump_json()
