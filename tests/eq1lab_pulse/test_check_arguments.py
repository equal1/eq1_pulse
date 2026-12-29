"""Tests for :func:`~eq1_pulse.utilities.check_arguments.check_arguments` (parameter sweeps, task T8).

The checker is advisory and nothing calls it, so these tests are the whole specification of what it
finds. Programs are built through the builder; payloads are ``ProgramArguments`` validated from the
plain mappings a caller would write. Every check in plan §16 appears here in both directions -- a
payload that fits (no findings) and one that does not (a finding naming the declaration, and for a
nesting drift both what the payload asserted and what the program says).
"""

from collections.abc import Callable
from typing import Literal

import pytest

from eq1_pulse.builder import (
    assign,
    build_sequence,
    expr,
    ext,
    extern_decl,
    external_block,
    for_,
    if_,
    param_decl,
    play,
    repeat,
    step_pulse,
    sub_sequence,
    sweep,
    sweep_decl,
    sweep_group,
    var,
    var_decl,
    wait,
)
from eq1_pulse.models import ParameterDecl, ValueLimits
from eq1_pulse.models.arguments import ProgramArguments
from eq1_pulse.models.sequence import OpSequence
from eq1_pulse.utilities.check_arguments import Finding, check_arguments


def _args(payload: object) -> ProgramArguments:
    """Validate *payload* into a :class:`ProgramArguments`, as a caller's mapping would be.

    :param payload: The raw invocation mapping
    :return: The validated payload
    """
    return ProgramArguments.model_validate(payload)


def _categories(findings: list[Finding]) -> list[str]:
    """Return the category of each finding, in order.

    :param findings: The findings to summarise
    :return: Their categories
    """
    return [finding.category for finding in findings]


# ---------------------------------------------------------------------------
# The happy path: plan §16's own example
# ---------------------------------------------------------------------------


_SECTION_16_PAYLOAD = {
    "parameters": {"n_shots": 1000},
    "sweeps": [
        {"detuning": {"mV": {"start": -20, "stop": 20, "num": 81}}},
        {
            "i_amp": {"mV": {"start": -1, "stop": 1, "num": 20}},
            "drive_freq": {"MHz": {"start": 4900, "stop": 5100, "num": 20}},
        },
        {"vg": {"start": -400, "stop": 400, "num": 20001}},
    ],
}


def _section_16_program() -> OpSequence:
    """Build a program whose structure is exactly §16's payload: ``[{detuning}, {i_amp, drive_freq}, {vg}]``.

    :return: The built sequence
    """
    with build_sequence() as seq:
        param_decl("n_shots", "int")
        sweep_decl("detuning", "float", unit="mV")
        with sweep_group():
            sweep_decl("i_amp", "float", unit="mV")
            sweep_decl("drive_freq", "float", unit="MHz")
        sweep_decl("vg", "float", unit="mV")
        var_decl("v", "float", unit="mV")
    return seq


def test_section_16_payload_against_matching_program_has_no_findings():
    """The example payload against a program with that exact structure: nothing is wrong."""
    assert check_arguments(_section_16_program(), _args(_SECTION_16_PAYLOAD)) == []


# ---------------------------------------------------------------------------
# Check 2 -- unit agreement
# ---------------------------------------------------------------------------


def test_volts_supplied_for_a_millivolt_declaration_is_a_finding():
    """The headline case: ``unit: V`` for a ``unit: mV`` sweep, compared as strings."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV")

    findings = check_arguments(seq, _args({"sweeps": [{"d": {"V": {"start": 0, "stop": 1, "num": 5}}}]}))

    assert _categories(findings) == ["unit"]
    assert "mV" in findings[0].message and "'V'" in findings[0].message


def test_a_unit_stated_for_a_unitless_declaration_is_a_finding():
    """A sweep declared with no unit, supplied with one, disagrees just as V-for-mV does."""
    with build_sequence() as seq:
        sweep_decl("d", "float")

    findings = check_arguments(seq, _args({"sweeps": [{"d": {"mV": {"start": 0, "stop": 1, "num": 5}}}]}))

    assert _categories(findings) == ["unit"]
    assert "without a unit" in findings[0].message


def test_matching_unit_produces_no_finding():
    """A stated unit that equals the declared one is fine."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV")

    assert check_arguments(seq, _args({"sweeps": [{"d": {"mV": {"start": 0, "stop": 1, "num": 5}}}]})) == []


