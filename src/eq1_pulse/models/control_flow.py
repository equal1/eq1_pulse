"""Base models for control flow operations."""

from __future__ import annotations

from collections.abc import Iterable, Sized
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    ConfigDict,
    Field,
    RootModel,
    model_validator,
)

from .base_models import LeanModel
from .basic_types import LinSpace, OpBase, Range
from .identifier_str import IdentifierStr
from .nd_array import NumpyIterableArray
from .reference_types import ExternalRef, VariableRef, VarName

__all__ = (
    "ConditionalBase",
    "IterationBase",
    "LoopOrder",
    "RepetitionBase",
    "StrictBase",
    "UnrolledBase",
    "UnrolledValue",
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
    """A block whose timing is exactly as written: no gaps, an aligned start.

    The block's channels -- every channel an operation inside it uses -- start together, as after a
    barrier on all of them. From there each channel's operations run back to back, as written: a
    consumer inserts no time inside the block, and moves nothing into it or out of it. A consumer
    that cannot keep this -- a branch whose paths differ in length, a run-time computation that
    takes time, a loop whose passes need set-up -- refuses the document, naming the block, the
    channel and the operation; it never adds a gap silently.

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


class ConditionalBase[BodyT](OpBase):
    """Base class for conditional sequence of operations.

    :ivar op_type: Operation type, always "if" -- the sole key of its wire object
    :ivar var: The predicate for the condition: a symbol, a comparison, or a boolean connective.
    :ivar body: The sequence of operations to execute if the condition is met
    """

    op_type: Literal["if"] = "if"
    """The type discriminator, always "if"."""
    var: ValueRef
    """The predicate for the condition.

    Typed as :data:`~.expressions.ValueRef` like every other widened field, but restricted by
    :meth:`_validate_predicate` to what is actually a predicate: a symbol, a comparison, or a
    boolean connective. An arithmetic node types the same as the rest of the union but is not a
    condition, so it is rejected here instead of at the framework that would otherwise have to
    reject it after the fact.
    """
    body: BodyT
    """The sequence of operations to execute if the condition is met."""

    @model_validator(mode="after")
    def _validate_predicate(self) -> Self:
        if isinstance(self.var, VariableRef | ExternalRef | CompareExpr | NotExpr | LogicalExpr):
            return self
        raise ValueError(
            f"if_(): {self.var!r} is not a predicate -- expected a symbol reference, a comparison, "
            "or a boolean connective, not an arithmetic expression"
        )


# Deferred: this module is reachable (via `data_ops` -> `pulse_types`) before `expressions` has
# finished defining `ValueRef`, so importing it at the top would recurse back through that edge.
from .expressions import CompareExpr, LogicalExpr, NotExpr, SweepSource, ValueRef  # noqa: E402

Indices.model_rebuild()
RepetitionBase.model_rebuild()
StrictBase.model_rebuild()
UnrolledBase.model_rebuild()
IterationBase.model_rebuild()
ConditionalBase.model_rebuild()
