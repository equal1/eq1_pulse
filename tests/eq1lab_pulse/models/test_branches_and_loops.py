"""``else``/``elif``, ``switch``, ``while``, ``break``/``continue``, complex values and combined discrimination.

What a document must refuse is in ``tests/corpus/invalid``; this checks what it must accept, and
the wire forms.
"""

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from eq1_pulse.models.control_flow import Break, Continue
from eq1_pulse.models.pulse_program import PulseProgram
from eq1_pulse.models.reference_types import VariableRef
from eq1_pulse.models.sequence import Conditional, OpSequence, OpSequenceItem, Switch, While

ITEM: TypeAdapter[Any] = TypeAdapter(OpSequenceItem)


def _doc(*body: Any, channels: dict[str, Any] | None = None) -> PulseProgram:
    decls = [
        {"var_decl": {"dtype": "complex", "unit": "mV", "name": "a"}},
        {"var_decl": {"dtype": "complex", "unit": "mV", "name": "b"}},
        {"var_decl": {"dtype": "bool", "name": "s"}},
        {"var_decl": {"dtype": "int", "name": "n"}},
        {"param_decl": {"dtype": "float", "name": "k"}},
        {"param_decl": {"dtype": "int", "name": "m"}},
    ]
    return PulseProgram.model_validate({"eq1_pulse": "1.0", "channels": channels or {}, "body": [*decls, *body]})


def _sym(name: str) -> dict[str, Any]:
    return {"symbol": {"var": name}}


def _store(key: str = "k", **extra: Any) -> dict[str, Any]:
    return {"store": {"key": key, "source": "s", **extra}}


class TestWireForms:
    def test_if_with_else_round_trips(self) -> None:
        wire = {"if": {"cond": {"var": "s"}, "body": ["break"], "else": ["continue"]}}
        op = ITEM.validate_python(wire)
        assert isinstance(op, Conditional)
        assert op.else_ == OpSequence([Continue()])
        assert ITEM.dump_python(op, mode="json") == wire

    def test_if_without_else_writes_no_else(self) -> None:
        op = Conditional(cond=VariableRef("s"), body=OpSequence([]))
        assert ITEM.dump_python(op, mode="json") == {"if": {"cond": {"var": "s"}, "body": []}}

    def test_elif_is_an_if_alone_in_else(self) -> None:
        wire = {
            "if": {
                "cond": {"var": "s"},
                "body": [],
                "else": [{"if": {"cond": {"var": "t"}, "body": [], "else": []}}],
            }
        }
        op = ITEM.validate_python(wire)
        assert isinstance(op.else_[0], Conditional)
        assert ITEM.dump_python(op, mode="json") == wire

    def test_literal_condition(self) -> None:
        assert Conditional(cond=True, body=OpSequence([])).cond is True

    def test_while_round_trips(self) -> None:
        wire = {"while": {"cond": True, "axis": "attempt", "max_passes": 3, "body": ["break"]}}
        op = ITEM.validate_python(wire)
        assert isinstance(op, While)
        assert op.max_passes == 3
        assert op.body == OpSequence([Break()])
        assert ITEM.dump_python(op, mode="json") == wire

    def test_while_max_passes_may_be_a_symbol(self) -> None:
        op = While(cond=True, axis="attempt", max_passes={"ext": "q1.attempts"}, body=OpSequence([]))
        assert op.max_passes is not None

    def test_while_max_passes_may_read_a_parameter(self) -> None:
        bound = {"binary_op": {"op": "*", "lhs": {"value": 2}, "rhs": _sym("k")}}
        _doc({"while": {"cond": {"var": "s"}, "axis": "attempt", "max_passes": bound, "body": []}})

    @pytest.mark.parametrize("bound", [{"var": "n"}, {"binary_op": {"op": "+", "lhs": _sym("n"), "rhs": {"value": 1}}}])
    def test_while_max_passes_may_not_read_a_variable(self, bound: Any) -> None:
        with pytest.raises(ValidationError, match="max_passes reads a variable"):
            _doc({"while": {"cond": {"var": "s"}, "axis": "attempt", "max_passes": bound, "body": []}})

    def test_while_refuses_an_arithmetic_condition(self) -> None:
        with pytest.raises(ValidationError, match="not a predicate"):
            ITEM.validate_python(
                {
                    "while": {
                        "cond": {"binary_op": {"op": "+", "lhs": _sym("n"), "rhs": {"value": 1}}},
                        "axis": "x",
                        "body": [],
                    }
                }
            )

    def test_break_and_continue_are_bare_tags(self) -> None:
        assert ITEM.dump_python(Break(), mode="json") == "break"
        assert isinstance(ITEM.validate_python("continue"), Continue)


