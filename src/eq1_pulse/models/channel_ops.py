"""Channel operations models.

These models define various operations that can be performed on channels,
including playing pulses, waiting, setting frequencies and phases,
and recording data.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Literal, Self, overload

from pydantic import Field, model_validator

from .base_models import LeanModel
from .basic_types import Duration, Frequency, Magnitude, OpBase, OperationDiscriminator, Phase
from .folding import check_fold
from .identifier_str import IdentifierStr
from .pulse_types import PulseType
from .reference_types import ChannelRef, ChannelTarget, PulseRef, VarName
from .schema_marks import resource

if TYPE_CHECKING:
    from .basic_types import DurationLike, FrequencyLike, MagnitudeLike, PhaseLike
    from .expressions import ValueRefLike
    from .reference_types import ChannelRefLike, PulseRefLike, VariableRefLike

__all__ = (
    "Barrier",
    "ChannelOpBase",
    "CompensateDC",
    "DemodIntegration",
    "FullIntegration",
    "IntegrationType",
    "Play",
    "Record",
    "SetFrequency",
    "SetPhase",
    "ShiftFrequency",
    "ShiftPhase",
    "Trace",
    "TraceDType",
    "TraceMode",
    "TraceUnit",
    "Wait",
    "WaitForTrigger",
)


class IntegrationType(LeanModel):
    """Base class for different types of integration operations."""

    integration_type: Any  # str
    """The type discriminator for integration types."""


class FullIntegration(IntegrationType):
    """The mean of the measured samples over the acquisition window.

    The result is a voltage, in the declared unit of the variable it is written to. Hardware that
    sums instead of averaging is scaled by the consumer -- by the window length, the hardware's own
    scaling and the unit conversion -- so that results come back in that unit.
    """

    integration_type: Literal["full"] = "full"
    """The type discriminator, always "full"."""


class DemodIntegration(IntegrationType):
    """Demodulation integration of measured values.

    The demodulation operation will multiply the measured signal with
    the channels' output signal before integration. As with :class:`FullIntegration`, the result is
    the mean over the window: a voltage, in the declared unit of the variable it is written to.
    If scale_cos/scale_sin are specified they can be used to scale and "flip" the real/imaginary parts of the result.

    An optional phase may be applied to rotate the result.
    """

    integration_type: Literal["demod"] = "demod"
    """The type discriminator, always "demod"."""
    phase: Phase | ValueRef | None = None
    """Optional phase rotation to apply to the result."""
    scale_cos: float | ValueRef = 1
    """Scaling factor for the real (cosine) part."""
    scale_sin: float | ValueRef = 1
    """Scaling factor for the imaginary (sine) part."""


class ChannelOpBase(OpBase):
    """Base class for operations involving a single channel."""

    _channel_use_: ClassVar[Literal["out", "in"] | None] = None
    """The direction this operation needs its channel to have, or :obj:`None` for either.

    A :class:`~.document.Document` refuses an operation whose channel is declared without it.
    """

    channel: ChannelTarget
    """The channel on which the operation is performed."""

    def __init__(self, channel: ChannelRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, **data)  # type: ignore[call-arg]


class Play(ChannelOpBase):
    """Play a pulse on a channel."""

    _channel_use_: ClassVar[Literal["out", "in"] | None] = "out"

    op_type: Literal["play"] = "play"
    """The operation type discriminator, always set to "play"."""

    pulse: PulseType | PulseRef
    """The pulse to be played on the channel."""

    scale_amp: float | complex | ValueRef | None = None
    """Optional amplitude scaling factor for the pulse."""

    cond: ValueRef | None = None
    """Optional condition variable to control whether the pulse is played."""

    def __init__(self, channel: ChannelRefLike, pulse: PulseType | PulseRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, pulse=pulse, **data)


class ChannelsOpBase(OpBase):
    """Base class for operations involving multiple channels."""

    _channel_use_: ClassVar[Literal["out", "in"] | None] = None
    """The direction this operation needs each of its channels to have, or :obj:`None` for either."""

    channels: list[ChannelTarget]
    """The channels involved in the operation."""

    def __init__(self, *channels: ChannelRefLike, **data):
        """Initialize with channels."""
        if not channels:
            super().__init__(**data)
        else:
            super().__init__(channels=list(channels), **data)  # type: ignore[call-arg]


class Barrier(ChannelsOpBase):
    """Synchronize channels.

    The barrier operation causes channels to wait until all channels have reached the barrier.
    """

    op_type: Literal["barrier"] = "barrier"
    """The type discriminator, always "barrier"."""

    if TYPE_CHECKING:

        @overload
        def __init__(self, /, *, channels: list[ChannelRefLike], **data): ...

        @overload
        def __init__(self, /, *channels: ChannelRefLike, **data): ...

        def __init__(self, *args, **data): ...  # noqa: D107


class Wait(ChannelsOpBase):
    """Add wait of duration on channel(s).

    The wait operations are scheduled to start as soon as possible on each channel.

    The relative timing between channels is not guaranteed.

    ``Wait`` is the more primitive counterpart of OpenQASM's multi-resource ``delay``, which
    conflates a barrier with a delay. The composite decomposes exactly:

    .. code-block:: text

        import:   delay[d] a, b;   ->   barrier(a, b) ; wait(a, b, d)
        export:   wait(a, b, d)    ->   delay[d] a;  delay[d] b;

    The import identity holds because after ``barrier(a, b)`` both channels' cursors are equal, so
    an independent per-channel wait lands both ends at ``max(...) + d`` -- precisely the OpenQASM
    semantics. The export identity holds because a single-resource ``delay`` advances only its own
    cursor.
    """

    op_type: Literal["wait"] = "wait"
    """The type discriminator, always "wait"."""
    duration: Duration | ValueRef
    """The duration to wait."""

    if TYPE_CHECKING:

        @overload
        def __init__(
            self, /, *, channels: list[ChannelRefLike], duration: Duration | dict[str, float] | ValueRefLike, **data
        ): ...

        @overload
        def __init__(
            self, /, *channels: ChannelRefLike, duration: Duration | dict[str, float] | ValueRefLike, **data
        ): ...

        def __init__(self, *args, **data): ...  # noqa: D107


class WaitForTrigger(ChannelOpBase):
    """Wait on a channel until a digital trigger line goes high.

    The channel must be a digital input line. Nothing in the IR enforces this; it is a property of
    the target's hardware configuration, same as every other channel property.

    This operation blocks only its own channel's timeline until the line goes high. It is **not** a
    barrier -- other channels continue independently. To make several channels wait on one trigger,
    combine ``barrier`` with a ``wait_for_trigger`` on each:

    .. code-block:: text

        barrier(a, b) ; wait_for_trigger(a) ; wait_for_trigger(b)
    """

    _channel_use_: ClassVar[Literal["out", "in"] | None] = "in"

    op_type: Literal["wait_for_trigger"] = "wait_for_trigger"
    """The type discriminator, always "wait_for_trigger"."""

    def __init__(self, channel: ChannelRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, **data)


class SetFrequency(ChannelOpBase):
    """Set the frequency of a channel."""

    op_type: Literal["set_frequency"] = "set_frequency"
    """The operation type discriminator, always set to "set_frequency"."""

    frequency: Frequency | ValueRef
    """The frequency to set."""

    def __init__(self, channel: ChannelRefLike, frequency: FrequencyLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, frequency=frequency, **data)


class ShiftFrequency(ChannelOpBase):
    """Add a frequency shift to the channel frequency."""

    op_type: Literal["shift_frequency"] = "shift_frequency"
    """The operation type discriminator, always set to "shift_frequency"."""
    frequency: Frequency | ValueRef
    """The frequency shift to apply."""

    def __init__(self, /, channel: ChannelRefLike, frequency: FrequencyLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, frequency=frequency, **data)


class SetPhase(ChannelOpBase):
    """Set the phase of a channel."""

    op_type: Literal["set_phase"] = "set_phase"
    """The type discriminator, always "set_phase"."""
    phase: Phase | ValueRef
    """The phase to set."""

    def __init__(self, /, channel: ChannelRefLike, phase: PhaseLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, phase=phase, **data)


class ShiftPhase(ChannelOpBase):
    """Add a phase shift to the channel phase."""

    op_type: Literal["shift_phase"] = "shift_phase"
    """The type discriminator, always "shift_phase"."""
    phase: Phase | ValueRef
    """The phase shift to apply."""

    def __init__(self, /, channel: ChannelRefLike, phase: PhaseLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, phase=phase, **data)


class Record(ChannelOpBase):
    """Acquire scalar data from the channel with integration.

    The integration type can be either "full" or "demod".
    Full integration is the mean of the signal over the window.
    Demod integration is a complex multiplication of the signal with the channel's
    frequency and phase followed by the mean over the window.
    Either way the result is a voltage, in the declared unit of the variable it is written to.

    The result of the integration is saved into a scalar (complex) variable.

    Further processing may be applied to the result, such as projection to real/imaginary parts,
    see :class:`Discriminate`.
    """

    _channel_use_: ClassVar[Literal["out", "in"] | None] = "in"

    op_type: Literal["record"] = "record"
    """The type discriminator, always "record"."""
    var: VarName
    """The variable to store the acquisition result."""
    duration: Duration | ValueRef
    """The duration of the acquisition."""
    integration: FullIntegration | DemodIntegration
    """The integration method to use."""
    time_of_flight: Duration | ValueRef | None = None
    """Optional delay before starting acquisition."""

    if TYPE_CHECKING:

        def __init__(  # noqa: D107
            self,
            /,
            channel: ChannelRefLike,
            *,
            var: VariableRefLike,
            duration: DurationLike | ValueRefLike,
            integration: FullIntegration | DemodIntegration = ...,
            time_of_flight: DurationLike | ValueRefLike | None = None,
            **data,
        ): ...


class TraceMode(StrEnum):
    """How a trace folds the loops it lists in ``fold``: into the last trace, or the mean trace.

    As for :class:`~.data_ops.StoreMode`, a mode is given exactly when ``fold`` names a loop. A
    trace's samples are voltages, so there is no ``count``.
    """

    Last = "last"
    Average = "average"


type TraceModeLiteral = Literal["last", "average"]
type TraceModeLike = TraceMode | TraceModeLiteral

type TraceDType = Literal["float", "complex"]
"""A trace's value type: ``float`` from a channel with one input, ``complex`` from one with two (I + jQ)."""

