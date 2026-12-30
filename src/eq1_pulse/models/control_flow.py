"""Base models for control flow operations."""

from __future__ import annotations

from collections.abc import Iterable, Sized
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    ConfigDict,
    Field,
    RootModel,
    StrictInt,
    model_validator,
)

from .base_models import LeanModel
from .basic_types import LinSpace, OpBase, Range
from .identifier_str import IdentifierStr
from .nd_array import NumpyIterableArray
from .reference_types import ExternalRef, VariableRef, VarName
from .schema_marks import stage

__all__ = (
    "Break",
    "ConditionalBase",
    "Continue",
    "IterationBase",
    "LoopOrder",
    "RepetitionBase",
    "StrictBase",
    "SwitchBase",
    "SwitchCaseBase",
    "UnrolledBase",
    "UnrolledValue",
    "WhileBase",
)


class SequenceBase[ItemT](RootModel[list[ItemT]]):
    """Base class for a sequence of items, whose wire form is the JSON array itself.

    A nested sequence is recognised by *being* an array, not by carrying an ``items`` key, so
    sequences compose with the operation types they sit beside without either having to be
    disambiguated from the other.

    :ivar items: List of operation sequence items
    """

    root: list[ItemT]
    """The operation sequence items."""

    @property
    def items(self) -> list[ItemT]:
        """The operation sequence items.

        The list itself, not a copy: appending to it appends to the sequence, which is how the
        builder grows the sequence it is filling.
        """
        return self.root

    def __len__(self):
        return len(self.root)

    def __getitem__(self, key: int) -> ItemT:
        return self.root[key]

    def __init__(self, items: Iterable[ItemT] = (), /, **data):
        """Initialize a sequence with its items.

        :param items: An iterable of sequence items, positional-only; empty by default.
        :param data: Never passed by a caller. ``items`` being positional-only makes a keyword
            argument here wire data instead: pydantic routes a *mapping* input through a custom
            ``__init__`` even on a root model, and a mapping is not a sequence's wire form, so it
            goes to root validation to be reported as the error it is.
        """
        if data:
            super().__init__(**data)
        else:
            super().__init__(list(items))


class RepetitionBase[BodyT](OpBase):
    """Represents an abstract repeated sequence of operations.

    :ivar op_type: Operation type, always "repeat" -- the sole key of its wire object
    :ivar count: Number of times to repeat the sequence
    :ivar body: The sequence of operations to repeat

    To be extended with field to contain the operations.
    """

    op_type: Literal["repeat"] = "repeat"
    """The type discriminator, always "repeat"."""
    count: Annotated[int, Field(ge=0)] | ValueRef
    """Number of times to repeat the sequence.

    The literal branch keeps its ``ge=0`` constraint; there is nothing to constrain on the symbol
    branch, which is the "declare, never enforce" split every other symbol value follows.
    """
    var: VarName | None = None
    """The loop's counter: an integer variable running from 0 to ``count - 1``, declared by the loop.

    Required in a sequence (:class:`~.sequence.Repetition`): every loop has a name, because every
    loop is an axis of each result stored inside it unless the store folds it.
    """
    axis: IdentifierStr | None = None
    """The name of the loop's axis in results stored inside it; :attr:`var` when not given."""
    body: BodyT
    """The sequence of operations to repeat."""


