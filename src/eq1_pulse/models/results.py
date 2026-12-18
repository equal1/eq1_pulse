"""The result rules a whole program has to satisfy, checked by :class:`~.pulse_program.PulseProgram`.

A :class:`~.data_ops.Store` and a :class:`~.channel_ops.Trace` or :class:`~.channel_ops.MeasureTrace`
each check what they can see by themselves, such as a ``mode`` given exactly when ``fold`` names a
loop. What involves the program around them is checked here, by walking the body once. Each writes
a result, and the rules below say "store" for any of them and "trace" for either trace:

- **Every loop is an axis.** Each loop enclosing a store -- a ``repeat``, a ``for``, a ``while``,
  an ``unrolled`` -- is an axis of its result unless the store lists it in ``fold``. Axis names along a
  store's enclosing loops are unique, and an explicit axis name may equal a variable's name only
  when it is that loop's own variable.
- **Folding** names enclosing loops only. A buffered loop's length must be known before the run: a
  loop whose length is a run-time variable must be folded, and so must a ``while`` and a loop a
  ``break`` or ``continue`` may leave early. A folded ``average`` is the mean over the passes that
  stored, not over the nominal count.
- **Own axes.** A stored array variable's axes come after the loop axes and must be named
  (``var_decl(..., axes=...)``). A trace's own axis is ``sample``, which no enclosing loop's axis
  may be named.
- **One key, several paths.** Every store of one key has the same mode, folds, source type and
  source shape, and so the same axes; every trace of one key is the same operation; and no key is
  both stored and traced. The same axes means the same loops: the same names, lengths and
  coordinates (a ``repeat``'s count, a ``for``'s items, an ``unrolled``'s values, as written). Under
  a buffered axis, a store on a path not always taken is refused -- there is no fill value, unless
  every branch of that conditional stores it on every path through it (an ``if`` and its ``else``,
  or a ``switch``'s cases and its ``default``) -- and two stores of the key in one pass are refused
  unless they are on exclusive paths: an ``if`` and its ``else``, different cases of one ``switch``,
  or different bodies of one ``unrolled``. In an ``unrolled``, a key stored in every body has its
  axis, a key stored in exactly one body has none, and a key stored in some bodies but not all is
  refused.
- **Branches fixed before the run.** A conditional (an ``if``, or a ``switch``, by its value) whose
  condition reads no variable, loop variable or sweep -- only literals, parameters and external
  constants -- is decided at the bind step, so its branches never meet in one run. Each is checked
  as if it were the only one: stores of one key on different branches of it may differ, and one
  under it is taken on every pass or on none. A key stored only under such a conditional may be
  missing from a run's results. A store under one of its branches does not cover a path of an
  enclosing run-time conditional: when the other branch is taken, that path stores nothing.
- **Sweeps are contracts.** A declared sweep must be read: iterated by a ``for``, or indexed inside
  a loop over its positions (``indices(len_(sweep("vg")))``). One nothing reads is a mistake.

Scoping is not reconstructed: declarations are collected in program order, as
:func:`~eq1_pulse.utilities.check_arguments.check_arguments` does.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, RootModel
from pydantic_core import to_json

from .channel_ops import MeasureTrace, Trace
from .data_ops import ParameterDecl, Store, VariableDecl
from .expressions import SweepExpr
from .program_checks import leaves_early
from .reference_types import VariableRef
from .sequence import Conditional, Iteration, OpSequence, Repetition, Strict, Switch, Unrolled, While
from .sweeps import SweepDecl, SweepGroup

if TYPE_CHECKING:
    from .control_flow import IterableSequence

__all__ = ("check_results",)

SAMPLE_AXIS = "sample"
"""The name of a trace's own axis, after the loop axes."""


@dataclass(frozen=True)
class _Loop:
    """A loop enclosing a store."""

    axis: str
    node: int
    must_fold: str | None
    """Why every store inside must fold the loop, or :obj:`None` if it may be an axis."""
    explicit_axis: bool
    own_vars: frozenset[str]
    extent: bytes = b""
    """What fixes the loop's length and coordinates, as written on the wire: compared between stores of one key."""