def test_omitted_unit_produces_no_finding():
    """A value with no unit key is taken to be in the declared unit."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV")

    assert check_arguments(seq, _args({"sweeps": [{"d": {"start": 0, "stop": 1, "num": 5}}]})) == []


# ---------------------------------------------------------------------------
# Check 1 -- name coverage
# ---------------------------------------------------------------------------


def test_a_missing_required_sweep_is_a_finding():
    """A group member declared without a default and left out of the payload is reported."""
    with build_sequence() as seq:
        with sweep_group():
            sweep_decl("a", "float", unit="mV")
            sweep_decl("b", "float", unit="mV")

    findings = check_arguments(seq, _args({"sweeps": [{"a": {"start": 0, "stop": 1, "num": 5}}]}))

    assert any(f.category == "name-coverage" and "'b'" in f.message for f in findings)


def test_an_unknown_sweep_name_is_a_finding():
    """A payload naming a sweep the program does not declare is reported."""
    with build_sequence() as seq:
        sweep_decl("a", "float", unit="mV")

    findings = check_arguments(
        seq,
        _args(
            {
                "sweeps": [
                    {"a": {"start": 0, "stop": 1, "num": 5}},
                    {"ghost": {"start": 0, "stop": 1, "num": 5}},
                ]
            }
        ),
    )

    assert any(f.category == "name-coverage" and "'ghost'" in f.message for f in findings)


def test_an_unknown_parameter_name_is_a_finding():
    """Same for a parameter the program does not declare."""
    with build_sequence() as seq:
        param_decl("real", "int", default=1)

    findings = check_arguments(seq, _args({"parameters": {"bogus": 5}}))

    assert any(f.category == "name-coverage" and "'bogus'" in f.message for f in findings)


# ---------------------------------------------------------------------------
# Check 3 -- nesting agreement: one drift case per shape
# ---------------------------------------------------------------------------


def test_drift_two_levels_swapped():
    """Two solo sweeps supplied in the wrong order: each level names both sides."""
    with build_sequence() as seq:
        sweep_decl("a", "float", unit="mV")
        sweep_decl("b", "float", unit="mV")

    findings = check_arguments(
        seq,
        _args(
            {
                "sweeps": [
                    {"b": {"start": 0, "stop": 1, "num": 5}},
                    {"a": {"start": 0, "stop": 1, "num": 5}},
                ]
            }
        ),
    )

    nesting = [f for f in findings if f.category == "nesting"]
    assert len(nesting) == 2
    assert all("assert" in f.message and "program says" in f.message for f in nesting)


def test_drift_sweep_moved_into_a_group():
    """Two solo sweeps asserted as one group level: level count disagrees, both structures named."""
    with build_sequence() as seq:
        sweep_decl("a", "float", unit="mV")
        sweep_decl("b", "float", unit="mV")

    findings = check_arguments(
        seq,
        _args({"sweeps": [{"a": {"start": 0, "stop": 1, "num": 5}, "b": {"start": 0, "stop": 1, "num": 5}}]}),
    )

    assert _categories(findings) == ["nesting"]
    assert "[{a}, {b}]" in findings[0].message and "[{a, b}]" in findings[0].message


def test_drift_group_split_across_two_levels():
    """A declared group asserted as two separate levels."""
    with build_sequence() as seq:
        with sweep_group():
            sweep_decl("a", "float", unit="mV")
            sweep_decl("b", "float", unit="mV")

    findings = check_arguments(
        seq,
        _args(
            {
                "sweeps": [
                    {"a": {"start": 0, "stop": 1, "num": 5}},
                    {"b": {"start": 0, "stop": 1, "num": 5}},
                ]
            }
        ),
    )

    assert _categories(findings) == ["nesting"]
    assert "[{a, b}]" in findings[0].message and "[{a}, {b}]" in findings[0].message


def test_drift_one_level_too_many():
    """An extra asserted level: the count mismatch names both structures."""
    with build_sequence() as seq:
        sweep_decl("a", "float", unit="mV", default=[0.0, 1.0, 2.0])

    findings = check_arguments(
        seq,
        _args(
            {
                "sweeps": [
                    {"a": {"start": 0, "stop": 1, "num": 5}},
                    {"a_extra": {"start": 0, "stop": 1, "num": 5}},
                ]
            }
        ),
    )

    nesting = [f for f in findings if f.category == "nesting"]
    assert len(nesting) == 1
    assert "1 sweep level" in nesting[0].message and "supply 2" in nesting[0].message


# ---------------------------------------------------------------------------
# A transform-driven loop consumes its bases
# ---------------------------------------------------------------------------


def test_transform_driven_loop_consumes_its_base_sweep():
    """Plan §13 example C: a loop over transforms of one sweep, checked against a one-level payload."""
    with build_sequence() as seq:
        sweep_decl("detuning", "float", unit="mV")
        extern_decl("vg.m11", "float")
        extern_decl("vg.o1", "float", unit="mV")
        extern_decl("vg.m21", "float")
        extern_decl("vg.o2", "float", unit="mV")
        var_decl("p1", "float", unit="mV")
        var_decl("p2", "float", unit="mV")
        with for_(
            ["p1", "p2"],
            [
                sweep("detuning") * ext("vg.m11") + ext("vg.o1"),
                sweep("detuning") * ext("vg.m21") + ext("vg.o2"),
            ],
            axis="p1_p2",
        ):
            play("gate_1", step_pulse(duration="100ns", amplitude=var("p1")))
            play("gate_2", step_pulse(duration="100ns", amplitude=var("p2")))

    findings = check_arguments(seq, _args({"sweeps": [{"detuning": {"mV": {"start": -20, "stop": 20, "num": 81}}}]}))

    assert findings == []


# ---------------------------------------------------------------------------
# Check 4 -- group agreement
# ---------------------------------------------------------------------------


def test_group_with_unequal_supplied_lengths_is_a_finding():
    """A level with two entries of different lengths cannot advance on one index."""
    with build_sequence() as seq:
        with sweep_group():
            sweep_decl("a", "float", unit="mV")
            sweep_decl("b", "float", unit="mV")

    findings = check_arguments(
        seq,
        _args(
            {
                "sweeps": [
                    {
                        "a": {"start": 0, "stop": 1, "num": 5},
                        "b": {"start": 0, "stop": 1, "num": 8},
                    }
                ]
            }
        ),
    )

    assert _categories(findings) == ["group"]
    assert "a=5" in findings[0].message and "b=8" in findings[0].message


# ---------------------------------------------------------------------------
# Check 5 -- shape and limits
# ---------------------------------------------------------------------------


def test_shape_mismatch_is_a_finding():
    """``shape=(10,)`` pins ten items; a value with four is reported."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV", shape=(10,))

    findings = check_arguments(seq, _args({"sweeps": [{"d": {"start": 0, "stop": 1, "num": 4}}]}))

    assert _categories(findings) == ["shape"]
    assert "10" in findings[0].message and "4" in findings[0].message


