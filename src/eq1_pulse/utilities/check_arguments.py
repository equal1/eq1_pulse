"""Check a :class:`~eq1_pulse.models.arguments.ProgramArguments` against the program it invokes.

A stored program invoked with *the wrong* ranges is still a valid program: the IR cannot tell on
its own. Two failures matter enough to catch, and
neither is visible to a model validator, because an invocation is not part of the program being
validated:

* a sweep declared in ``mV`` supplied in ``V`` -- both are numbers, the program runs 1000x off and
  looks fine;
* arguments that do not match the program's declared nesting -- a missing sweep, a group supplied
  with unequal lengths, a name that is not swept, or a level in the wrong place.

A value can also be one the declaration rules out: of another ``dtype``, outside its ``limits``,
or, for a sweep, empty or negative where it is used as a duration.

:func:`check_arguments` walks a program's declarations and its loop nesting, derives its sweep
structure -- unconsumed sweeps in declaration order, then consumed sweeps in
``for_`` nesting order -- and reports every disagreement it finds rather than raising on the first.
A user with three mistakes learns all three in one run.

**Advisory, and in** :mod:`~eq1_pulse.utilities` **rather than** :mod:`~eq1_pulse.models`. The
payload is data the IR owns (:class:`~eq1_pulse.models.arguments.ProgramArguments`), but
matching one against a particular program is analysis no field validator can perform -- it needs
both the program and the arguments in scope at once. Nothing calls this automatically, and it
imports nothing from :mod:`~eq1_pulse.builder`.

**Units are compared as strings, never converted.** ``"mV" != "V"`` is a finding; deciding the two
are 1000 apart is not this function's business and contradicts #6. An argument that states no unit
is accepted as being in the declared one -- that is not a finding.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sized
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
from pydantic import BaseModel, RootModel

from ..models.arguments import ProgramArguments, QualifiedSweepValue
from ..models.basic_types import LinSpace, Range
from ..models.channel_ops import Measure, Record
from ..models.data_ops import Assign, Discriminate, ParameterDecl, VariableDecl
from ..models.expressions import ExprBase, IndexExpr, SweepExpr, SymbolExpr, sweep_names_in
from ..models.external_block import ExternalBlock
from ..models.reference_types import VariableRef
from ..models.schema_marks import DIMENSION_KEY, field_marks
from ..models.sequence import Conditional, Iteration, OpSequence, Repetition, Strict, Switch, Unrolled, While
from ..models.sweeps import SweepDecl, SweepGroup

if TYPE_CHECKING:
    from ..models.arguments import SweepArgument
    from ..models.data_ops import ValueLimits
    from ..models.sweeps import SweepSpec

__all__ = ("Finding", "check_arguments")


@dataclass(frozen=True)
class Finding:
    """One problem :func:`check_arguments` found matching a payload to a program.

    :ivar category: A short slug grouping the finding -- ``"name-coverage"``, ``"unit"``,
        ``"nesting"``, ``"group"``, ``"dtype"``, ``"value"``, ``"shape"`` or ``"limits"``.
    :ivar message: A human-readable description naming the declaration and what is wrong. Nesting
        findings name *both* what the payload asserted and what the program says.
    """

    category: str
    message: str

    def __str__(self) -> str:
        """Render the finding as ``[category] message``."""
        return f"[{self.category}] {self.message}"


@dataclass
class _Declarations:
    """What a walk of the program found: the sweep and parameter declarations, and the loop levels.

    :ivar sweep_specs: Every declared sweep by name, group members included -- the body carrying
        ``unit``, ``shape``, ``default`` and ``limits``.
    :ivar sweep_levels: One entry per declaration in *declaration order*: a singleton for a
        :class:`~eq1_pulse.models.sweeps.SweepDecl`, the full member set for a
        :class:`~eq1_pulse.models.sweeps.SweepGroup`.
    :ivar parameters: Every declared parameter by name.
    :ivar consuming_levels: The sweeps each ``for_`` consumes, in nesting (pre-order) order, with
        loops that consume nothing left out. A zipped loop over a group is one entry of several
        names.
    :ivar duration_sweeps: The sweeps whose items are used as durations as they are: a loop variable
        iterating one, or an item read by index, standing alone in a time field.
    """

    sweep_specs: dict[str, SweepSpec] = field(default_factory=dict)
    sweep_levels: list[frozenset[str]] = field(default_factory=list)
    parameters: dict[str, ParameterDecl] = field(default_factory=dict)
    consuming_levels: list[frozenset[str]] = field(default_factory=list)
    duration_sweeps: set[str] = field(default_factory=set)


def _gather_durations(value: Any, bound: dict[str, str], found: _Declarations) -> None:
    """Record the sweeps *value* uses as durations, at any depth, operations' bodies excluded.

    Only an item used as it is counts: in ``100ns + tau`` a negative ``tau`` can be meant.

    :param value: An operation, or anything nested in one
    :param bound: The loop variables in scope that iterate a sweep, against its name
    :param found: The accumulator to fill
    """
    if isinstance(value, OpSequence | RootModel):
        return
    if isinstance(value, list | tuple):
        for each in value:
            _gather_durations(each, bound, found)
    elif isinstance(value, dict):
        for each in value.values():
            _gather_durations(each, bound, found)
    elif isinstance(value, BaseModel):
        for name, each in value.__dict__.items():
            model_field = type(value).model_fields.get(name)
            if model_field is not None and field_marks(model_field.annotation).get(DIMENSION_KEY) == "time":
                node = each.symbol if isinstance(each, SymbolExpr) else each
                if isinstance(node, VariableRef) and node.var in bound:
                    found.duration_sweeps.add(bound[node.var])
                elif isinstance(node, IndexExpr) and isinstance(node.operand, SweepExpr):
                    found.duration_sweeps.add(node.operand.sweep)
            _gather_durations(each, bound, found)


def _bound_by(iteration: Iteration) -> dict[str, str]:
    """Return the loop variables of *iteration* that iterate a sweep as it is, against its name.

    :param iteration: The loop operation to inspect
    :return: ``{variable: sweep}``
    """
    refs = iteration.var if isinstance(iteration.var, list) else [iteration.var]
    items = iteration.items if isinstance(iteration.items, list) else [iteration.items]
    return {ref.var: item.sweep for ref, item in zip(refs, items, strict=False) if isinstance(item, SweepExpr)}


def _consumed_by(iteration: Iteration) -> frozenset[str]:
    """Return the sweep names *iteration* consumes: every sweep its ``items`` trees read.

    :func:`~eq1_pulse.models.expressions.sweep_names_in` over each item that is an expression, so an
    inline transform consumes its bases exactly as a bare reference does, and index iteration
    (``indices(len_(sweep("vg")))``) consumes nothing, since a
    :class:`~eq1_pulse.models.expressions.LenExpr` reads no sweep through itself.

    :param iteration: The loop operation to inspect
    :return: The names it consumes, possibly empty
    """
    items = iteration.items if isinstance(iteration.items, list) else [iteration.items]
    names: set[str] = set()
    for item in items:
        if isinstance(item, ExprBase):
            names |= sweep_names_in(item)
    return frozenset(names)


def _written_by(item: object) -> set[str]:
    """Return the variables the operation *item* writes.

    :param item: An operation without a body
    :return: Their names
    """
    if isinstance(item, Assign | Discriminate):
        return {item.target.var}
    if isinstance(item, Record | Measure):
        return {item.var.var}
    if isinstance(item, ExternalBlock) and item.results is not None:
        return {ref.var for ref in item.results.values()}
    return set()


def _gather(sequence: OpSequence, found: _Declarations, bound: dict[str, str]) -> set[str]:
    """Walk *sequence* pre-order, recording declarations and consuming loops into *found*.

    Declarations are collected without regard to their scope -- a program from the builder has no
    colliding names, and this is advisory. Declaration order is pre-order position; loop nesting order
    is the order the loops are entered, so an outer loop precedes the loops in its body.

    A loop variable stops standing for its sweep where its name is declared or bound again, for that
    scope, and where it is written, from there on: a write in a nested body counts too, as a missed
    finding is better than a false one.

    :param sequence: The operation sequence to walk
    :param found: The accumulator to fill
    :param bound: The loop variables in scope that iterate a sweep, against its name; changed in place
    :return: The names written here that belong to an enclosing scope
    """
    own: set[str] = set()
    written: set[str] = set()
    for item in sequence.items:
        _gather_durations(item, bound, found)
        writes: set[str] = set()
        if isinstance(item, OpSequence):
            writes = _gather(item, found, dict(bound))
        elif isinstance(item, SweepDecl):
            found.sweep_specs[item.name] = item
            found.sweep_levels.append(frozenset({item.name}))
        elif isinstance(item, SweepGroup):
            members = frozenset(spec.name for spec in item.sweeps)
            for spec in item.sweeps:
                found.sweep_specs[spec.name] = spec
            found.sweep_levels.append(members)
        elif isinstance(item, VariableDecl | ParameterDecl):
            if isinstance(item, ParameterDecl):
                found.parameters[item.name] = item
            own.add(item.name)
            bound.pop(item.name, None)
        elif isinstance(item, Iteration):
            # A sweep may be iterated by several loops -- one per unrolled copy, say; it takes its
            # place in the nesting order from the first.
            already = frozenset().union(*found.consuming_levels)
            consumed = _consumed_by(item) - already
            if consumed:
                found.consuming_levels.append(consumed)
            # A loop variable reused by an inner loop no longer stands for the outer one's sweep.
            rebound = {ref.var for ref in (item.var if isinstance(item.var, list) else [item.var])}
            inner = {name: sweep for name, sweep in bound.items() if name not in rebound}
            writes = _gather(item.body, found, inner | _bound_by(item)) - rebound
        elif isinstance(item, Repetition):
            counter = set() if item.var is None else {item.var.var}
            inner = {name: sweep for name, sweep in bound.items() if name not in counter}
            writes = _gather(item.body, found, inner) - counter
        elif isinstance(item, While | Strict):
            writes = _gather(item.body, found, dict(bound))
        elif isinstance(item, Conditional):
            # One branch runs, so a write in one says nothing about the other.
            writes = _gather(item.body, found, dict(bound))
            if item.else_ is not None:
                writes |= _gather(item.else_, found, dict(bound))
        elif isinstance(item, Switch):
            for body in item.bodies():
                writes |= _gather(body, found, dict(bound))
        elif isinstance(item, Unrolled):
            # The copies run one after another.
            for body in item.bodies:
                writes |= _gather(body, found, {name: sweep for name, sweep in bound.items() if name not in writes})
        else:
            writes = _written_by(item)
        # A write to a name this sequence declares is that variable's, not an enclosing one's.
        for name in writes - own:
            bound.pop(name, None)
            written.add(name)
    return written


def _program_structure(found: _Declarations) -> list[frozenset[str]]:
    """Derive the program's sweep nesting.

    Unconsumed sweeps first, in declaration order and one level each (a group is one level); then
    the consumed sweeps, in ``for_`` nesting order.

    :param found: The declarations and loops from :func:`_gather`
    :return: The levels, outermost first
    """
    consumed_names: set[str] = set()
    for level in found.consuming_levels:
        consumed_names |= level

    structure: list[frozenset[str]] = [level for level in found.sweep_levels if not (level & consumed_names)]
    structure.extend(found.consuming_levels)
    return structure


def _fmt_level(level: Iterable[str]) -> str:
    """Format one nesting level as ``{a, b}`` with names sorted.

    :param level: The sweep names in the level
    :return: The formatted level
    """
    return "{" + ", ".join(sorted(level)) + "}"


def _fmt_structure(levels: Iterable[Iterable[str]]) -> str:
    """Format a whole nesting structure as ``[{a}, {b, c}]``.

    :param levels: The levels, outermost first
    :return: The formatted structure
    """
    return "[" + ", ".join(_fmt_level(level) for level in levels) + "]"


def _unit_of(value: SweepArgument) -> str | None:
    """Return the unit a supplied sweep value states, or :obj:`None` if it states none.

    :param value: One entry of a supplied level
    :return: The unit key of a :class:`~eq1_pulse.models.arguments.QualifiedSweepValue`, else
        :obj:`None`
    """
    if isinstance(value, QualifiedSweepValue):
        return next(iter(value.root))
    return None


def _inner(value: SweepArgument) -> object:
    """Return the bare sweep value a level entry carries, unwrapping the unit key if there is one.

    :param value: One entry of a supplied level
    :return: The :class:`~eq1_pulse.models.basic_types.LinSpace`,
        :class:`~eq1_pulse.models.basic_types.Range` or array underneath
    """
    if isinstance(value, QualifiedSweepValue):
        return value.root[next(iter(value.root))]
    return value


def _length_of(value: SweepArgument) -> int | None:
    """Return how many items a supplied sweep value has, or :obj:`None` if that is not knowable.

    :class:`~eq1_pulse.models.basic_types.LinSpace`, :class:`~eq1_pulse.models.basic_types.Range`
    and an array are all :class:`~collections.abc.Sized`.

    :param value: One entry of a supplied level
    :return: The item count, or :obj:`None`
    """
    inner = _inner(value)
    return len(inner) if isinstance(inner, Sized) else None


def _endpoints_of(value: SweepArgument) -> tuple[float, float] | None:
    """Return the smallest and largest value a supplied sweep spans, or :obj:`None`.

    Reads ``start``/``stop`` off a :class:`~eq1_pulse.models.basic_types.LinSpace` or
    :class:`~eq1_pulse.models.basic_types.Range`, and the min/max off an array. Only real values
    have endpoints to bound; a complex or non-numeric sweep returns :obj:`None`.

    :param value: One entry of a supplied level
    :return: ``(low, high)``, or :obj:`None` if the span is not a pair of real numbers
    """
    inner = _inner(value)
    start = getattr(inner, "start", None)
    stop = getattr(inner, "stop", None)
    if isinstance(start, int | float) and isinstance(stop, int | float):
        return (float(min(start, stop)), float(max(start, stop)))
    # `float` of a numpy complex only warns, and would give the span of the real parts.
    if not isinstance(inner, Iterable) or (isinstance(inner, np.ndarray) and np.iscomplexobj(inner)):
        return None
    try:
        values = [float(item) for item in inner]
    except (TypeError, ValueError):
        return None
    return (min(values), max(values)) if values else None


def _quantity(value: object) -> tuple[str | None, object] | None:
    """Split a :data:`~eq1_pulse.models.data_ops.SymbolValue` into its unit and its number.

    :param value: A plain value, or a quantity whose wire form is ``{unit: number}``
    :return: ``(unit_or_None, number)``, or :obj:`None` if it is neither
    """
    if isinstance(value, bool | int | float | complex):
        return (None, value)
    if isinstance(value, BaseModel):
        dumped = value.model_dump()
        if isinstance(dumped, dict) and len(dumped) == 1:
            unit, number = next(iter(dumped.items()))
            return (str(unit), complex(*number) if isinstance(number, list | tuple) else number)
    return None


def _scalar_and_unit(bound: object) -> tuple[float, str | None] | None:
    """Reduce a declared :data:`~eq1_pulse.models.data_ops.SymbolValue` bound to a number and a unit.

    :param bound: A ``limits`` value, or a supplied parameter: a plain number, or a quantity
    :return: ``(number, unit_or_None)``, or :obj:`None` if it is not a real scalar
    """
    quantity = _quantity(bound)
    if quantity is None:
        return None
    unit, number = quantity
    if isinstance(number, int | float) and not isinstance(number, bool):
        return (float(number), unit)
    return None


def _fits(item: object, dtype: str) -> bool:
    """Whether *item* is a value of *dtype*: a whole float is an ``int``, 0 and 1, whole or float, are ``bool``.

    An array of booleans is loaded as one of 0 and 1, so those are how a ``bool`` sweep arrives.

    :param item: One supplied number
    :param dtype: The declared dtype
    :return: :obj:`True` if it fits
    """
    if dtype == "bool":
        return isinstance(item, int | float | np.integer | np.floating | np.bool_) and item in (0, 1)
    if isinstance(item, bool | np.bool_):
        return False
    if dtype == "int":
        return isinstance(item, int | np.integer) or (
            isinstance(item, float | np.floating) and float(item).is_integer()
        )
    if dtype == "float":
        return isinstance(item, int | float | np.integer | np.floating)
    return dtype == "complex" and isinstance(item, int | float | complex | np.number)


def _items_of(value: SweepArgument) -> list[Any]:
    """Return the items of a supplied sweep value, or none if they are not knowable.

    :param value: One entry of a supplied level
    :return: Its items
    """
    inner = _inner(value)
    # Iterating a `LinSpace` or a `Range`, being a model, would give its fields.
    if isinstance(inner, LinSpace):
        return list(np.linspace(inner.start, inner.stop, inner.num).tolist())
    if isinstance(inner, Range):
        return [inner.start + inner.directional_step * index for index in range(inner.num)]
    return list(inner.tolist()) if isinstance(inner, np.ndarray) else []


def _check_dtypes(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check that every supplied value is of its declaration's ``dtype``.

    :param found: The program's declarations
    :param arguments: The payload
    :return: One finding per sweep or parameter with a value of another type
    """
    findings: list[Finding] = []
    for level in arguments.sweeps:
        for name, value in level.items():
            spec = found.sweep_specs.get(name)
            if spec is None:
                continue
            wrong = [item for item in _items_of(value) if not _fits(item, spec.dtype)]
            if wrong:
                findings.append(
                    Finding("dtype", f"sweep {name!r} is declared {spec.dtype} but supplied with {wrong[0]!r}")
                )
    for name, argument in sorted(arguments.parameters.items()):
        decl = found.parameters.get(name)
        quantity = _quantity(argument)
        # An array parameter has no scalar form to supply; `shape` is the compiler's to check.
        if decl is None or decl.shape is not None or quantity is None:
            continue
        if not _fits(quantity[1], decl.dtype):
            findings.append(
                Finding("dtype", f"parameter {name!r} is declared {decl.dtype} but supplied with {quantity[1]!r}")
            )
    return findings