type TraceUnit = Literal["V", "mV"]
"""A trace's unit: a voltage."""


class Trace(ChannelOpBase):
    """Capture the raw samples of a channel's input, straight into a result.

    A trace writes the result :attr:`key` directly, with no variable in between: no register holds a
    raw trace, so nothing in the program can read one. The result's axes are the enclosing loops
    that aren't folded, then ``sample``. The coordinates of ``sample`` are the sample times,
    measured from the start of the trace on the channel's timeline. The target sets the sample
    period, and so the number of samples, and reports the coordinates with the result: they carry
    the time of flight and any offset at which the target opens its window.

    Each sample is a voltage in :attr:`unit`: the consumer converts the hardware's own units and
    records the scale factor. A ``float`` trace reads a channel with one input, a ``complex`` trace
    a channel with two, as I + jQ; a target refuses a channel that doesn't match.

    :attr:`mode` and :attr:`fold` follow :class:`~.data_ops.Store`'s rules, and every trace of one key
    is the same operation, apart from where it sits (see :mod:`~.results`).
    """

    _channel_use_: ClassVar[Literal["out", "in"] | None] = "in"

    op_type: Literal["trace"] = "trace"
    """The type discriminator, always "trace"."""
    key: Annotated[str, resource("stream")]
    """The result the samples are written to."""
    duration: Duration | ValueRef
    """The length of the acquisition window."""
    time_of_flight: Duration | ValueRef | None = None
    """The delay from the start of the trace to the opening of its window; :obj:`None` applies the
    channel's configured time of flight."""
    dtype: TraceDType = "float"
    """``float`` (the default) or ``complex``."""
    unit: TraceUnit = "V"
    """The voltage unit of the samples: ``V`` (the default) or ``mV``."""
    mode: TraceMode | None = None
    """How the loops in :attr:`fold` are folded: ``last`` or ``average``. Given exactly when
    :attr:`fold` names a loop."""
    fold: list[IdentifierStr] = Field(default_factory=list)
    """The axis names of the enclosing loops to fold, by :attr:`mode`. Every other loop is an axis."""

    if TYPE_CHECKING:

        def __init__(  # noqa: D107
            self,
            /,
            channel: ChannelRefLike,
            *,
            key: str,
            duration: DurationLike | ValueRefLike,
            time_of_flight: DurationLike | ValueRefLike | None = None,
            dtype: TraceDType = "float",
            unit: TraceUnit = "V",
            mode: TraceModeLike | None = None,
            fold: list[str] | None = None,
            **data,
        ): ...

    @model_validator(mode="after")
    def _validate_fold(self) -> Self:
        check_fold("trace", self.key, self.mode, self.fold)
        return self