class TestLeavingLoops:
    def test_break_inside_a_conditional_in_a_while(self) -> None:
        _doc({"while": {"cond": True, "axis": "attempt", "body": [{"if": {"cond": {"var": "s"}, "body": ["break"]}}]}})

    def test_break_in_a_loop_inside_an_unrolled_body(self) -> None:
        loop = {"repeat": {"count": 2, "var": "i", "body": ["break"]}}
        _doc({"unrolled": {"axis": "q", "values": ["q1"], "bodies": [[loop]]}})

    def test_store_folding_a_while(self) -> None:
        _doc({"while": {"cond": {"var": "s"}, "axis": "attempt", "body": [_store(mode="count", fold=["attempt"])]}})

    def test_a_break_in_an_inner_loop_does_not_force_the_outer_fold(self) -> None:
        inner = {"repeat": {"count": 3, "var": "j", "body": ["break", _store(mode="last", fold=["j"])]}}
        _doc({"repeat": {"count": 10, "var": "i", "body": [inner]}})

    def test_a_loop_left_early_folded(self) -> None:
        body = [{"if": {"cond": {"var": "s"}, "body": ["continue"]}}, _store(mode="count", fold=["shot"])]
        _doc({"repeat": {"count": 10, "var": "shot", "body": body}})


class TestBranches:
    def test_if_and_else_both_storing_under_a_buffered_axis(self) -> None:
        branch = {"if": {"cond": {"var": "s"}, "body": [_store()], "else": [_store()]}}
        _doc({"repeat": {"count": 10, "var": "shot", "body": [branch]}})

    def test_an_elif_chain_storing_on_every_path(self) -> None:
        inner = {"if": {"cond": {"var": "s"}, "body": [_store()], "else": [_store()]}}
        outer = {"if": {"cond": {"var": "s"}, "body": [_store()], "else": [inner]}}
        _doc({"repeat": {"count": 10, "var": "shot", "body": [outer]}})

    def test_an_elif_chain_missing_a_path_is_refused(self) -> None:
        inner = {"if": {"cond": {"var": "s"}, "body": [_store()]}}
        outer = {"if": {"cond": {"var": "s"}, "body": [_store()], "else": [inner]}}
        with pytest.raises(ValidationError, match="path not always taken"):
            _doc({"repeat": {"count": 10, "var": "shot", "body": [outer]}})

    def test_store_in_if_and_after_it_is_twice_in_a_pass(self) -> None:
        branch = {"if": {"cond": {"var": "s"}, "body": [_store()], "else": [_store()]}}
        with pytest.raises(ValidationError, match="twice"):
            _doc({"repeat": {"count": 10, "var": "shot", "body": [branch, _store()]}})


def _switch(*cases: list[Any], value: Any = None, default: list[Any] | None = None) -> dict[str, Any]:
    """A switch over *value* (``n`` by default) whose case ``i`` matches ``i`` and runs ``cases[i]``."""
    payload: dict[str, Any] = {
        "value": {"var": "n"} if value is None else value,
        "cases": [{"match": [index], "body": body} for index, body in enumerate(cases)],
    }
    if default is not None:
        payload["default"] = default
    return {"switch": payload}


