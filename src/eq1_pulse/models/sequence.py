"""Module containing operation sequence models and related types for pulse sequencing.

This module defines the core classes and types needed for representing and
manipulating sequences of operations in pulse programming.

The timing of the operations in a sequence is implicit, scheduling is done by
earliest possible start time.
The same channel can not execute two Play/Record/Barrier operations at the same time, the only
exception being a Play and its corresponding Record (constituting a Measurement operation).

Because scheduling is per-channel, operations on different channels already have
independent timelines; a Play and Record on different channels are never "linked" by
the model, and nothing in a sequence guarantees they start in lock-step. This only
becomes an actual concern for the same-channel Play/Record exception above, where the
two operations must be treated as one atomic measurement rather than two ops that
happen to share a channel and start time.

:class:`~.channel_ops.Wait` is the more primitive counterpart of OpenQASM's multi-resource
``delay``, which conflates a barrier with a delay. The composite decomposes exactly:

.. code-block:: text

    import:   delay[d] a, b;   ->   barrier(a, b) ; wait(a, b, d)
    export:   wait(a, b, d)    ->   delay[d] a;  delay[d] b;

See :class:`~.channel_ops.Wait` for why both identities hold.
"""

# ruff: noqa: D107
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Literal

from pydantic import model_validator

from .basic_types import LinSpace, OpBase, OperationDiscriminator, Range
from .channel_ops import ChannelOp
from .control_flow import (
    Break,
    ConditionalBase,
    Continue,
    IterationBase,
    RepetitionBase,
    SequenceBase,
    StrictBase,
    SwitchBase,
    SwitchCaseBase,
    UnrolledBase,
    WhileBase,
)
from .data_ops import DataOp
from .external_block import ExternalBlock
from .nd_array import NumpyArray
from .reference_types import VarName
from .sweeps import SweepOp

if TYPE_CHECKING:
    from .basic_types import LinSpaceLike, RangeLike
    from .control_flow import Indices, LoopOrderLike
    from .expressions import Expression, ValueRefLike
    from .nd_array import NumpyArrayLike
    from .reference_types import VariableRefLike

type DiscriminableOp = Annotated[
    ChannelOp
    | DataOp
    | ExternalBlock
    | Repetition
    | Iteration
    | Unrolled
    | Conditional
    | Switch
    | While
    | Break
    | Continue
    | Strict
    | SweepOp,
    OperationDiscriminator(),
]
"""Every operation, selected by the sole key of its ``{op_type: payload}`` wire object."""

type OpSequenceItem = DiscriminableOp | OpSequence
"""An item of an operation sequence: an operation, or a nested sequence.

The two are told apart by JSON type with no tag of their own -- an operation is a single-key
object, a nested sequence is an array -- so :func:`~.basic_types.op_tag_of` reports no tag for an
array and this plain union falls through to :class:`OpSequence`.
"""


class OpSequence(SequenceBase[OpSequenceItem]):
    """A sequence of operation items that can be serialized as a list.

    This class represents an ordered collection of operation sequence items that
    will be serialized as a list when converted to JSON or other formats.

    :ivar items: List of operation sequence items
    """

    # Lets eq1_pulse.builder._state detect context kind without importing this class.
    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    if TYPE_CHECKING:  # mypy food
        # Restating the inherited field defers the pydantic mypy plugin until the recursive
        # OpSequenceItem alias has resolved, instead of crashing on it; restating the inherited
        # __init__ stops the same plugin synthesizing a root-only one over it.
        root: list[OpSequenceItem]

        def __init__(self, items: Iterable[OpSequenceItem] = (), /, **data): ...


if TYPE_CHECKING:
    type OpSequenceLike = Iterable[OpSequenceItem] | OpSequence