class CompensateDC(ChannelsOpBase):
    """Apply DC offset compensation to one or more channels.

    Each channel has one accumulator: the area of everything played on it since its last reset,
    counted over the **executed path** -- a play in a branch not taken counts nothing, and a play
    in a loop counts once per pass. A compensation pulse is never itself accumulated.

    The listed channels are compensated together: they start aligned, as after a barrier on all of
    them; each plays a square wave whose amplitude, from its own accumulator, brings its average
    back to zero; and they end aligned, as after a barrier, so the next operation on any of them
    starts after the longest compensation.

    A ``"reset"`` duration zeroes the listed channels' accumulators. It plays nothing, takes no time
    and aligns nothing. An ``"auto"`` duration is, for each channel, the shortest duration on the
    target's grid whose compensating amplitude stays within ``max_amp``, which it therefore
    requires.

    If ``max_amp`` is specified, the amplitude of each compensation pulse is limited to that value.
    If the amplitude is calculated to be higher, the pulse area is subtracted from the accumulated value,
    leaving the possibility to compensate the rest in the following operations.

    If ``rise_time`` and ``fall_time`` are specified, they define the duration of linear ramps
    at the beginning and end of the compensation pulse. The ramps are included in the area calculation.
    The rise and fall times are also included in the total duration of the compensation pulse.
    """

    _channel_use_: ClassVar[Literal["out", "in"] | None] = "out"

    op_type: Literal["dc_comp"] = "dc_comp"
    """The type discriminator, always "dc_comp"."""
    duration: Literal["reset", "auto"] | Duration | ValueRef
    """The compensation pulse's duration; ``"auto"``, the shortest duration on the target's grid whose
    compensating amplitude stays within :attr:`max_amp`; or ``"reset"``, which zeroes the
    accumulator without playing anything."""

    max_amp: Magnitude | ValueRef | None = None
    """Maximum amplitude limit for the compensation pulse."""

    rise_time: Duration | ValueRef | None = None
    """Duration of the rising edge ramp."""
    fall_time: Duration | ValueRef | None = None
    """Duration of the falling edge ramp."""

    if TYPE_CHECKING:

        @overload
        def __init__(
            self,
            /,
            *,
            channels: list[ChannelRefLike],
            duration: Literal["reset", "auto"] | DurationLike | ValueRefLike,
            max_amp: MagnitudeLike | ValueRefLike | None = None,
            **data,
        ): ...

        @overload
        def __init__(
            self,
            /,
            *channels: ChannelRefLike,
            duration: Literal["reset", "auto"] | DurationLike | ValueRefLike,
            max_amp: MagnitudeLike | ValueRefLike | None = None,
            **data,
        ): ...

        def __init__(self, *args, **data): ...  # noqa: D107

    @model_validator(mode="after")
    def _validate_channels(self) -> Self:
        if not self.channels:
            raise ValueError("dc_comp needs at least one channel")
        names = [ch.root for ch in self.channels if isinstance(ch, ChannelRef)]
        if len(names) != len(set(names)):
            raise ValueError(f"dc_comp names a channel twice: {names}")
        return self

    @model_validator(mode="after")
    def _validate_duration(self) -> Self:
        if self.duration == "reset" and (
            self.max_amp is not None or self.rise_time is not None or self.fall_time is not None
        ):
            raise ValueError("dc_comp: a 'reset' plays nothing, so it takes no max_amp, rise_time or fall_time")
        if self.duration == "auto" and self.max_amp is None:
            raise ValueError("dc_comp: an 'auto' duration is the shortest one within max_amp, so it needs max_amp")
        return self


type ChannelOp = Annotated[
    Play
    | Wait
    | WaitForTrigger
    | Barrier
    | SetFrequency
    | ShiftFrequency
    | SetPhase
    | ShiftPhase
    | Record
    | Trace
    | CompensateDC,
    OperationDiscriminator(),
]
"""Channel operation type.

This is a closed set of channel operations that can be used in a sequence.
Each one is spelled as the single-key object ``{op_type: payload}`` -- ``{"play": {...}}`` -- and
:class:`~.basic_types.OperationDiscriminator` selects the member by that sole key.
"""

# Deferred: this module is reachable (via `pulse_types`) before `expressions` has finished defining
# `ValueRef`, so importing it at the top would recurse back through that edge. By the time this
# runs, every class above is already defined, so the rebuild below is all that is left to resolve.
from .expressions import ValueRef  # noqa: E402

DemodIntegration.model_rebuild()
Play.model_rebuild()
Wait.model_rebuild()
SetFrequency.model_rebuild()
ShiftFrequency.model_rebuild()
SetPhase.model_rebuild()
ShiftPhase.model_rebuild()
Record.model_rebuild()
Trace.model_rebuild()
CompensateDC.model_rebuild()