class TestSwitch:
    def test_round_trips(self) -> None:
        wire = {
            "switch": {
                "value": {"var": "n"},
                "cases": [{"match": [0, 1], "body": ["break"]}, {"match": [2], "body": []}],
                "default": ["continue"],
            }
        }
        op = ITEM.validate_python(wire)
        assert isinstance(op, Switch)
        assert [case.match for case in op.cases] == [[0, 1], [2]]
        assert op.bodies()[-1] == OpSequence([Continue()])
        assert ITEM.dump_python(op, mode="json") == wire

    def test_without_default_writes_none(self) -> None:
        op = ITEM.validate_python(_switch([]))
        assert ITEM.dump_python(op, mode="json") == {
            "switch": {"value": {"var": "n"}, "cases": [{"match": [0], "body": []}]}
        }

    def test_value_may_be_arithmetic(self) -> None:
        _doc(_switch([], value={"binary_op": {"op": "+", "lhs": _sym("n"), "rhs": {"value": 1}}}))

    def test_value_may_be_a_literal(self) -> None:
        _doc(_switch([], value=0))

    @pytest.mark.parametrize(
        ("wire", "message"),
        [
            ({"switch": {"value": 1, "cases": []}}, "at least 1 item"),
            ({"switch": {"value": 1, "cases": [{"match": [], "body": []}]}}, "at least 1 item"),
            ({"switch": {"value": 1, "cases": [{"match": [0, 0], "body": []}]}}, "matched twice"),
            ({"switch": {"value": 1, "cases": [{"match": [0], "body": []}, {"match": [0], "body": []}]}}, "twice"),
            ({"switch": {"value": 1, "cases": [{"match": [1.0], "body": []}]}}, "valid integer"),
            ({"switch": {"value": 1, "cases": [{"match": [True], "body": []}]}}, "valid integer"),
            ({"switch": {"value": True, "cases": [{"match": [1], "body": []}]}}, "valid integer"),
        ],
    )
    def test_malformed_switch_is_refused(self, wire: Any, message: str) -> None:
        with pytest.raises(ValidationError, match=message):
            ITEM.validate_python(wire)

    def test_a_condition_is_not_a_value(self) -> None:
        compare = {"compare_op": {"op": ">", "lhs": _sym("n"), "rhs": {"value": 1}}}
        with pytest.raises(ValidationError, match="is a condition"):
            ITEM.validate_python(_switch([], value=compare))

    @pytest.mark.parametrize("name", ["s", "k", "a"])
    def test_a_value_known_not_to_be_an_integer_is_refused(self, name: str) -> None:
        with pytest.raises(ValidationError, match="not an integer"):
            _doc(_switch([], value={"var": name}))

    def test_an_external_float_is_refused(self) -> None:
        decl = {"extern_decl": {"dtype": "float", "name": "cal.mode"}}
        with pytest.raises(ValidationError, match="float, not an integer"):
            _doc(decl, _switch([], value={"symbol": {"ext": "cal.mode"}}))

    def test_an_external_int_is_accepted(self) -> None:
        decl = {"extern_decl": {"dtype": "int", "name": "cal.mode"}}
        _doc(decl, _switch([], value={"symbol": {"ext": "cal.mode"}}))

    def test_an_item_of_a_float_sweep_is_refused(self) -> None:
        item = {"index_op": {"operand": {"sweep": "modes"}, "indices": [{"symbol": {"var": "i"}}]}}
        loop = {
            "for": {
                "var": "i",
                "items": {"count": {"len_op": {"operand": {"sweep": "modes"}}}},
                "body": [_switch([], value=item)],
            }
        }
        with pytest.raises(ValidationError, match="float, not an integer"):
            _doc({"sweep_decl": {"dtype": "float", "name": "modes"}}, loop)

    def test_a_shadowing_float_ends_with_its_sequence(self) -> None:
        _doc([{"var_decl": {"dtype": "float", "name": "n"}}], _switch([]))

    def test_break_inside_a_case_needs_a_loop(self) -> None:
        with pytest.raises(ValidationError, match="outside every loop"):
            _doc(_switch(["break"]))

    def test_break_in_a_case_forces_the_fold(self) -> None:
        loop = {"repeat": {"count": 10, "var": "shot", "body": [_switch(["continue"]), _store()]}}
        with pytest.raises(ValidationError, match="fold"):
            _doc(loop)

    def test_every_case_and_default_storing_under_a_buffered_axis(self) -> None:
        branch = _switch([_store()], [_store()], default=[_store()])
        _doc({"repeat": {"count": 10, "var": "shot", "body": [branch]}})

    def test_cases_storing_without_default_is_refused(self) -> None:
        branch = _switch([_store()], [_store()])
        with pytest.raises(ValidationError, match="path not always taken"):
            _doc({"repeat": {"count": 10, "var": "shot", "body": [branch]}})

    def test_store_in_a_case_and_after_it_is_twice_in_a_pass(self) -> None:
        branch = _switch([_store()], default=[_store()])
        with pytest.raises(ValidationError, match="twice"):
            _doc({"repeat": {"count": 10, "var": "shot", "body": [branch, _store()]}})

    def test_fixed_switch_checks_each_case_alone(self) -> None:
        # Fixed before the run: the cases never meet, so their stores may differ.
        branch = _switch([_store(mode="last", fold=["shot"])], [_store()], value={"var": "m"})
        _doc({"repeat": {"count": 10, "var": "shot", "body": [branch]}})


