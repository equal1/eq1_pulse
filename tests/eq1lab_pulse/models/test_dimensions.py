"""Dimension checks on expressions: lenient, from quantity literals and declared units.

What a document must refuse is in ``tests/corpus/invalid``; this checks what it accepts, and the
refusals' messages.
"""

from typing import Any

import pytest
from pydantic import ValidationError

from eq1_pulse.models.pulse_program import PulseProgram


def _doc(*body: Any) -> PulseProgram:
    decls = [
        {"var_decl": {"dtype": "float", "unit": "mV", "name": "v"}},
        {"var_decl": {"dtype": "float", "unit": "V", "name": "w"}},
        {"var_decl": {"dtype": "float", "unit": "ns", "name": "t"}},
        {"var_decl": {"dtype": "float", "name": "x"}},
        {"var_decl": {"dtype": "bool", "name": "flag"}},
        {"extern_decl": {"dtype": "float", "unit": "MHz", "name": "cal.f"}},
    ]
    return PulseProgram.model_validate(
        {"eq1_pulse": "1.0", "channels": {"q": {"direction": "out"}}, "body": [*decls, *body]}
    )


_SWEEP = {"sweep_decl": {"dtype": "float", "unit": "us", "name": "delays"}}


def _sym(name: str) -> dict[str, Any]:
    return {"symbol": {"var": name}}


def _ext(name: str) -> dict[str, Any]:
    return {"symbol": {"ext": name}}


def _bin(op: str, lhs: Any, rhs: Any) -> dict[str, Any]:
    return {"binary_op": {"op": op, "lhs": lhs, "rhs": rhs}}


def _cmp(op: str, lhs: Any, rhs: Any) -> dict[str, Any]:
    return {"compare_op": {"op": op, "lhs": lhs, "rhs": rhs}}


def _assign(target: str, value: Any) -> dict[str, Any]:
    return {"assign": {"target": target, "value": value}}


def _wait(duration: Any) -> dict[str, Any]:
    return {"wait": {"channels": ["q"], "duration": duration}}


class TestAccepted:
    def test_voltages_in_different_units_add(self) -> None:
        _doc(_assign("v", _bin("+", _sym("v"), _sym("w"))))

    @pytest.mark.parametrize(
        "operation",
        [
            _assign("t", _sym("u")),
            _assign("t", {"us": 1}),
            _assign("t", _bin("+", _sym("t"), _sym("u"))),
            _assign("flag", _cmp(">", _sym("t"), _sym("u"))),
        ],
    )
    def test_times_in_different_units(self, operation: Any) -> None:
        _doc({"var_decl": {"dtype": "float", "unit": "us", "name": "u"}}, operation)

    def test_a_loop_variable_declared_in_another_unit_of_the_sweeps_dimension(self) -> None:
        loop = {"for": {"var": "t", "items": {"sweep": "delays"}, "body": [_wait(_sym("t"))]}}
        _doc(_SWEEP, loop)

    def test_a_bare_number_combines_with_anything(self) -> None:
        _doc(_assign("v", _bin("+", _sym("v"), {"value": 1})), _assign("x", _bin("-", _sym("t"), _sym("x"))))

    def test_products_are_not_followed(self) -> None:
        _doc(_assign("t", _bin("*", _sym("v"), _sym("t"))), _assign("v", _bin("/", _sym("t"), _sym("v"))))

    def test_a_quantity_literal_of_the_same_dimension(self) -> None:
        _doc(_assign("flag", _cmp(">", _sym("v"), {"value": {"mV": 5}})))

    def test_a_time_expression_as_a_duration(self) -> None:
        _doc(_wait(_bin("+", _sym("t"), {"value": {"ns": 4}})))

    def test_an_undeclared_unit_is_not_known(self) -> None:
        _doc(_wait(_sym("x")))

    def test_a_sweep_item_has_the_sweep_unit(self) -> None:
        item = {"index_op": {"operand": {"sweep": "delays"}, "indices": [_sym("i")]}}
        loop = {
            "for": {"var": "i", "items": {"count": {"len_op": {"operand": {"sweep": "delays"}}}}, "body": [_wait(item)]}
        }
        _doc(_SWEEP, loop)

    def test_min_of_one_dimension(self) -> None:
        _doc(_assign("v", {"function": {"name": "min", "args": [_sym("v"), _sym("w")]}}))