class StrictBase[BodyT](OpBase):
    """A gapless block: an aligned start, and no time added between its operations.

    The block's channels -- every channel an operation inside it uses -- start together, as after a
    barrier on all of them. From there each channel's operations run back to back, as written: a
    consumer inserts no time inside the block, and moves nothing into it or out of it.

    Strict is about gaps, not rounding. Its durations go onto the target's timing grid as the
    program's ``"durations"`` setting says (:class:`~.pulse_program.DurationPolicy`), so a strict block
    does not make them exact; ``"exact"`` does, for the whole program. Rounding inside the block
    keeps every coincidence: two points in time that coincide as written -- on two channels, or a
    measurement's pulse and its window -- still coincide after rounding and padding, and where one depends
    on a run-time value, the consumer can show that only when both sides are the same expression.

    A consumer that cannot keep all this refuses the program, naming the block, the channel and the
    operation; it never adds a gap silently. It refuses, among others:

    - a branch whose paths differ in length as written, a run-time computation that takes time, a
      loop whose passes need set-up. With the paths made equal by explicit waits, a consumer runs
      the branch at that length, leaving no residual on the skipped path;
    - an operation that depends on a measured result before the target delivers it; a wait
      covering the latency, written before it, makes it legal;
    - rounding that separates two points that coincide as written;
    - an operation shorter than the target's minimum instruction length that it cannot merge into a
      neighbour without moving a point in time;
    - whatever aligns channels -- a ``barrier``, a ``reset_phase`` or ``dc_comp`` over several
      channels, the start of a loop's pass or its end -- unless they have already reached the same
      point;
    - an operation whose realisation takes time the program does not give it, such as a
      ``reset_phase`` without a ``duration`` that the target cannot fold into a play. A
      ``duration`` covering the cost makes it legal;
    - an operation an acquisition's open window would delay (see :mod:`~.channel_ops`),
      the end of a loop pass or a branch included. A ``wait`` with ``duration="stretch"``, or one
      covering the rest of the window, written before it, makes it legal.

    Any operation may sit inside, a nested strict block included, which adds nothing to the outer
    one. The block is neither a loop nor a branch: results stored inside it keep their axes.

    :ivar op_type: Operation type, always "strict" -- the sole key of its wire object
    :ivar body: The operations timed strictly
    """

    op_type: Literal["strict"] = "strict"
    """The type discriminator, always "strict"."""
    body: BodyT
    """The operations timed strictly."""


class Indices(LeanModel):
    """Iterate ``0 .. count-1``, binding the position rather than an item.

    ``for_``'s other iterable form: :data:`SweepSource` binds each item of a sweep, this binds each
    position, most often paired with :class:`~.expressions.LenExpr` -- ``indices(len_(sweep("vg")))``
    -- to iterate the positions of a sweep whose length is not known until invocation.
    """

    count: int | ValueRef
    """How many positions to iterate, ``0 .. count-1``.

    The literal branch has no constraint of its own -- unlike :attr:`RepetitionBase.count`, a
    negative count here is simply a mistake the caller made, not a value with a symbolic branch to
    guard -- and the symbol branch is the same widened value site every other symbol value uses.
    """


type IterableSequence = LinSpace | Range | NumpyIterableArray | SweepSource | Indices


def _known_length(item: IterableSequence) -> int | None:
    """Return how many items *item* has, or :obj:`None` if that is not known until invocation.

    :class:`Indices` needs its own branch: it is not :class:`~collections.abc.Sized` -- it carries a
    ``count`` rather than the items themselves -- but a literal count is a length like any other, and
    the one place it is *not* known is exactly the one where its count is a symbol or a
    :class:`~.expressions.LenExpr` over a sweep.

    :param item: One entry of a zipped iteration's ``items``
    :return: The number of items, or :obj:`None` if it has no length yet
    """
    if isinstance(item, Indices):
        return item.count if isinstance(item.count, int) else None
    return len(item) if isinstance(item, Sized) else None


class LoopOrder(StrEnum):
    """The order a ``for`` loop visits its items in."""

    Linear = "linear"
    Zigzag = "zigzag"


type LoopOrderLike = LoopOrder | Literal["linear", "zigzag"]