class TestComplexValues:
    def test_real_part_compared(self) -> None:
        cond = {
            "compare_op": {"op": ">", "lhs": {"function": {"name": "real", "args": [_sym("a")]}}, "rhs": {"value": 0.1}}
        }
        _doc({"if": {"cond": cond, "body": []}})

    def test_abs_and_imag_compared(self) -> None:
        for name in ("abs", "imag"):
            cond = {
                "compare_op": {"op": "<", "lhs": {"function": {"name": name, "args": [_sym("a")]}}, "rhs": {"value": 1}}
            }
            _doc({"if": {"cond": cond, "body": []}})

    def test_equality_on_complex_values(self) -> None:
        _doc({"assign": {"target": "s", "value": {"compare_op": {"op": "==", "lhs": _sym("a"), "rhs": _sym("b")}}}})

    def test_conj_keeps_a_value_complex(self) -> None:
        conj = {"function": {"name": "conj", "args": [_sym("a")]}}
        with pytest.raises(ValidationError, match="compares a complex value"):
            _doc({"if": {"cond": {"compare_op": {"op": ">", "lhs": conj, "rhs": {"value": 0}}}, "body": []}})

    def test_an_item_of_a_complex_sweep_is_complex(self) -> None:
        item = {"index_op": {"operand": {"sweep": "c"}, "indices": [_sym("n")]}}
        with pytest.raises(ValidationError, match="compares a complex value"):
            _doc(
                {"sweep_decl": {"name": "c", "dtype": "complex", "unit": "mV"}},
                {
                    "for": {
                        "var": "n",
                        "items": {"count": {"len_op": {"operand": {"sweep": "c"}}}},
                        "body": [
                            {
                                "assign": {
                                    "target": "s",
                                    "value": {"compare_op": {"op": ">", "lhs": item, "rhs": {"value": 0}}},
                                }
                            }
                        ],
                    }
                },
            )

    def test_a_loop_variable_over_a_complex_sweep_is_complex(self) -> None:
        with pytest.raises(ValidationError, match="compares a complex value"):
            _doc(
                {"sweep_decl": {"name": "c", "dtype": "complex", "unit": "mV"}},
                {
                    "for": {
                        "var": "v",
                        "items": {"sweep": "c"},
                        "body": [
                            {
                                "assign": {
                                    "target": "s",
                                    "value": {"compare_op": {"op": ">", "lhs": _sym("v"), "rhs": {"value": 0}}},
                                }
                            }
                        ],
                    }
                },
            )

    def test_expressions_in_external_pulse_params_are_checked(self) -> None:
        params = {"x": {"function": {"name": "min", "args": [_sym("a"), _sym("b")]}}}
        pulse = {
            "pulse_type": "external",
            "duration": {"ns": 20},
            "amplitude": {"mV": 100},
            "function": "lib.shape",
            "params": params,
        }
        with pytest.raises(ValidationError, match="'min' compares complex values"):
            _doc({"play": {"channel": "q1_drive", "pulse": pulse}}, channels={"q1_drive": {"direction": "out"}})

    def test_a_flag_assigned_from_a_comparison(self) -> None:
        real = {"function": {"name": "real", "args": [_sym("a")]}}
        _doc({"assign": {"target": "s", "value": {"compare_op": {"op": ">", "lhs": real, "rhs": {"value": 0.1}}}}})


class TestDiscriminateCombination:
    @pytest.mark.parametrize(
        "source",
        [
            "a",
            {"binary_op": {"op": "-", "lhs": _sym("a"), "rhs": _sym("b")}},
            {
                "binary_op": {
                    "op": "+",
                    "lhs": {"binary_op": {"op": "*", "lhs": {"value": 0.5}, "rhs": _sym("a")}},
                    "rhs": {"binary_op": {"op": "/", "lhs": _sym("b"), "rhs": {"value": 2}}},
                }
            },
            {"binary_op": {"op": "*", "lhs": _sym("a"), "rhs": _sym("k")}},
            {"unary_op": {"op": "-", "rhs": _sym("a")}},
        ],
        ids=["record", "difference", "weighted", "parameter-coefficient", "negated"],
    )
    def test_linear_sources(self, source: Any) -> None:
        _doc({"discriminate": {"target": "s", "source": source, "threshold": {"mV": 0.1}}})

    def test_a_coefficient_reading_a_variable_is_refused(self) -> None:
        source = {"binary_op": {"op": "*", "lhs": _sym("a"), "rhs": _sym("n")}}
        with pytest.raises(ValidationError, match="linear combination"):
            _doc({"discriminate": {"target": "s", "source": source, "threshold": {"mV": 0.1}}})

    def test_source_round_trips(self) -> None:
        wire = {
            "discriminate": {
                "target": "s",
                "source": {"binary_op": {"op": "-", "lhs": _sym("a"), "rhs": _sym("b")}},
                "threshold": {"mV": 0.1},
            }
        }
        assert ITEM.dump_python(ITEM.validate_python(wire), mode="json") == wire