class Repetition(RepetitionBase[OpSequence]):
    """Represents a repeated sequence of operations.

    :ivar op_type: Operation type, always "repeat" -- the sole key of its wire object
    :ivar count: Number of times to repeat the sequence
    :ivar var: The loop's counter, an integer from 0 to ``count - 1``; required
    :ivar axis: The loop's axis name; the counter's name when not given
    :ivar body: The sequence of operations to repeat
    """

    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    var: VarName  # type: ignore[assignment]  # required here; the experimental base keeps it optional
    """The loop's counter: an integer variable running from 0 to ``count - 1``, declared by the loop.

    Required: every loop is named, as the axis of the results stored inside it."""

    if TYPE_CHECKING:

        def __init__(
            self,
            /,
            *,
            count: int | ValueRefLike,
            var: VariableRefLike | str,
            axis: str | None = None,
            body: OpSequenceLike,
            **data,
        ): ...

    @model_validator(mode="before")
    @classmethod
    def _require_var(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("var") is None:
            raise ValueError("A repeat loop needs a 'var': every loop is named, as the axis of the results inside it.")
        return data

    @property
    def axis_name(self) -> str:
        """The loop's axis name: :attr:`axis`, or the counter's name."""
        return self.axis if self.axis is not None else self.var.var


class Strict(StrictBase[OpSequence]):
    """A gapless block: an aligned start, no time added; see :class:`~.control_flow.StrictBase`.

    :ivar op_type: Operation type, always "strict" -- the sole key of its wire object
    :ivar body: The operations timed strictly
    """

    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    if TYPE_CHECKING:

        def __init__(self, /, *, body: OpSequenceLike, **data): ...


class Unrolled(UnrolledBase[OpSequence]):
    """A Python loop the builder unrolled, kept as one axis; see :class:`~.control_flow.UnrolledBase`.

    :ivar op_type: Operation type, always "unrolled" -- the sole key of its wire object
    :ivar axis: The axis name
    :ivar values: The coordinates, one per body
    :ivar bodies: The bodies, one per value
    """

    if TYPE_CHECKING:

        def __init__(
            self, /, *, axis: str, values: list[str | int | float | bool], bodies: list[OpSequenceLike], **data
        ): ...


class Iteration(IterationBase[OpSequence]):
    """Represents an iteration over a sequence of operations.

    :ivar op_type: Operation type, always "for" -- the sole key of its wire object
    :ivar var: The variable reference for the iterated value.
    :ivar items: The range or array over which to iterate.
    :ivar body: The sequence of operations to execute in each iteration
    """

    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    if TYPE_CHECKING:

        def __init__(
            self,
            /,
            *,
            var: VariableRefLike | list[VariableRefLike],
            axis: str | None = None,
            order: LoopOrderLike = "linear",
            unroll: bool = False,
            items: LinSpaceLike
            | RangeLike
            | NumpyArrayLike
            | Expression
            | Indices
            | list[LinSpaceLike | RangeLike | NumpyArrayLike | Expression | Indices],
            body: OpSequenceLike,
            **data,
        ): ...


class Conditional(ConditionalBase[OpSequence]):
    """A conditional sequence of operations, with an optional ``else``.

    See :class:`~.control_flow.ConditionalBase`.

    :ivar op_type: Operation type, always "if" -- the sole key of its wire object
    :ivar cond: The condition
    :ivar body: The operations run when the condition holds
    :ivar else_: The operations run when it does not; ``"else"`` on the wire
    """

    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    if TYPE_CHECKING:

        def __init__(
            self, /, *, cond: bool | ValueRefLike, body: OpSequenceLike, else_: OpSequenceLike | None = None, **data
        ): ...


class SwitchCase(SwitchCaseBase[OpSequence]):
    """One case of a :class:`Switch`; see :class:`~.control_flow.SwitchCaseBase`.

    :ivar match: The integer literals the case matches, at least one
    :ivar body: The operations run when the switch's value is one of them
    """

    if TYPE_CHECKING:

        def __init__(self, /, *, match: list[int], body: OpSequenceLike, **data): ...


class Switch(SwitchBase[SwitchCase, OpSequence]):
    """Run the case whose literals match an integer value; see :class:`~.control_flow.SwitchBase`.

    :ivar op_type: Operation type, always "switch" -- the sole key of its wire object
    :ivar value: The integer value the cases match
    :ivar cases: The cases, at least one
    :ivar default: The operations run when no case matches; none by default
    """

    if TYPE_CHECKING:

        def __init__(
            self,
            /,
            *,
            value: int | ValueRefLike,
            cases: list[SwitchCase],
            default: OpSequenceLike | None = None,
            **data,
        ): ...


class While(WhileBase[OpSequence]):
    """A loop run while its condition holds; see :class:`~.control_flow.WhileBase`.

    :ivar op_type: Operation type, always "while" -- the sole key of its wire object
    :ivar cond: The condition, checked before each pass
    :ivar axis: The loop's axis name
    :ivar max_passes: The most passes the loop runs, if given
    :ivar body: The operations run on each pass
    """

    _context_kind: ClassVar[Literal["sequence"]] = "sequence"

    if TYPE_CHECKING:

        def __init__(
            self,
            /,
            *,
            cond: bool | ValueRefLike,
            axis: str,
            max_passes: int | ValueRefLike | None = None,
            body: OpSequenceLike,
            **data,
        ): ...


__all__ = (
    "Break",
    "Conditional",
    "Continue",
    "DiscriminableOp",
    "ExternalBlock",
    "Iteration",
    "LinSpace",
    "NumpyArray",
    "OpBase",
    "OpSequence",
    "OpSequenceItem",
    "Range",
    "Repetition",
    "Strict",
    "Switch",
    "SwitchCase",
    "Unrolled",
    "While",
)