def test_a_value_outside_declared_limits_is_a_finding():
    """An endpoint above the declared maximum is reported; units are not converted."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV", limits=ValueLimits(minimum=0, maximum=100))

    findings = check_arguments(seq, _args({"sweeps": [{"d": {"start": 0, "stop": 200, "num": 5}}]}))

    assert _categories(findings) == ["limits"]
    assert "maximum" in findings[0].message


# ---------------------------------------------------------------------------
# Everything at once
# ---------------------------------------------------------------------------


def test_three_distinct_problems_are_three_findings_in_one_call():
    """A required parameter left out, a wrong unit, and a shape mismatch -- all reported together."""
    with build_sequence() as seq:
        param_decl("p", "int")
        sweep_decl("d", "float", unit="mV", shape=(5,))

    findings = check_arguments(
        seq,
        _args({"sweeps": [{"d": {"V": {"start": 0, "stop": 1, "num": 8}}}]}),
    )

    assert sorted(_categories(findings)) == ["name-coverage", "shape", "unit"]


# ---------------------------------------------------------------------------
# Walking the program: nested scopes and body-bearing operations
# ---------------------------------------------------------------------------


def test_declarations_are_found_through_nested_scopes_and_bodies():
    """A loop consuming a sweep is found inside ``repeat`` and ``if_`` bodies, past a ``sub_sequence``."""
    with build_sequence() as seq:
        var_decl("flag", "bool")
        sweep_decl("d", "float", unit="mV")
        var_decl("x", "float", unit="mV")
        with sub_sequence():
            play("aux", step_pulse(duration="40ns", amplitude="10mV"))
        with repeat(3, var="shot"):
            with if_(var("flag")):
                with for_("x", sweep("d")):
                    play("gate", step_pulse(duration="40ns", amplitude=var("x")))

    # `d` is consumed by the loop, so it is the sole level -- a one-level payload fits.
    assert check_arguments(seq, _args({"sweeps": [{"d": {"mV": {"start": 0, "stop": 1, "num": 5}}}]})) == []
    # and a mismatched nesting is still caught from inside those bodies.
    findings = check_arguments(seq, _args({"sweeps": []}))
    assert any(f.category == "nesting" for f in findings)


def test_array_valued_argument_is_measured_for_group_and_shape():
    """A bare list argument has a length and endpoints like a compact form does."""
    with build_sequence() as seq:
        with sweep_group():
            sweep_decl("a", "float", unit="mV")
            sweep_decl("b", "float", unit="mV")

    findings = check_arguments(seq, _args({"sweeps": [{"a": [0.0, 1.0, 2.0], "b": [0.0, 1.0]}]}))

    assert _categories(findings) == ["group"]
    assert "a=3" in findings[0].message and "b=2" in findings[0].message


def test_limit_bound_stated_as_a_wrapped_quantity_in_a_matching_unit():
    """A ``minimum`` written ``{"mV": 0}`` is compared to an mV-declared sweep without conversion."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV", limits=ValueLimits(minimum={"mV": 0}))

    findings = check_arguments(seq, _args({"sweeps": [{"d": [-5.0, 0.0, 5.0]}]}))

    assert _categories(findings) == ["limits"]
    assert "minimum" in findings[0].message