def _check_sweep_values(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check that no supplied sweep is empty, and none used as a duration goes negative.

    :param found: The program's declarations
    :param arguments: The payload
    :return: One finding per empty or negative sweep
    """
    findings: list[Finding] = []
    for level in arguments.sweeps:
        for name, value in level.items():
            if name not in found.sweep_specs:
                continue
            if _length_of(value) == 0:
                findings.append(Finding("value", f"sweep {name!r} is supplied with no items"))
            elif name in found.duration_sweeps:
                span = _endpoints_of(value)
                if span is not None and span[0] < 0:
                    findings.append(
                        Finding("value", f"sweep {name!r} is used as a duration but spans down to {span[0]}")
                    )
    return findings


def _check_name_coverage(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check that every required declaration is supplied and every argument names a declaration.

    :param found: The program's declarations
    :param arguments: The payload
    :return: One finding per uncovered declaration or unknown argument
    """
    findings: list[Finding] = []

    supplied_sweeps = {name for level in arguments.sweeps for name in level}
    for name in sorted(supplied_sweeps - set(found.sweep_specs)):
        findings.append(
            Finding("name-coverage", f"the arguments supply sweep {name!r}, which the program does not declare")
        )
    for name, spec in sorted(found.sweep_specs.items()):
        if spec.default is None and name not in supplied_sweeps:
            findings.append(Finding("name-coverage", f"sweep {name!r} is declared without a default but not supplied"))

    for name in sorted(set(arguments.parameters) - set(found.parameters)):
        findings.append(
            Finding("name-coverage", f"the arguments supply parameter {name!r}, which the program does not declare")
        )
    for name, decl in sorted(found.parameters.items()):
        if decl.default is None and name not in arguments.parameters:
            findings.append(
                Finding("name-coverage", f"parameter {name!r} is declared without a default but not supplied")
            )

    return findings


def _check_units(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check that a stated unit equals the declared one, as strings, never converting.

    :param found: The program's declarations
    :param arguments: The payload
    :return: One finding per unit disagreement
    """
    findings: list[Finding] = []
    for level in arguments.sweeps:
        for name, value in level.items():
            spec = found.sweep_specs.get(name)
            if spec is None:
                continue
            stated = _unit_of(value)
            if stated is None:
                continue
            if spec.unit is None:
                findings.append(
                    Finding("unit", f"sweep {name!r} is declared without a unit but supplied in {stated!r}")
                )
            elif stated != spec.unit:
                findings.append(
                    Finding(
                        "unit",
                        f"sweep {name!r} is declared in {spec.unit!r} but supplied in {stated!r}; "
                        "units are compared, never converted",
                    )
                )
    for name, argument in sorted(arguments.parameters.items()):
        decl = found.parameters.get(name)
        quantity = _quantity(argument)
        if decl is None or quantity is None or quantity[0] is None:
            continue
        stated = quantity[0]
        if decl.unit is None:
            findings.append(
                Finding("unit", f"parameter {name!r} is declared without a unit but supplied in {stated!r}")
            )
        elif stated != decl.unit:
            findings.append(
                Finding(
                    "unit",
                    f"parameter {name!r} is declared in {decl.unit!r} but supplied in {stated!r}; "
                    "units are compared, never converted",
                )
            )
    return findings


def _check_nesting(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check the supplied levels against the program's structure, position by position.

    :param found: The program's declarations
    :param arguments: The payload
    :return: A single finding for a level-count mismatch, or one per level in the wrong place --
        each naming both what the payload asserted and what the program says
    """
    structure = _program_structure(found)
    supplied = [frozenset(level) for level in arguments.sweeps]

    if len(structure) != len(supplied):
        return [
            Finding(
                "nesting",
                f"the program has {len(structure)} sweep level(s) {_fmt_structure(structure)}, "
                f"but the arguments supply {len(supplied)} {_fmt_structure(supplied)}",
            )
        ]

    findings: list[Finding] = []
    for index, (want, got) in enumerate(zip(structure, supplied, strict=True)):
        if want != got:
            findings.append(
                Finding(
                    "nesting",
                    f"sweep level {index}: the arguments assert {_fmt_level(got)}, "
                    f"but the program says {_fmt_level(want)}",
                )
            )
    return findings


def _check_groups(arguments: ProgramArguments) -> list[Finding]:
    """Check that every entry in a multi-entry level has the same length.

    A level is a group precisely because its members advance on one index, so unequal lengths are
    the failure it exists to prevent. Entries whose length is not knowable yet are skipped.

    :param arguments: The payload
    :return: One finding per group with unequal supplied lengths
    """
    findings: list[Finding] = []
    for index, level in enumerate(arguments.sweeps):
        if len(level) < 2:
            continue
        lengths = {name: length for name, value in level.items() if (length := _length_of(value)) is not None}
        if len(set(lengths.values())) > 1:
            spelled = ", ".join(f"{name}={length}" for name, length in sorted(lengths.items()))
            findings.append(
                Finding("group", f"sweep level {index} is a group, but its entries have unequal lengths: {spelled}")
            )
    return findings


def _check_shape_and_limits(found: _Declarations, arguments: ProgramArguments) -> list[Finding]:
    """Check a supplied value against its declaration's ``shape`` and ``limits``.

    ``shape`` pins an exact item count. ``limits`` bounds each item; the supplied endpoints must lie
    within ``minimum``/``maximum``, and a bound stated in a different unit than the value is skipped
    rather than converted.

    :param found: The program's declarations
    :param arguments: The payload
    :return: One finding per shape or limit violation
    """
    findings: list[Finding] = []
    for level in arguments.sweeps:
        for name, value in level.items():
            spec = found.sweep_specs.get(name)
            if spec is None:
                continue

            if spec.shape is not None and len(spec.shape) == 1:
                length = _length_of(value)
                if length is not None and length != spec.shape[0]:
                    findings.append(
                        Finding(
                            "shape",
                            f"sweep {name!r} declares shape {tuple(spec.shape)} "
                            f"({spec.shape[0]} items) but the supplied value has {length}",
                        )
                    )

            if spec.limits is not None:
                findings.extend(_limit_findings(name, spec, value))

    for name, argument in sorted(arguments.parameters.items()):
        decl = found.parameters.get(name)
        supplied = _scalar_and_unit(argument)
        if decl is None or decl.limits is None or supplied is None:
            continue
        number, unit = supplied
        findings.extend(
            _bound_findings(f"parameter {name!r} is", decl.limits, unit or decl.unit, number, number, [number])
        )
    return findings


def _limit_findings(name: str, spec: SweepSpec, value: SweepArgument) -> list[Finding]:
    """Return findings for *value* falling outside *spec*'s declared ``minimum`` / ``maximum``.

    :param name: The sweep's name, for the message
    :param spec: Its declaration, whose ``limits`` is not :obj:`None`
    :param value: The supplied value
    :return: A finding per breached bound, empty if the value fits or cannot be compared
    """
    assert spec.limits is not None
    span = _endpoints_of(value)
    if span is None:
        return []
    low, high = span
    items = [float(item) for item in _items_of(value)] if spec.limits.allowed is not None else []
    return _bound_findings(f"sweep {name!r} spans", spec.limits, _unit_of(value) or spec.unit, low, high, items)


def _close(number: float, bound: float, *magnitudes: float) -> bool:
    """Whether *number* is *bound* up to rounding.

    ``0.1 * 3`` is a rounding step past ``0.3``; the absolute part, scaled by *magnitudes*, lets a
    computed zero match ``0``.

    :param number: A supplied value
    :param bound: A declared one
    :param magnitudes: Values giving the size the two are computed at
    :return: :obj:`True` if they are the same number
    """
    scale = max((abs(each) for each in magnitudes if math.isfinite(each)), default=0.0)
    return math.isclose(number, bound, rel_tol=1e-9, abs_tol=1e-12 * scale)


def _bound_findings(
    what: str, limits: ValueLimits, value_unit: str | None, low: float, high: float, items: list[float]
) -> list[Finding]:
    """Return findings for values outside *limits*, comparing only bounds in the value's unit, or without one.

    :param what: The start of the message, naming the declaration
    :param limits: The declared limits
    :param value_unit: The unit of the values
    :param low: The smallest value
    :param high: The largest value
    :param items: The values to look up in ``allowed``
    :return: A finding per breached bound
    """

    def comparable(bound: object) -> float | None:
        reduced = _scalar_and_unit(bound) if bound is not None else None
        return reduced[0] if reduced is not None and reduced[1] in (None, value_unit) else None

    findings: list[Finding] = []
    lower = comparable(limits.minimum)
    if lower is not None and low < lower and not _close(low, lower, low, high, lower):
        findings.append(Finding("limits", f"{what} down to {low} but its declared minimum is {lower}"))
    upper = comparable(limits.maximum)
    if upper is not None and high > upper and not _close(high, upper, low, high, upper):
        findings.append(Finding("limits", f"{what} up to {high} but its declared maximum is {upper}"))
    if limits.allowed is not None:
        allowed = [number for bound in limits.allowed if (number := comparable(bound)) is not None]
        # Compared only when every allowed value can be: one in another unit might be the same one.
        if len(allowed) == len(limits.allowed):
            wrong = [item for item in items if not any(_close(item, each, *allowed) for each in allowed)]
            if wrong:
                findings.append(Finding("limits", f"{what} {wrong[0]}, which is not one of the allowed {allowed}"))
    return findings


def check_arguments(program: OpSequence, arguments: ProgramArguments) -> list[Finding]:
    """Check that *arguments* fit *program*, returning every disagreement found.

    Checks name coverage, unit agreement, nesting agreement, group agreement, dtypes, sweep values,
    shape and limits, and collects their findings rather than raising on the first. An empty list
    means the arguments fit.

    Nesting is derived from the program: its sweep levels are its unconsumed sweeps in
    declaration order followed by its consumed sweeps in ``for_`` nesting order, and the payload's
    ``sweeps`` list is an assertion about that, checked position by position. A disagreement names
    both sides, which is how a stored invocation catches a program that has drifted since it was
    written.

    Units are compared as strings and never converted: ``"mV"`` supplied for a ``"V"`` declaration
    is a finding. A value that states no unit is taken to be in the declared one.

    :param program: The program's operations: a :class:`~eq1_pulse.models.PulseProgram`'s ``body``,
        or a sequence built by :func:`~eq1_pulse.builder.build_sequence`
    :param arguments: The invocation payload to check against it
    :return: The findings, most-fundamental first (coverage, then units, nesting, groups, dtypes,
        sweep values, shape and limits); empty when the arguments fit
    """
    found = _Declarations()
    _gather(program, found, {})

    return [
        *_check_name_coverage(found, arguments),
        *_check_units(found, arguments),
        *_check_nesting(found, arguments),
        *_check_groups(arguments),
        *_check_dtypes(found, arguments),
        *_check_sweep_values(found, arguments),
        *_check_shape_and_limits(found, arguments),
    ]