class IterationBase[BodyT](OpBase):
    """Base class for iteration over a sequence of operations.

    :ivar op_type: Operation type, always "for" -- the sole key of its wire object
    :ivar var: The variable reference for the iterated value.
    :ivar items: The linear space, range or array over which to iterate.
    :ivar body: The sequence of operations to execute in each iteration
    """

    op_type: Literal["for"] = "for"
    """The discriminator field for the operation type. Always "for"."""
    var: list[VarName] | VarName
    """The variable reference(s) for the iterated value(s).

    It can be a single variable reference or a list of variable references
    when iterating over multiple variables simultaneously.
    """
    items: list[IterableSequence] | IterableSequence
    """The linear space, range, array, sweep or list of those over which to iterate.

    It can be a single iterable or a list of iterables when iterating
    over multiple variables simultaneously.
    """
    axis: IdentifierStr | None = None
    """The name of the loop's axis in results stored inside it.

    Defaults to the loop variable; required when the loop zips several variables, which have no
    single name.
    """
    order: LoopOrder = LoopOrder.Linear
    """The order the items are visited in: ``linear``, or ``zigzag`` (``0, N-1, 1, N-2, ...``).

    Order belongs to execution. Results are stored in grid order whatever the order: the consumer
    records each axis's order and puts a zigzag axis back on the grid.
    """
    unroll: bool = False
    """Unroll the loop at compile time: one copy of the body per item, each seeing its item as a
    constant. The items are then compile-stage, so changing them recompiles. The loop is still an
    ordinary axis."""

    body: BodyT
    """The sequence of operations to execute in each iteration."""

    # We need to allow arbitrary types because of the NumpyArray.
    model_config = ConfigDict(arbitrary_types_allowed=True)

    @model_validator(mode="after")
    def _validate_vars_vs_items(self) -> Self:
        if isinstance(self.var, list):
            if not isinstance(self.items, list):
                raise ValueError("Both 'var' and 'items' must be lists or both must be single values.")
            if len(self.var) != len(self.items):
                raise ValueError("Both 'var' and 'items' must have the same length.")
            # A sweep or a transform of one has no length until invocation, so only the items with
            # a length known now -- LinSpace, Range, an array, a literal `Indices` -- are compared
            # against each other.
            lengths = [length for item in self.items if (length := _known_length(item)) is not None]
            if lengths and not all(length == lengths[0] for length in lengths[1:]):
                raise ValueError("All 'items' must have the same length.")
            if len(self.var) > 1 and self.axis is None:
                raise ValueError("A loop over several variables has no single name: give it an 'axis'.")
        else:
            if isinstance(self.items, list):
                raise ValueError("Both 'var' and 'items' must be lists or both must be single values.")
        return self

    @property
    def axis_name(self) -> str:
        """The loop's axis name: :attr:`axis`, or the single loop variable's name."""
        if self.axis is not None:
            return self.axis
        var = self.var[0] if isinstance(self.var, list) else self.var
        return var.var


type UnrolledValue = str | int | float | bool
"""A coordinate of an unrolled axis: any JSON scalar, so a channel name or a qubit label will do."""


class UnrolledBase[BodyT](OpBase):
    """A Python loop the builder unrolled, kept as one axis: one body per value, run in order.

    Written with :func:`~eq1_pulse.builder.unrolled`::

        for q in unrolled("qubit", ["q1", "q2"]):
            ...

    Each body is one pass. The bodies may differ in structure -- each copy names its own channels,
    say -- which a ``for`` loop's single body cannot. A result key stored in every body has the
    axis; a key stored in exactly one body does not; a key stored in some bodies but not all is
    refused.

    :ivar op_type: Operation type, always "unrolled" -- the sole key of its wire object
    :ivar axis: The axis name
    :ivar values: The coordinates, one per body
    :ivar bodies: The bodies, one per value
    """

    op_type: Literal["unrolled"] = "unrolled"
    """The type discriminator, always "unrolled"."""
    axis: IdentifierStr
    """The axis name."""
    values: list[UnrolledValue]
    """The axis's coordinates, one per body, all different."""
    bodies: list[BodyT]
    """The bodies, one per value, run in order."""

    @model_validator(mode="after")
    def _validate_values_vs_bodies(self) -> Self:
        if not self.values:
            raise ValueError("An unrolled loop needs at least one value.")
        if len(self.values) != len(self.bodies):
            raise ValueError(
                f"An unrolled loop needs one body per value: {len(self.values)} value(s), {len(self.bodies)} body(ies)."
            )
        if len({(type(value), value) for value in self.values}) != len(self.values):
            raise ValueError(f"An unrolled loop's values must all differ: {self.values!r}")
        return self


def _is_predicate(cond: object) -> bool:
    """Whether *cond* is a condition: ``true``/``false``, a symbol, a comparison or a connective."""
    if isinstance(cond, bool):
        return True
    if isinstance(cond, LiteralExpr):
        return isinstance(cond.value, bool)
    if isinstance(cond, SymbolExpr):
        return True
    return isinstance(cond, VariableRef | ExternalRef | CompareExpr | NotExpr | LogicalExpr)