def test_limit_bound_in_a_different_unit_is_skipped_not_converted():
    """A bound stated in V against an mV value is not comparable, and is not guessed at."""
    with build_sequence() as seq:
        sweep_decl("d", "float", unit="mV", limits=ValueLimits(minimum={"V": 0}))

    assert check_arguments(seq, _args({"sweeps": [{"d": [-5.0, 0.0, 5.0]}]})) == []


def test_finding_str_is_category_tagged():
    """``str(Finding)`` renders ``[category] message`` for a log line."""
    assert str(Finding("unit", "d was mV")) == "[unit] d was mV"


def test_a_sweep_iterated_twice_takes_the_first_loops_place():
    """A sweep may be iterated by several loops -- one per unrolled copy -- and nests once, at the first."""
    with build_sequence() as seq:
        sweep_decl("a", "float", unit="mV")
        sweep_decl("b", "float", unit="mV")
        var_decl("x", "float", unit="mV")
        var_decl("y", "float", unit="mV")
        with for_("x", sweep("a")):
            with for_("y", sweep("b")):
                pass
        with for_("x", sweep("a")):
            pass
    payload = {"sweeps": [{"a": {"start": 0, "stop": 1, "num": 5}}, {"b": {"start": 0, "stop": 1, "num": 3}}]}
    assert check_arguments(seq, _args(payload)) == []


# ---------------------------------------------------------------------------
# dtypes, sweep values and parameters
# ---------------------------------------------------------------------------


def _typed_program() -> OpSequence:
    """Build a program with an int delay sweep used as a duration, and limited parameters.

    :return: The built sequence
    """
    with build_sequence() as seq:
        sweep_decl("tau", "int", unit="ns")
        # The builder's param_decl() takes no limits.
        amp = {"name": "amp", "dtype": "float", "unit": "mV", "limits": {"minimum": {"mV": 0}, "maximum": {"mV": 100}}}
        count = {"name": "n", "dtype": "int", "default": 1, "limits": {"allowed": [1, 2, 4]}}
        seq.items.extend(ParameterDecl.model_validate({"param_decl": decl}) for decl in (amp, count))
        var_decl("t", "int", unit="ns")
        with for_("t", sweep("tau")):
            wait("q", duration=var("t"))
    return seq


def _check_typed(tau: object = (4, 8), **parameters: object) -> list[Finding]:
    """Check arguments against :func:`_typed_program`.

    :param tau: The sweep's values
    :param parameters: The parameters, ``amp`` defaulting to a value that fits
    :return: The findings
    """
    supplied = {"amp": {"mV": 1}, **parameters}
    values = tau if isinstance(tau, dict) else list(tau)  # type: ignore[call-overload]
    return check_arguments(_typed_program(), _args({"parameters": supplied, "sweeps": [{"tau": values}]}))


