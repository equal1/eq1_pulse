"""What a document's declarations and types accept.

What it must refuse is in ``tests/corpus/invalid``.
"""

from typing import Any

import numpy as np
import pytest

from eq1_pulse.models import Amplitude, Assign, Iteration, VariableDecl, VariableRef
from eq1_pulse.models.pulse_program import PulseProgram
from eq1_pulse.models.sequence import OpSequence


def _doc(*body: Any) -> PulseProgram:
    return PulseProgram.model_validate(
        {"eq1_pulse": "1.0", "channels": {"q": {"direction": "out"}, "r": {"direction": "in"}}, "body": list(body)}
    )


def _var(name: str, dtype: str, unit: str | None = "mV") -> dict[str, Any]:
    return {"var_decl": {"name": name, "dtype": dtype, "unit": unit}}


def _play(amplitude: Any) -> dict[str, Any]:
    pulse = {"pulse_type": "square", "duration": {"ns": 40}, "amplitude": amplitude}
    return {"play": {"channel": "q", "pulse": pulse}}


def test_a_declaration_holds_in_nested_bodies() -> None:
    nested = [{"repeat": {"count": 2, "var": "n", "body": [_play({"var": "a"})]}}]
    _doc(_var("a", "float"), nested)


def test_a_loop_binds_its_variables_for_its_body() -> None:
    body = [_play({"var": "v"})]
    _doc({"for": {"var": "v", "items": {"start": 0, "stop": 1, "num": 3}, "body": body}})


def test_a_parameter_and_a_named_pulse_are_declared() -> None:
    pulse = {"pulse_type": "square", "duration": {"ns": 40}, "amplitude": {"var": "a"}}
    _doc(
        {"param_decl": {"name": "a", "dtype": "float", "unit": "mV"}},
        {"pulse_decl": {"name": "x90", "pulse": pulse}},
        {"play": {"channel": "q", "pulse": {"pulse_name": "x90"}}},
    )


def test_a_declared_external_constant_names_a_channel() -> None:
    _doc(
        {"extern_decl": {"name": "q1.drive", "dtype": "int"}},
        {"barrier": {"channels": [{"ext": "q1.drive"}]}},
    )


@pytest.mark.parametrize("dtype", ["float", "complex"])
def test_an_amplitude_takes_a_complex_variable(dtype: str) -> None:
    _doc(_var("a", dtype), _play({"var": "a"}))


@pytest.mark.parametrize("dtype", ["float", "complex"])
def test_a_full_integration_writes_a_float_or_complex_variable(dtype: str) -> None:
    record = {"channel": "r", "var": "x", "duration": {"us": 1}, "integration": {"integration_type": "full"}}
    _doc(_var("x", dtype), {"record": record})


def test_a_real_amplitude_is_not_a_complex_value() -> None:
    """An :class:`Amplitude` built from a real number is written as a plain voltage."""
    decl = VariableDecl("x", dtype="float", unit="mV")
    PulseProgram(body=OpSequence([decl, Assign(target=VariableRef("x"), value=Amplitude(mV=5))]))


def test_complex_literal_items_need_a_complex_variable() -> None:
    iteration = Iteration(var=VariableRef("x"), items=np.array([1j, 2j]), body=OpSequence([]))
    PulseProgram(body=OpSequence([VariableDecl("x", dtype="complex"), iteration]))
    with pytest.raises(ValueError, match="iterates complex items"):
        PulseProgram(body=OpSequence([VariableDecl("x", dtype="float"), iteration]))


def _wait_on(name: str) -> dict[str, Any]:
    return {"wait": {"channels": ["q"], "duration": {"var": name}}}


@pytest.mark.parametrize("outer", ["complex", "bool"])
def test_a_counter_takes_no_type_from_an_outer_variable(outer: str) -> None:
    _doc(_var("c", outer, None), {"repeat": {"count": 2, "var": "c", "body": [_wait_on("c")]}})


def test_an_undeclared_loop_variable_takes_the_type_of_its_own_items() -> None:
    """Not that of an outer loop's variable of the same name."""
    real = {"start": 0, "stop": 1, "num": 2}
    inner = {"for": {"var": "v", "items": real, "axis": "i", "body": [_wait_on("v")]}}
    outer = {"for": {"var": "v", "items": {"sweep": "iq"}, "axis": "o", "body": [inner]}}
    _doc({"sweep_decl": {"name": "iq", "dtype": "complex"}}, outer)