class ConditionalBase[BodyT](OpBase):
    """Base class for a conditional: a body run when a condition holds, and an optional ``else``.

    Wire form: ``{"if": {"cond": ..., "body": [...], "else": [...]}}``. An ``elif`` is an ``if``
    standing alone in the ``else`` body, which is what :func:`~eq1_pulse.builder.elif_` writes.

    Only the path taken takes time: a skipped body is not padded (time saving is the default).
    Where a target can't skip outright, a compiler may leave a residual on the skipped path, a few
    nanoseconds per skipped instruction, and reports it. A condition that reads a measured result is
    decided only once the target delivers it: a compiler delays the branch by that latency and
    reports the delay. Inside a :class:`StrictBase` block neither is allowed, and the program writes
    the waits. A frame change inside a body happens only on the path it is written on.

    :ivar op_type: Operation type, always "if" -- the sole key of its wire object
    :ivar cond: The condition: a symbol, a comparison, a boolean connective, or a literal boolean
    :ivar body: The operations run when the condition holds
    :ivar else_: The operations run when it does not, ``"else"`` on the wire; none by default
    """

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)

    op_type: Literal["if"] = "if"
    """The type discriminator, always "if"."""
    cond: bool | ValueRef
    """The condition.

    Typed as :data:`~.expressions.ValueRef` like every other widened field, but restricted by
    :meth:`_validate_predicate` to what is actually a condition: a symbol, a comparison, a boolean
    connective, or a literal boolean. An arithmetic node types the same as the rest of the union but
    is not a condition, so it is rejected here instead of at the framework that would otherwise have
    to reject it after the fact. Whether a symbol is a *boolean* is checked against the declarations
    by :class:`~.pulse_program.PulseProgram`.
    """
    body: BodyT
    """The operations run when the condition holds."""
    else_: BodyT | None = Field(default=None, alias="else")
    """The operations run when the condition does not hold; ``"else"`` on the wire."""

    @model_validator(mode="after")
    def _validate_predicate(self) -> Self:
        if _is_predicate(self.cond):
            return self
        raise ValueError(
            f"if_(): {self.cond!r} is not a predicate -- expected a symbol reference, a comparison, "
            "a boolean connective or a literal boolean, not an arithmetic expression"
        )


class WhileBase[BodyT](OpBase):
    """A loop run while its condition holds, checked before each pass.

    Wire form: ``{"while": {"cond": ..., "axis": "attempt", "max_passes": 3, "body": [...]}}``.
    ``while True`` is ``"cond": true``, left by a ``break``.

    The loop has no counter. It is an axis of the results stored inside it, named by :attr:`axis`,
    and in 1.0 every store inside it folds that axis: its number of passes is known only at run
    time.

    Its duration has no upper bound unless :attr:`max_passes` gives one, and needs none: a compiler
    refuses the loop only where its target needs a bound and none is stated.

    :ivar op_type: Operation type, always "while" -- the sole key of its wire object
    :ivar cond: The condition, checked before each pass
    :ivar axis: The loop's axis name, required: the loop has no variable to name it
    :ivar max_passes: The most passes the loop runs, if given
    :ivar body: The operations run on each pass
    """

    op_type: Literal["while"] = "while"
    """The type discriminator, always "while"."""
    cond: bool | ValueRef
    """The condition, checked before each pass; restricted as :attr:`ConditionalBase.cond` is."""
    axis: IdentifierStr
    """The name of the loop's axis in results stored inside it, which always fold it in 1.0."""
    max_passes: Annotated[Annotated[int, Field(ge=1)] | ValueRef | None, stage("bind")] = None
    """A hard stop: the loop ends after this many passes, as if its condition had failed.

    A literal, or a value known before the run (a parameter or an external constant): a program
    refuses one that reads a variable, a loop variable or a sweep, and the schema marks it ``bind``.
    It gives a compiler a bound for unrolling, padding and worst-case timing, and keeps a program
    from waiting forever on a condition that never fails. Without it the loop is unbounded.
    """
    body: BodyT
    """The operations run on each pass."""

    @model_validator(mode="after")
    def _validate_predicate(self) -> Self:
        if _is_predicate(self.cond):
            return self
        raise ValueError(
            f"while_(): {self.cond!r} is not a predicate -- expected a symbol reference, a comparison, "
            "a boolean connective or a literal boolean, not an arithmetic expression"
        )