@pytest.mark.parametrize("tau", [(4, 8), (4.0, 8.0), {"start": 0, "stop": 8, "num": 3}])
def test_values_that_fit_produce_no_finding(tau: object):
    """Whole floats are integers, and a linear space is read as its items."""
    assert _check_typed(tau) == []


@pytest.mark.parametrize("tau", [(1.5,), {"start": 0, "stop": 1, "num": 3}, {"start": 0, "stop": 1.5, "step": 0.5}])
def test_a_sweep_value_of_another_dtype_is_a_finding(tau: object):
    """A fraction supplied for an ``int`` sweep, in any of the forms a sweep takes."""
    assert _categories(_check_typed(tau)) == ["dtype"]


def test_a_boolean_sweep_takes_booleans():
    """An array of booleans is loaded as one of 0 and 1."""
    with build_sequence() as seq:
        sweep_decl("on", "bool")

    assert check_arguments(seq, _args({"sweeps": [{"on": [True, False]}]})) == []
    assert _categories(check_arguments(seq, _args({"sweeps": [{"on": [0, 2]}]}))) == ["dtype"]


def test_an_empty_sweep_is_a_finding():
    """A sweep of no items runs nothing."""
    assert _categories(_check_typed(())) == ["value"]


def test_a_negative_duration_sweep_is_a_finding():
    """The loop variable over ``tau`` is a wait's duration."""
    (finding,) = _check_typed((-4, 4))
    assert finding.category == "value"
    assert "duration" in finding.message


def test_a_negative_offset_to_a_duration_is_accepted():
    """``100ns + tau`` can mean a negative ``tau``."""
    with build_sequence() as seq:
        sweep_decl("tau", "int", unit="ns")
        var_decl("t", "int", unit="ns")
        with for_("t", sweep("tau")):
            wait("q", duration=expr(var("t")) + expr({"ns": 100}))

    assert check_arguments(seq, _args({"sweeps": [{"tau": [-4, 4]}]})) == []


@pytest.mark.parametrize(
    ("parameters", "category"),
    [
        ({"amp": {"V": 0.001}}, "unit"),
        ({"amp": {"mV": [1, 1]}}, "dtype"),
        ({"amp": {"mV": 101}}, "limits"),
        ({"amp": {"mV": -1}}, "limits"),
        ({"n": 2.5}, "dtype"),
        ({"n": 3}, "limits"),
    ],
)
def test_a_parameter_outside_its_declaration_is_a_finding(parameters: dict[str, object], category: str):
    """A parameter's unit, dtype and limits, each on its own."""
    assert category in _categories(_check_typed(**parameters))


@pytest.mark.parametrize("dtype", ["float", "complex"])
def test_a_complex_array_has_no_limits_to_compare(dtype: Literal["float", "complex"]):
    """Its real parts are not its span; a ``float`` sweep still reports the dtype."""
    with build_sequence() as seq:
        sweep_decl("a", dtype, limits=ValueLimits(minimum=1, maximum=2, allowed=[1, 2]))

    findings = check_arguments(seq, _args({"sweeps": [{"a": [[1, 2], [3, 4]]}]}))

    assert _categories(findings) == ([] if dtype == "complex" else ["dtype"])


def _limited(limits: ValueLimits, values: object) -> list[str]:
    """Check *values* for a ``float`` sweep declared with *limits*, returning the categories found."""
    with build_sequence() as seq:
        sweep_decl("a", "float", limits=limits)

    return _categories(check_arguments(seq, _args({"sweeps": [{"a": values}]})))


@pytest.mark.parametrize(
    ("limits", "values"),
    [
        (ValueLimits(allowed=[0, 0.1, 0.2, 0.3]), {"start": 0, "stop": 0.3, "step": 0.1}),
        (ValueLimits(allowed=[0, 0.3]), [0.3 - 0.1 - 0.2, 0.3]),
        (ValueLimits(maximum=0.3), [0.1 * 3]),
        (ValueLimits(minimum=0), [0.3 - 0.1 - 0.2, 1.0]),
    ],
)
def test_a_rounding_step_is_within_limits(limits: ValueLimits, values: object):
    """Computed values are compared with the declared ones up to rounding."""
    assert _limited(limits, values) == []