class TestRefused:
    @pytest.mark.parametrize(
        ("value", "message"),
        [
            (_bin("+", _sym("v"), _sym("t")), "'\\+' combines a voltage with a time"),
            (_bin("-", _sym("t"), _ext("cal.f")), "'-' combines a time with a frequency"),
            (_bin("%", _sym("t"), {"value": {"mV": 1}}), "'%' combines a time with a voltage"),
            ({"function": {"name": "max", "args": [_sym("v"), _sym("t")]}}, "'max' combines a voltage with a time"),
        ],
    )
    def test_arithmetic_across_dimensions(self, value: Any, message: str) -> None:
        with pytest.raises(ValidationError, match=message):
            _doc(_assign("x", value))

    def test_a_comparison_across_dimensions(self) -> None:
        with pytest.raises(ValidationError, match="'>' combines a voltage with a time"):
            _doc(_assign("flag", _cmp(">", _sym("v"), {"value": {"ns": 5}})))

    def test_a_voltage_as_a_duration(self) -> None:
        with pytest.raises(ValidationError, match=r"Wait\.duration is a time, but its value is a voltage"):
            _doc(_wait(_sym("v")))

    def test_a_frequency_as_an_amplitude(self) -> None:
        play = {
            "play": {
                "channel": "q",
                "pulse": {"pulse_type": "square", "duration": {"ns": 20}, "amplitude": {"ext": "cal.f"}},
            }
        }
        with pytest.raises(ValidationError, match="amplitude is a voltage, but its value is a frequency"):
            _doc(play)

    def test_an_assign_of_another_dimension(self) -> None:
        with pytest.raises(ValidationError, match="assign to 't' combines a time with a voltage"):
            _doc(_assign("t", _sym("v")))

    def test_an_assign_of_a_quantity_literal(self) -> None:
        with pytest.raises(ValidationError, match="assign to 't' combines a time with a voltage"):
            _doc(_assign("t", {"mV": 5}))

    def test_a_sweep_item_of_another_dimension(self) -> None:
        item = {"index_op": {"operand": {"sweep": "delays"}, "indices": [_sym("i")]}}
        loop = {
            "for": {
                "var": "i",
                "items": {"count": {"len_op": {"operand": {"sweep": "delays"}}}},
                "body": [_assign("v", item)],
            }
        }
        with pytest.raises(ValidationError, match="combines a voltage with a time"):
            _doc(_SWEEP, loop)


def test_a_time_as_a_count() -> None:
    with pytest.raises(ValidationError, match=r"Repetition\.count is a plain number, but its value is a time"):
        _doc({"repeat": {"count": {"symbol": {"var": "t"}}, "var": "i", "body": []}})


class TestScopesAndLoops:
    def test_a_shadowing_declaration_ends_with_its_sequence(self) -> None:
        _doc([{"var_decl": {"dtype": "float", "unit": "mV", "name": "t"}}], _wait(_sym("t")))

    def test_a_declaration_in_a_branch_ends_with_it(self) -> None:
        branch = {
            "if": {"cond": {"var": "flag"}, "body": [{"var_decl": {"dtype": "float", "unit": "mV", "name": "t"}}]}
        }
        _doc(branch, _wait(_sym("t")))

    def test_the_shadowing_declaration_holds_inside(self) -> None:
        with pytest.raises(ValidationError, match="is a time, but its value is a voltage"):
            _doc([{"var_decl": {"dtype": "float", "unit": "mV", "name": "t"}}, _wait(_sym("t"))])

    def test_a_loop_variable_without_a_unit_takes_the_sweeps(self) -> None:
        loop = {
            "for": {
                "var": "d",
                "items": {"sweep": "delays"},
                "body": [_assign("v", _sym("d"))],
            }
        }
        with pytest.raises(ValidationError, match="combines a voltage with a time"):
            _doc(_SWEEP, {"var_decl": {"dtype": "float", "name": "d"}}, loop)

    def test_a_loop_variable_declared_in_another_dimension(self) -> None:
        loop = {"for": {"var": "d", "items": {"sweep": "delays"}, "body": []}}
        with pytest.raises(ValidationError, match="loop variable 'd' is declared a voltage but iterates a time"):
            _doc(_SWEEP, {"var_decl": {"dtype": "float", "unit": "mV", "name": "d"}}, loop)

    def test_a_loop_variable_ends_with_its_loop(self) -> None:
        loop = {"for": {"var": "d", "items": {"sweep": "delays"}, "body": []}}
        _doc(_SWEEP, loop, {"var_decl": {"dtype": "float", "unit": "mV", "name": "d"}}, _assign("v", _sym("d")))


def test_a_model_in_a_list_is_checked() -> None:
    zipped = {
        "for": {
            "var": ["i", "j"],
            "axis": "ij",
            "items": [{"count": _sym("t")}, {"count": 3}],
            "body": [],
        }
    }
    with pytest.raises(ValidationError, match=r"Indices\.count is a plain number, but its value is a time"):
        _doc(zipped)


def test_a_counter_has_no_dimension_of_an_outer_variable() -> None:
    wait = {"wait": {"channels": ["q"], "duration": {"var": "v"}}}
    _doc({"repeat": {"count": 2, "var": "v", "body": [wait]}})


def test_an_undeclared_loop_variable_takes_the_dimension_of_its_own_items() -> None:
    """Not that of an outer loop's variable of the same name."""
    volts = {"sweep_decl": {"dtype": "float", "unit": "V", "name": "levels"}}
    inner = {"for": {"var": "u", "items": {"sweep": "levels"}, "axis": "i", "body": []}}
    outer = {"for": {"var": "u", "items": {"sweep": "delays"}, "axis": "o", "body": [inner]}}
    _doc(_SWEEP, volts, outer)