class SwitchCaseBase[BodyT](LeanModel):
    """One case of a :class:`SwitchBase`: the values it matches, and the operations it runs.

    :ivar match: The integer literals the case matches, at least one
    :ivar body: The operations run when the switch's value is one of them
    """

    match: Annotated[list[StrictInt], Field(min_length=1)]
    """The integer literals the case matches, at least one; each appears in one case of its switch."""
    body: BodyT
    """The operations run when the switch's value is one of :attr:`match`."""


class SwitchBase[CaseT: SwitchCaseBase[Any], BodyT](OpBase):
    """Run the case whose literals match an integer value, or the ``default``.

    Wire form: ``{"switch": {"value": ..., "cases": [{"match": [0, 1], "body": [...]}, ...],
    "default": [...]}}``.

    The value is integer-valued: a literal, a symbol, or an arithmetic expression; a condition (a
    comparison or a connective) is refused here, and a boolean, real or complex value where its
    declared type says so. A case matches one or more integer literals, and each literal appears
    in one case only. There is no fall-through: one body runs, the first case's that matches, or
    the ``default``'s, or none when there is no ``default``.

    It is timed as the chain of ``if``/``elif`` it stands for: only the path taken takes time, and a
    skipped case is not padded. A switch whose value is fixed before the run -- it reads only
    literals, parameters and external constants -- is checked one case at a time, as a fixed
    ``if`` is.

    :ivar op_type: Operation type, always "switch" -- the sole key of its wire object
    :ivar value: The integer value the cases match
    :ivar cases: The cases, at least one
    :ivar default: The operations run when no case matches; none by default
    """

    op_type: Literal["switch"] = "switch"
    """The type discriminator, always "switch"."""
    value: StrictInt | ValueRef
    """The integer value the cases match."""
    cases: Annotated[list[CaseT], Field(min_length=1)]
    """The cases, at least one, each matching its own literals."""
    default: BodyT | None = None
    """The operations run when no case matches; none by default."""

    @model_validator(mode="after")
    def _validate_switch(self) -> Self:
        if isinstance(self.value, CompareExpr | NotExpr | LogicalExpr) or (
            isinstance(self.value, LiteralExpr) and isinstance(self.value.value, bool)
        ):
            raise ValueError(
                f"switch_(): {self.value!r} is a condition, not an integer value: use if_() for a condition"
            )
        seen: set[int] = set()
        for case in self.cases:
            again = sorted(seen.intersection(case.match)) or sorted(
                {value for value in case.match if case.match.count(value) > 1}
            )
            if again:
                raise ValueError(f"switch_(): {again[0]} is matched twice; each literal belongs to one case")
            seen.update(case.match)
        return self

    def bodies(self) -> list[BodyT]:
        """The cases' bodies, in order, then the ``default`` if there is one.

        :return: Every body the switch may run, one per path
        """
        bodies = [case.body for case in self.cases]
        if self.default is not None:
            bodies.append(self.default)
        return bodies


class Break(OpBase):
    """Leave the innermost enclosing ``for``, ``repeat`` or ``while`` loop.

    Wire form: the bare tag ``"break"``. Refused outside a loop, and directly inside an
    ``unrolled`` (a loop the builder unrolled, left with Python's own ``break``). Every store
    inside the loop it leaves folds that loop: a pass it cuts short stores nothing.
    """

    op_type: Literal["break"] = "break"
    """The type discriminator, always "break"."""


class Continue(OpBase):
    """Go on to the next pass of the innermost enclosing ``for``, ``repeat`` or ``while`` loop.

    Wire form: the bare tag ``"continue"``. Refused where :class:`Break` is, and, like it, makes
    every store inside its loop fold that loop.
    """

    op_type: Literal["continue"] = "continue"
    """The type discriminator, always "continue"."""


# Deferred: this module is reachable (via `data_ops` -> `pulse_types`) before `expressions` has
# finished defining `ValueRef`, so importing it at the top would recurse back through that edge.
from .expressions import (  # noqa: E402
    CompareExpr,
    LiteralExpr,
    LogicalExpr,
    NotExpr,
    SweepSource,
    SymbolExpr,
    ValueRef,
)

Indices.model_rebuild()
RepetitionBase.model_rebuild()
StrictBase.model_rebuild()
UnrolledBase.model_rebuild()
IterationBase.model_rebuild()
ConditionalBase.model_rebuild()
WhileBase.model_rebuild()
SwitchCaseBase.model_rebuild()
SwitchBase.model_rebuild()