@dataclass(frozen=True)
class _Site:
    """A store or a trace, with the loops and branches around it."""

    op: Store | Trace | MeasureTrace
    loops: tuple[_Loop, ...]
    branches: tuple[tuple[int, int, int], ...]
    """``(node, branch index, loop depth)`` for every conditional body (0 the ``if``, 1 the ``else``;
    a ``switch``'s cases in order, then its ``default``)
    and unrolled body enclosing the store; the depth is how many of :attr:`loops` enclose the branch."""
    source: VariableDecl | None = None
    """A store's source as declared where the store is, or :obj:`None` for a loop variable or a trace."""


@dataclass
class _Program:
    variables: dict[str, VariableDecl] = field(default_factory=dict)
    parameters: set[str] = field(default_factory=set)
    loop_vars: set[str] = field(default_factory=set)
    sweeps: list[str] = field(default_factory=list)
    sites: list[_Site] = field(default_factory=list)
    fixed: set[int] = field(default_factory=set)
    """The conditionals whose condition is known before the run, by node."""


def _sweeps_read(value: Any) -> Iterator[str]:
    """Yield the names of the sweeps *value* reads anywhere, through every operation and expression."""
    if isinstance(value, SweepExpr):
        yield value.sweep
    elif isinstance(value, RootModel):
        yield from _sweeps_read(value.root)
    elif isinstance(value, BaseModel):
        for item in value.__dict__.values():
            yield from _sweeps_read(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _sweeps_read(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _sweeps_read(item)


def _references(value: Any) -> Iterator[str]:
    """Yield the names of the variables *value* reads, through expressions."""
    if isinstance(value, VariableRef):
        yield value.var
    elif isinstance(value, RootModel):
        yield from _references(value.root)
    elif isinstance(value, BaseModel):
        for item in value.__dict__.values():
            yield from _references(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _references(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _references(item)


def _is_runtime(value: Any, program: _Program) -> bool:
    """Whether *value* reads a variable -- whose value is only known while the program runs."""
    return any(name in program.variables or name in program.loop_vars for name in _references(value))


def _names(var: Any) -> frozenset[str]:
    return frozenset(ref.var for ref in (var if isinstance(var, list) else [var]) if isinstance(ref, VariableRef))


def _walk(
    sequence: OpSequence,
    program: _Program,
    loops: tuple[_Loop, ...],
    branches: tuple[tuple[int, int, int], ...],
) -> None:
    # A declaration inside this body ends with it: the outer ones are back afterwards.
    outer = program.variables
    program.variables = dict(outer)
    try:
        _walk_items(sequence, program, loops, branches)
    finally:
        program.variables = outer


def _walk_items(
    sequence: OpSequence,
    program: _Program,
    loops: tuple[_Loop, ...],
    branches: tuple[tuple[int, int, int], ...],
) -> None:
    for item in sequence.items:
        if isinstance(item, OpSequence):
            _walk(item, program, loops, branches)
        elif isinstance(item, VariableDecl):
            program.variables[item.name] = item
        elif isinstance(item, ParameterDecl):
            program.parameters.add(item.name)
        elif isinstance(item, SweepDecl):
            program.sweeps.append(item.name)
        elif isinstance(item, SweepGroup):
            program.sweeps.extend(spec.name for spec in item.sweeps)
        elif isinstance(item, Store):
            program.sites.append(_Site(item, loops, branches, program.variables.get(item.source.var)))
        elif isinstance(item, Trace | MeasureTrace):
            program.sites.append(_Site(item, loops, branches))
        elif isinstance(item, Repetition):
            own = _names(item.var)
            must_fold = _must_fold(item.body, _is_runtime(item.count, program))
            loop = _Loop(item.axis_name, id(item), must_fold, item.axis is not None, own, _extent("repeat", item.count))
            program.loop_vars |= own
            _walk(item.body, program, _enter(loop, loops, program), branches)
        elif isinstance(item, Iteration):
            iterables: list[IterableSequence] = item.items if isinstance(item.items, list) else [item.items]
            own = _names(item.var)
            must_fold = _must_fold(item.body, _is_runtime(iterables, program))
            loop = _Loop(item.axis_name, id(item), must_fold, item.axis is not None, own, _extent("for", iterables))
            program.loop_vars |= own
            _walk(item.body, program, _enter(loop, loops, program), branches)
        elif isinstance(item, While):
            loop = _Loop(item.axis, id(item), _WHILE, True, frozenset())
            _walk(item.body, program, _enter(loop, loops, program), branches)
        elif isinstance(item, Unrolled):
            loop = _Loop(item.axis, id(item), None, True, frozenset(), _extent("unrolled", item.values))
            inner = _enter(loop, loops, program)
            for index, body in enumerate(item.bodies):
                _walk(body, program, inner, (*branches, (id(item), index, len(inner))))
        elif isinstance(item, Conditional):
            if not _is_runtime(item.cond, program) and not any(_sweeps_read(item.cond)):
                program.fixed.add(id(item))
            _walk(item.body, program, loops, (*branches, (id(item), 0, len(loops))))
            if item.else_ is not None:
                _walk(item.else_, program, loops, (*branches, (id(item), 1, len(loops))))
        elif isinstance(item, Switch):
            if not _is_runtime(item.value, program) and not any(_sweeps_read(item.value)):
                program.fixed.add(id(item))
            for index, case in enumerate(item.cases):
                _walk(case.body, program, loops, (*branches, (id(item), index, len(loops))))
            if item.default is not None:
                _walk(item.default, program, loops, (*branches, (id(item), len(item.cases), len(loops))))
        elif isinstance(item, Strict):
            _walk(item.body, program, loops, branches)


def _extent(kind: str, value: Any) -> bytes:
    """A loop's length and coordinates as written: its wire form, which compares without numpy's ambiguity."""
    return to_json([kind, value], fallback=_plain)


def _plain(value: Any) -> Any:
    """A value :func:`~pydantic_core.to_json` can't write by itself: a numpy array of a ``for``'s items."""
    return value.tolist() if hasattr(value, "tolist") else repr(value)


_RUNTIME = "has a length known only at run time"
_WHILE = "is a while loop, whose passes are counted only at run time"
_EARLY = "may be left early by a break or continue, so a pass may store nothing"


def _must_fold(body: OpSequence, runtime_length: bool) -> str | None:
    if runtime_length:
        return _RUNTIME
    if leaves_early(body):
        return _EARLY
    return None


def _enter(loop: _Loop, loops: tuple[_Loop, ...], program: _Program) -> tuple[_Loop, ...]:
    if any(outer.axis == loop.axis for outer in loops):
        raise ValueError(f"axis {loop.axis!r} is used by two nested loops: give one of them another 'axis'")
    if loop.explicit_axis and loop.axis not in loop.own_vars and loop.axis in program.variables:
        raise ValueError(
            f"axis {loop.axis!r} is the name of a variable: an axis may share a name only with its own loop variable"
        )
    return (*loops, loop)


def _name(site: _Site) -> str:
    return f"{site.op.op_type} {site.op.key!r}"


def _own_axes(op: Store, decl: VariableDecl | None) -> tuple[tuple[str, int], ...]:
    """The result's own axes, after the loop axes, with their lengths: a stored array variable's."""
    name = op.source.var
    if decl is None or not decl.shape:
        return ()
    if decl.axes is not None:
        return tuple(zip(decl.axes, decl.shape, strict=True))
    raise ValueError(
        f"store {op.key!r}: the array variable {name!r} is stored, so its axes need names: "
        f"var_decl({name!r}, ..., axes=(...))"
    )


def _source_type(site: _Site) -> str | None:
    """The stored variable's declared type, or :obj:`None` for a loop variable, which declares none."""
    return None if site.source is None else site.source.dtype


def _axes(site: _Site, single_body_unrolled: set[tuple[str, int]]) -> tuple[_Loop, ...]:
    """The buffered loops of *site*: its enclosing loops, less folded ones and unrolled ones it skips."""
    return tuple(
        loop
        for loop in site.loops
        if loop.axis not in site.op.fold and (site.op.key, loop.node) not in single_body_unrolled
    )


def _check_sites(program: _Program, unrolled_bodies: dict[int, int], conditional_branches: dict[int, int]) -> None:
    by_key: dict[str, list[_Site]] = {}
    for site in program.sites:
        enclosing = {loop.axis for loop in site.loops}
        unknown = [name for name in site.op.fold if name not in enclosing]
        if unknown:
            raise ValueError(f"{_name(site)}: 'fold' names {unknown}, which no enclosing loop is")
        by_key.setdefault(site.op.key, []).append(site)

    # Which unrolled loops each key is stored in every body of, exactly one body of, or neither.
    single_body_unrolled: set[tuple[str, int]] = set()
    for key, sites in by_key.items():
        bodies: dict[int, set[int]] = {}
        for site in sites:
            for node, index, _ in site.branches:
                if node in unrolled_bodies:
                    bodies.setdefault(node, set()).add(index)
        for node, stored in bodies.items():
            if len(stored) == unrolled_bodies[node]:
                continue
            if len(stored) == 1:
                single_body_unrolled.add((key, node))
                continue
            raise ValueError(
                f"{_name(sites[0])} is in {len(stored)} of an unrolled loop's {unrolled_bodies[node]} bodies: "
                "write a key in every body, giving it the axis, or in exactly one"
            )

    for key, sites in by_key.items():
        shapes: list[tuple[object, ...]] = []
        for site in sites:
            axes = _axes(site, single_body_unrolled)
            for loop in axes:
                if loop.must_fold is not None:
                    raise ValueError(
                        f"{_name(site)}: loop {loop.axis!r} {loop.must_fold}, "
                        f"so it can't be an axis: fold it (fold=[{loop.axis!r}])"
                    )
            loop_axes = tuple(loop.axis for loop in axes)
            loop_extents = tuple(loop.extent for loop in axes)
            if isinstance(site.op, Trace | MeasureTrace):
                if SAMPLE_AXIS in loop_axes:
                    raise ValueError(
                        f"{_name(site)}: an enclosing loop's axis is named {SAMPLE_AXIS!r}, the name of the "
                        "trace's own axis: give the loop another 'axis'"
                    )
                shapes.append(("trace", site.op, loop_axes, loop_extents))
            else:
                shapes.append(
                    (
                        "store",
                        site.op.mode,
                        frozenset(site.op.fold),
                        loop_axes,
                        loop_extents,
                        _own_axes(site.op, site.source),
                        _source_type(site),
                    )
                )
        for (first, first_shape), (second, second_shape) in _pairs(list(zip(sites, shapes, strict=True))):
            if first_shape == second_shape or _split(first, second, program.fixed):
                continue
            if first_shape[0] != second_shape[0]:
                raise ValueError(f"key {key!r} is written by both a store and a trace")
            if first_shape[0] == "trace":
                raise ValueError(
                    f"trace {key!r} is traced by different operations or under different axes: every trace of "
                    "one key is the same operation, apart from where it sits, under loops of the same lengths"
                )
            raise ValueError(
                f"store {key!r} is stored with different modes, folds, axes or source types: the same axes "
                "means loops of the same lengths and coordinates, and arrays of the same shape"
            )

        # A slot of a buffered axis is filled once per pass. Below a folded loop that lies inside
        # every buffered one, a slot instead collects the passes that stored -- any number of them.
        # A conditional whose every branch stores the key leaves no slot unfilled.
        covered = _covered(sites, conditional_branches, unrolled_bodies, single_body_unrolled)
        buffered = [site for site in sites if _axes(site, single_body_unrolled)]
        for site in buffered:
            fold_depth = _fold_depth(site, single_body_unrolled)
            for node, _, depth in site.branches:
                if node in unrolled_bodies or node in covered or node in program.fixed:
                    continue
                if fold_depth is None or depth <= fold_depth:
                    raise ValueError(
                        f"{_name(site)} is on a path not always taken, under a buffered axis: a pass that "
                        "doesn't write it would leave its slot unfilled. Fold the axis, or write it on every path"
                    )
        once = [site for site in buffered if _fold_depth(site, single_body_unrolled) is None]
        for first, second in _pairs(once):
            if not _exclusive(first, second):
                raise ValueError(f"{_name(first)} is written twice in one pass of its axes")


def _covered(
    sites: list[_Site],
    conditional_branches: dict[int, int],
    unrolled_bodies: dict[int, int],
    single_body_unrolled: set[tuple[str, int]],
) -> set[int]:
    """The conditionals whose every branch stores the key of *sites* on every path through it.

    A branch stores the key on every path when a store in it is reached whatever the conditionals
    between the branch and the store decide: each is covered itself, or lies inside a loop the store
    folds. A conditional fixed before the run is no exception: when its other branch is taken, the
    path through it stores nothing.
    """
    covered: set[int] = set()
    while True:
        always: dict[int, set[int]] = {}
        for site in sites:
            fold_depth = _fold_depth(site, single_body_unrolled)
            for position, (node, index, _) in enumerate(site.branches):
                inner = site.branches[position + 1 :]
                if all(
                    other in unrolled_bodies or other in covered or (fold_depth is not None and depth > fold_depth)
                    for other, _, depth in inner
                ):
                    always.setdefault(node, set()).add(index)
        found = {node for node, count in conditional_branches.items() if len(always.get(node, ())) == count}
        if found == covered:
            return covered
        covered = found


def _fold_depth(site: _Site, single_body_unrolled: set[tuple[str, int]]) -> int | None:
    """The index of the outermost folded loop inside every buffered loop of *site*, or :obj:`None`."""
    buffered = {loop.node for loop in _axes(site, single_body_unrolled)}
    last_buffered = max((index for index, loop in enumerate(site.loops) if loop.node in buffered), default=-1)
    for index, loop in enumerate(site.loops):
        if index > last_buffered and loop.axis in site.op.fold:
            return index
    return None


def _pairs[T](items: list[T]) -> Iterator[tuple[T, T]]:
    for index, first in enumerate(items):
        for second in items[index + 1 :]:
            yield first, second


def _split(first: _Site, second: _Site, fixed: set[int]) -> bool:
    """Whether two stores are on different branches of a conditional fixed before the run."""
    branches = {node: index for node, index, _ in first.branches}
    return any(node in fixed and node in branches and branches[node] != index for node, index, _ in second.branches)


def _exclusive(first: _Site, second: _Site) -> bool:
    """Whether two stores are on exclusive paths: different branches of one node.

    The branches of a node are an ``if`` and its ``else``, a ``switch``'s cases and its ``default``, or
    the bodies of an ``unrolled``.
    """
    branches = {node: index for node, index, _ in first.branches}
    return any(node in branches and branches[node] != index for node, index, _ in second.branches)


def _count_branches(sequence: OpSequence, unrolled: dict[int, int], conditional: dict[int, int]) -> None:
    """Record how many bodies each ``unrolled`` has, and how many branches each conditional has."""
    for item in sequence.items:
        if isinstance(item, OpSequence):
            _count_branches(item, unrolled, conditional)
        elif isinstance(item, Unrolled):
            unrolled[id(item)] = len(item.bodies)
            for body in item.bodies:
                _count_branches(body, unrolled, conditional)
        elif isinstance(item, Conditional):
            conditional[id(item)] = 2  # without an else, the other path is the empty one
            _count_branches(item.body, unrolled, conditional)
            if item.else_ is not None:
                _count_branches(item.else_, unrolled, conditional)
        elif isinstance(item, Switch):
            conditional[id(item)] = len(item.cases) + 1  # without a default, the last path is the empty one
            for body in item.bodies():
                _count_branches(body, unrolled, conditional)
        elif isinstance(item, Repetition | Iteration | While | Strict):
            _count_branches(item.body, unrolled, conditional)


def check_results(body: OpSequence) -> None:
    """Check the result rules of a whole program; see :mod:`~.results`.

    :param body: The program.
    :raises ValueError: At the first rule broken, naming the store, loop or sweep.
    """
    program = _Program()
    _walk(body, program, (), ())

    read = set(_sweeps_read(body))
    unread = [name for name in program.sweeps if name not in read]
    if unread:
        raise ValueError(f"sweep(s) {unread} declared but never read: iterate each with a for loop")

    unrolled_bodies: dict[int, int] = {}
    conditional_branches: dict[int, int] = {}
    _count_branches(body, unrolled_bodies, conditional_branches)
    _check_sites(program, unrolled_bodies, conditional_branches)