@pytest.mark.parametrize(
    ("limits", "values"),
    [
        (ValueLimits(allowed=[1e-9, 1.0]), [1.9e-9]),
        (ValueLimits(allowed=[0]), [1e-15]),
        (ValueLimits(allowed=[]), [1.0]),
        (ValueLimits(maximum=1e-9), [2e-9]),
        (ValueLimits(minimum=0), [-1e-15]),
    ],
)
def test_the_tolerance_does_not_reach_another_value(limits: ValueLimits, values: object):
    """A small value stays distinct from another one, and nothing is in an empty ``allowed``."""
    assert _limited(limits, values) == ["limits"]


@pytest.mark.parametrize("values", [{"start": 0, "stop": 1, "num": 2}, [0.0, 1.0]])
def test_a_boolean_sweep_takes_0_and_1_written_as_floats(values: object):
    """A linear space gives floats."""
    with build_sequence() as seq:
        sweep_decl("on", "bool")

    assert check_arguments(seq, _args({"sweeps": [{"on": values}]})) == []


def _waits_in_a_loop(body: Callable[[], None]) -> list[str]:
    """Check a negative sweep of ``t``, *body* being run in the loop over it."""
    with build_sequence() as seq:
        sweep_decl("t", "int", unit="ns")
        var_decl("t", "int", unit="ns")
        with for_("t", sweep("t")):
            body()

    return _categories(check_arguments(seq, _args({"sweeps": [{"t": [-4, 4]}]})))


def _wait_on_t() -> None:
    wait("q", duration=var("t"))


def _under_a_counter_of_the_name() -> None:
    with repeat(2, var="t", axis="again"):
        _wait_on_t()


def _after_an_assignment() -> None:
    assign("t", 4)
    _wait_on_t()


def _after_a_branch_that_assigns() -> None:
    var_decl("flag", "bool")
    with if_(var("flag")):
        assign("t", 4)
    _wait_on_t()


def _after_an_external_block_that_writes() -> None:
    external_block(program="cal.tune", channels={"q": "q"}, results={"best": "t"}, duration={"ns": 40})
    _wait_on_t()


def _under_a_declaration_of_the_name() -> None:
    with sub_sequence():
        var_decl("t", "int", unit="ns")
        _wait_on_t()


@pytest.mark.parametrize(
    "body",
    [
        _under_a_counter_of_the_name,
        _after_an_assignment,
        _after_a_branch_that_assigns,
        _after_an_external_block_that_writes,
        _under_a_declaration_of_the_name,
    ],
)
def test_a_loop_variable_that_was_replaced_is_not_its_sweep(body: Callable[[], None]):
    """A duration read from the name after that is not one of the sweep's items."""
    assert _waits_in_a_loop(body) == []


def _before_an_assignment() -> None:
    _wait_on_t()
    assign("t", 4)


def _after_a_counter_of_the_name() -> None:
    with repeat(2, var="t", axis="again"):
        pass
    _wait_on_t()


def _after_a_write_to_a_shadowing_variable() -> None:
    with sub_sequence():
        var_decl("t", "int", unit="ns")
        assign("t", 4)
    _wait_on_t()


@pytest.mark.parametrize(
    "body", [_wait_on_t, _before_an_assignment, _after_a_counter_of_the_name, _after_a_write_to_a_shadowing_variable]
)
def test_a_loop_variable_still_stands_for_its_sweep(body: Callable[[], None]):
    """A negative item reaches the duration."""
    assert _waits_in_a_loop(body) == ["value"]


@pytest.mark.parametrize("first_body", [None, _after_an_assignment])
def test_a_later_loop_binds_the_name_to_its_sweep_again(first_body: Callable[[], None] | None):
    """Whatever an earlier loop did with the variable."""
    with build_sequence() as seq:
        sweep_decl("t", "int", unit="ns")
        var_decl("t", "int", unit="ns")
        with for_("t", sweep("t"), axis="first"):
            if first_body is not None:
                first_body()
        with for_("t", sweep("t"), axis="second"):
            _wait_on_t()

    assert _categories(check_arguments(seq, _args({"sweeps": [{"t": [-4, 4]}]}))) == ["value"]
