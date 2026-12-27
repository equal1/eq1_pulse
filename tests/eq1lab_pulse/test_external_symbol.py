"""The reference implementation of splitting an external symbol into its keys."""

import pytest

from eq1_pulse.utilities.external_symbol import split_external_symbol

from .models.test_reference_types import EXTERNAL_SYMBOLS_ACCEPTED, EXTERNAL_SYMBOLS_REJECTED


@pytest.mark.parametrize(
    ("symbol", "keys"),
    [
        ("q0", ["q0"]),
        ("q0[1].amp", ["q0", 1, "amp"]),
        ("qubits.0.f01", ["qubits", "0", "f01"]),
        ("qubits.00[00]", ["qubits", "00", 0]),
        ("qubits.0.levels[1]", ["qubits", "0", "levels", 1]),
    ],
)
def test_split(symbol, keys):
    assert split_external_symbol(symbol) == keys


@pytest.mark.parametrize("symbol", EXTERNAL_SYMBOLS_ACCEPTED)
def test_split_takes_every_accepted_name_and_loses_nothing(symbol):
    keys = split_external_symbol(symbol)
    written = "".join(f"[{key}]" if isinstance(key, int) else f".{key}" for key in keys)
    assert written.removeprefix(".") == symbol


@pytest.mark.parametrize("symbol", EXTERNAL_SYMBOLS_REJECTED)
def test_split_refuses_what_the_grammar_refuses(symbol):
    with pytest.raises(ValueError):
        split_external_symbol(symbol)
