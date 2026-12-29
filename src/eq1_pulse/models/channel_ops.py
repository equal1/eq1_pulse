"""Channel operations models.

These models define various operations that can be performed on channels,
including playing pulses, waiting, setting frequencies and phases,
and recording data. A :class:`Measure` or :class:`MeasureTrace` plays a pulse and acquires its
response on one channel, together; a :class:`Play` and a :class:`Record` on one channel run one after
the other.

**Frames.** Each channel has a frame: a carrier at the frame's frequency, and a phase offset over
it. Channels share a frame only where the target's channel map says so; a frame operation acts on
the frame of the channel it names, so on every channel sharing it, and is an implicit barrier
across them.

- A program starts with each frame at the frequency the channel map gives it, an offset of 0 and
  its carrier reset. Within a run nothing is reset implicitly -- frames carry over between the
  passes of a shot loop -- and nothing carries over between runs.
- A frame change takes no time in the program. It is held until the next :class:`Play`,
  :class:`Record` or :class:`Measure` on a channel of its frame, and applied there; a record
  demodulates with the frame, so it sees the change. Changes held to the same play apply in the
  order written. A :class:`Wait` leaves a channel idle and applies no held change; a play of a
  zero-amplitude pulse is a play, and applies them.
- A :class:`ResetPhase` resets the whole frame: from it, the carrier's phase and the offset are both
  0, so a :class:`SetPhase` or :class:`ShiftPhase` after it sets the offset from 0. Without a
  ``duration`` it is held like the other changes, and the carrier starts at the next play or record;
  with one, it is applied where it is written.
- :class:`SetPhase` and :class:`ShiftPhase` may be written anywhere; :class:`SetFrequency` and
  :class:`ResetPhase` are refused, by a compiler, while a play or record on a channel of the frame
  is still running. An acquisition's window counts as running until it closes, which may be after
  its channel has moved on (see *Acquisition windows* below).
- Frequencies are absolute: a compiler subtracts the line's local oscillator, read from the channel
  map. A frequency change is continuous: the carrier's phase carries over.
- A frequency change counts from its own point in time, though it is held: a compiler that applies
  it later, at the next play, corrects the carrier's phase as if it had been applied where it is
  written, or refuses -- unless a :class:`ResetPhase` on the frame follows it before that play,
  which restarts the carrier there, at the new frequency, with no history left to correct. Where
  the delay to that play is known only at run time, a compiler refuses the change. With a
  ``duration`` the change is applied at its own point in time and occupies that time on the channel.

**Acquisition windows.** A :class:`Record`, :class:`Trace`, :class:`Measure` or
:class:`MeasureTrace` acquires over a window that opens ``time_of_flight`` after the operation starts
-- left out, the channel's configured time of flight -- and lasts the operation's duration, a
measurement's being its pulse's. The channel's timeline continues when that duration has passed, so
acquisitions on it run back to back with no gap, while the window stays open, hidden, for up to its
time of flight:

- Whatever aligns the channel waits for the window to close: a :class:`Barrier`, a frame change on
  its frame (delaying the play the change is held to), a :class:`ResetPhase`, :class:`CompensateDC`
  or external block over it, and every control-flow boundary -- a loop, conditional or ``unrolled``
  block is entered with no window open, and each of its passes, branches and bodies ends with none.
- On the channel, the next window opens no earlier than the open one closes. Each window opens at
  its own operation's start plus that operation's time of flight, so back to back the times of
  flight set the gap exactly: with equal ones the windows meet; with a longer second one the windows
  are the difference apart; with a shorter one the second operation starts the difference late.
- Some targets can't start an acquisition at the same instant as a play, so a :class:`Measure` or
  :class:`MeasureTrace` needs a time of flight above 0 there; they treat 0 as an operation shorter
  than their minimum. A :class:`Record` or :class:`Trace` takes 0.
- Some targets are stricter: the time of flight is part of the channel's configuration, so it is
  the same for every acquisition on the channel throughout a run, known before the run, and has a
  minimum. They refuse a program that gives one channel's acquisitions different times of flight,
  one known only at run time, or one below their minimum.
- A :class:`Play` or a :class:`Wait` on the channel doesn't wait for it; a :class:`Wait` with
  ``duration="stretch"`` waits exactly until it closes.
- Inside a strict block an operation the window would delay is refused; a stretch wait, or one
  covering the rest of the window, written before it, makes it legal.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Literal, Self, overload

from pydantic import Field, model_validator

from .base_models import LeanModel
from .basic_types import Duration, Frequency, Magnitude, OpBase, OperationDiscriminator, Phase
from .folding import check_fold
from .identifier_str import IdentifierStr
from .pulse_types import PulseType, check_ramps
from .reference_types import ChannelRef, ChannelTarget, PulseRef, VarName
from .schema_marks import resource

if TYPE_CHECKING:
    from .basic_types import DurationLike, FrequencyLike, MagnitudeLike, PhaseLike
    from .expressions import ValueRefLike
    from .reference_types import ChannelRefLike, PulseRefLike, VariableRefLike

__all__ = (
    "Barrier",
    "ChannelOpBase",
    "ChannelUse",
    "CompensateDC",
    "DemodIntegration",
    "FullIntegration",
    "IntegrationType",
    "Measure",
    "MeasureTrace",
    "Play",
    "Record",
    "ResetPhase",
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


type ChannelUse = Literal["out", "in", "inout"]
"""The direction an operation needs its channel to have: ``inout`` for one that plays and acquires."""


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

    The measured signal is demodulated with the channel's frame -- its frequency and phase -- before
    integration. As with :class:`FullIntegration`, the result is the mean over the window: a
    voltage, in the declared unit of the variable it is written to.

    Directions: a tone ahead of the frame by some angle records at that angle, so raising the
    frame's phase by θ turns the record by -θ. The frame is the reference: a tone played and
    recorded on the same frame keeps its record when the frame's phase changes.

    ``phase`` then turns the result by +θ -- it is multiplied by e^(iθ), the direction
    :class:`~.data_ops.Discriminate`'s ``rotation`` turns -- and ``scale_cos`` and ``scale_sin``
    scale the real and imaginary parts of the turned result, for instance to flip one's sign.
    """

    integration_type: Literal["demod"] = "demod"
    """The type discriminator, always "demod"."""
    phase: Phase | ValueRef | None = None
    """Optional rotation of the result, multiplied by e^(i*phase): the way ``discriminate``'s ``rotation`` turns."""
    scale_cos: float | ValueRef = 1
    """Scaling factor for the real (cosine) part."""
    scale_sin: float | ValueRef = 1
    """Scaling factor for the imaginary (sine) part."""


class ChannelOpBase(OpBase):
    """Base class for operations involving a single channel."""

    _channel_use_: ClassVar[ChannelUse | None] = None
    """The direction this operation needs its channel to have, or :obj:`None` for either.

    A :class:`~.pulse_program.PulseProgram` refuses an operation whose channel is declared without it.
    """

    channel: ChannelTarget
    """The channel on which the operation is performed."""

    def __init__(self, channel: ChannelRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, **data)  # type: ignore[call-arg]


class Play(ChannelOpBase):
    """Play a pulse on a channel."""

    _channel_use_: ClassVar[ChannelUse | None] = "out"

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

    _channel_use_: ClassVar[ChannelUse | None] = None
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
    Inside a strict block, where waiting would add a gap, it is refused unless the channels have
    already reached the same point (:class:`~.control_flow.StrictBase`).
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

    A duration of ``"stretch"`` waits on each channel until an acquisition's open window on it closes
    (see :class:`Measure`), and takes no time where none is open. The compiler works out how long:
    inside a strict block, it is how a program writes the wait for a window whose time of flight is
    the channel's configured one.
    """

    op_type: Literal["wait"] = "wait"
    """The type discriminator, always "wait"."""
    duration: Duration | ValueRef | Literal["stretch"]
    """The duration to wait, or ``"stretch"``: until an acquisition's open window on the channel closes."""

    if TYPE_CHECKING:

        @overload
        def __init__(
            self,
            /,
            *,
            channels: list[ChannelRefLike],
            duration: Duration | dict[str, float] | ValueRefLike | Literal["stretch"],
            **data,
        ): ...

        @overload
        def __init__(
            self,
            /,
            *channels: ChannelRefLike,
            duration: Duration | dict[str, float] | ValueRefLike | Literal["stretch"],
            **data,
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

    _channel_use_: ClassVar[ChannelUse | None] = "in"

    op_type: Literal["wait_for_trigger"] = "wait_for_trigger"
    """The type discriminator, always "wait_for_trigger"."""

    def __init__(self, channel: ChannelRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, **data)


class SetFrequency(ChannelOpBase):
    """Set the frequency of a channel's frame, an absolute frequency.

    A compiler subtracts the line's local oscillator, read from the channel map, so a swept
    frequency still binds without recompiling. The change is continuous -- the carrier's phase
    carries over -- and counts from where it is written. Without :attr:`duration` it takes no time
    and is held until the next play or record on the frame: a compiler applying it there corrects
    the carrier's phase as if it had been applied where it is written, or refuses, unless a
    :class:`ResetPhase` on the frame follows before that play, restarting the carrier there. Where
    the delay to that play is known only at run time -- a swept or computed wait, a run-time branch,
    a ``while`` -- a compiler refuses the change, naming it, and suggests a :attr:`duration` or a
    :class:`ResetPhase` before the play: correcting the phase would take the running program's own
    arithmetic. With
    :attr:`duration` it is applied where it is written and occupies that time on the channel. A
    compiler refuses it while a play or record on the frame is still running.
    """

    op_type: Literal["set_frequency"] = "set_frequency"
    """The operation type discriminator, always set to "set_frequency"."""

    frequency: Frequency | ValueRef
    """The frequency to set, absolute: the carrier's frequency, not an offset from the local oscillator."""
    duration: Duration | ValueRef | None = None
    """The time the change occupies, applied where it is written; none in the program when not given."""

    def __init__(self, channel: ChannelRefLike, frequency: FrequencyLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, frequency=frequency, **data)


class ShiftFrequency(ChannelOpBase):
    """Add a frequency shift to the frequency of a channel's frame.

    A difference, so the same whatever the local oscillator. Continuous, counted from where it is
    written, and held or given a :attr:`duration` as :class:`SetFrequency` is.
    """

    op_type: Literal["shift_frequency"] = "shift_frequency"
    """The operation type discriminator, always set to "shift_frequency"."""
    frequency: Frequency | ValueRef
    """The frequency shift to apply."""
    duration: Duration | ValueRef | None = None
    """The time the change occupies, applied where it is written; none in the program when not given."""

    def __init__(self, /, channel: ChannelRefLike, frequency: FrequencyLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, frequency=frequency, **data)


class SetPhase(ChannelOpBase):
    """Set the phase offset of a channel's frame over its running carrier.

    Not the total phase: the carrier keeps running underneath, so ``set_phase(0)`` zeroes the offset
    and leaves the carrier where it is. Restarting the carrier, and zeroing the offset with it, is
    :class:`ResetPhase`. The change is held until the next play or record on the frame; it may be
    written anywhere.
    """

    op_type: Literal["set_phase"] = "set_phase"
    """The type discriminator, always "set_phase"."""
    phase: Phase | ValueRef
    """The phase offset to set."""

    def __init__(self, /, channel: ChannelRefLike, phase: PhaseLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, phase=phase, **data)


class ShiftPhase(ChannelOpBase):
    """Add to the phase offset of a channel's frame: a virtual Z.

    It may be written anywhere. Like every frame change it takes effect at the next play or record
    on the frame; a compiler may apply it sooner, while nothing on the frame is running.
    """

    op_type: Literal["shift_phase"] = "shift_phase"
    """The type discriminator, always "shift_phase"."""
    phase: Phase | ValueRef
    """The phase shift to apply."""

    def __init__(self, /, channel: ChannelRefLike, phase: PhaseLike | ValueRefLike, **data):  # noqa: D107
        super().__init__(channel=channel, phase=phase, **data)


class ResetPhase(ChannelsOpBase):
    """Reset the frames of the listed channels, every channel the program declares when none is.

    The whole frame resets: from the reset, the carrier's phase and the phase offset are both 0, so
    a :class:`SetPhase` or :class:`ShiftPhase` written after it sets the offset from 0, and the two
    give the same offset. The channels align, as at a barrier. A per-shot reset is a
    ``reset_phase`` with no channels at the top of the shot loop.

    Without :attr:`duration` it takes no time in the program and is held like any frame change:
    each carrier starts at 0 with the next play or record on its frame, where the reset is applied
    with the other held changes, in the order written. A target that resets at a play does that at
    no cost (Qblox's ``reset_ph``; QUA's ``reset_if_phase``, with ``reset_frame``). With
    :attr:`duration` it is applied where it is written: the carriers start at 0 at that instant, and
    the reset occupies the duration on every listed channel; a compiler that needs longer refuses.
    Channels whose carriers start at the same instant are in phase with each other. A compiler
    refuses a reset while a play or record on one of its frames is still running. Inside a strict
    block it is refused unless its channels have already reached the same point
    (:class:`~.control_flow.StrictBase`).

    Wire form: ``{"reset_phase": {"channels": [...], "duration": ...}}``, or the bare tag
    ``"reset_phase"`` for every channel and no duration.
    """

    op_type: Literal["reset_phase"] = "reset_phase"
    """The type discriminator, always "reset_phase"."""
    channels: list[ChannelTarget] = Field(default_factory=list)
    """The channels whose frames reset; every channel the program declares when empty."""
    duration: Duration | ValueRef | None = None
    """The time the reset occupies on every listed channel; none in the program when not given."""

    if TYPE_CHECKING:

        @overload
        def __init__(
            self,
            /,
            *,
            channels: list[ChannelRefLike] | None = None,
            duration: DurationLike | ValueRefLike | None = None,
            **data,
        ): ...

        @overload
        def __init__(
            self, /, *channels: ChannelRefLike, duration: DurationLike | ValueRefLike | None = None, **data
        ): ...

        def __init__(self, *args, **data): ...  # noqa: D107

    @model_validator(mode="after")
    def _validate_channels(self) -> Self:
        names = [ch.root for ch in self.channels if isinstance(ch, ChannelRef)]
        if len(names) != len(set(names)):
            raise ValueError(f"reset_phase names a channel twice: {names}")
        return self


class Record(ChannelOpBase):
    """Acquire scalar data from the channel with integration.

    The integration type can be either "full" or "demod".
    Full integration is the mean of the signal over the window.
    Demod integration demodulates the signal with the channel's frame and takes the mean over the
    window; :class:`DemodIntegration` gives the directions.
    Either way the result is a voltage, in the declared unit of the variable it is written to.

    The result of the integration is saved into a scalar (complex) variable.

    The window opens :attr:`time_of_flight` after the record starts and lasts :attr:`duration`; the
    channel moves on when the duration has passed, and the window stays open until it closes (see
    *Acquisition windows* in :mod:`~eq1_pulse.models.channel_ops`). A record is a :class:`Measure`
    that plays no pulse.

    Further processing may be applied to the result, such as projection to real/imaginary parts,
    see :class:`Discriminate`.
    """

    _channel_use_: ClassVar[ChannelUse | None] = "in"

    op_type: Literal["record"] = "record"
    """The type discriminator, always "record"."""
    var: VarName
    """The variable to store the acquisition result."""
    duration: Duration | ValueRef
    """The duration of the acquisition."""
    integration: FullIntegration | DemodIntegration
    """The integration method to use."""
    time_of_flight: Duration | ValueRef | None = None
    """The delay from the start of the record to the opening of its window; :obj:`None` applies the
    channel's configured time of flight."""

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
    the time of flight and any offset at which the target opens its window. The window's timing is a
    :class:`Record`'s: the channel moves on after :attr:`duration`, and the window stays open until
    it closes (see *Acquisition windows* in :mod:`~eq1_pulse.models.channel_ops`).

    Each sample is a voltage in :attr:`unit`: the consumer converts the hardware's own units and
    records the scale factor. A ``float`` trace reads a channel with one input, a ``complex`` trace
    a channel with two, as I + jQ; a target refuses a channel that doesn't match.

    :attr:`mode` and :attr:`fold` follow :class:`~.data_ops.Store`'s rules, and every trace of one key
    is the same operation, apart from where it sits (see :mod:`~.results`).
    """

    _channel_use_: ClassVar[ChannelUse | None] = "in"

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


class Measure(ChannelOpBase):
    """Play a pulse and record the response on the same channel, together.

    The pulse starts with the operation. The acquisition window lasts as long as the pulse and opens
    :attr:`time_of_flight` after the pulse starts. The result is a :class:`Record`'s: the mean of the
    samples over the window, demodulated for :class:`DemodIntegration`, written to :attr:`var` as a
    voltage in its declared unit.

    The channel's timeline continues at the end of the pulse, so measurements on it run back to back
    with no gap, while the window stays open, hidden, for up to its time of flight. What waits for
    it to close is the same for every acquisition: see *Acquisition windows* in
    :mod:`~eq1_pulse.models.channel_ops`. A :class:`Record` is a measurement that plays no pulse.

    A :class:`Play` and a :class:`Record` on one channel run one after the other; a window of another
    length or another offset is a play on one channel and a record on another, aligned by a
    ``barrier``.
    """

    _channel_use_: ClassVar[ChannelUse | None] = "inout"

    op_type: Literal["measure"] = "measure"
    """The type discriminator, always "measure"."""
    pulse: PulseType | PulseRef
    """The pulse played; the window lasts as long as it does."""
    scale_amp: float | complex | ValueRef | None = None
    """Optional amplitude scaling factor for the pulse."""
    var: VarName
    """The variable the result is written to."""
    integration: FullIntegration | DemodIntegration
    """The integration method to use."""
    time_of_flight: Duration | ValueRef | None = None
    """The delay from the start of the pulse to the opening of the window; :obj:`None` applies the
    channel's configured time of flight."""

    if TYPE_CHECKING:

        def __init__(  # noqa: D107
            self,
            /,
            channel: ChannelRefLike,
            *,
            pulse: PulseType | PulseRefLike,
            var: VariableRefLike,
            integration: FullIntegration | DemodIntegration,
            scale_amp: float | complex | ValueRefLike | None = None,
            time_of_flight: DurationLike | ValueRefLike | None = None,
            **data,
        ): ...


class MeasureTrace(ChannelOpBase):
    """Play a pulse and capture the raw samples of the response on the same channel, together.

    The timing is a :class:`Measure`'s: the window lasts as long as the pulse and opens
    :attr:`time_of_flight` after the pulse starts; the channel continues at the end of the pulse,
    and whatever aligns it waits for the window to close. The result is a :class:`Trace`'s, written straight to
    :attr:`key`, with the sample times measured from the start of the pulse. Time-of-flight
    calibration is the usual use: a trace with a time of flight of 0 shows where the pulse arrives.

    :attr:`mode` and :attr:`fold` follow :class:`~.data_ops.Store`'s rules. Every trace of one key,
    from a :class:`Trace` or a :class:`MeasureTrace`, is the same operation apart from where it sits
    (see :mod:`~.results`).
    """

    _channel_use_: ClassVar[ChannelUse | None] = "inout"

    op_type: Literal["measure_trace"] = "measure_trace"
    """The type discriminator, always "measure_trace"."""
    pulse: PulseType | PulseRef
    """The pulse played; the window lasts as long as it does."""
    scale_amp: float | complex | ValueRef | None = None
    """Optional amplitude scaling factor for the pulse."""
    key: Annotated[str, resource("stream")]
    """The result the samples are written to."""
    time_of_flight: Duration | ValueRef | None = None
    """The delay from the start of the pulse to the opening of the window; :obj:`None` applies the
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
            pulse: PulseType | PulseRefLike,
            key: str,
            scale_amp: float | complex | ValueRefLike | None = None,
            time_of_flight: DurationLike | ValueRefLike | None = None,
            dtype: TraceDType = "float",
            unit: TraceUnit = "V",
            mode: TraceModeLike | None = None,
            fold: list[str] | None = None,
            **data,
        ): ...

    @model_validator(mode="after")
    def _validate_fold(self) -> Self:
        check_fold("measure_trace", self.key, self.mode, self.fold)
        return self


class CompensateDC(ChannelsOpBase):
    """Apply DC offset compensation to one or more channels.

    Each channel has one accumulator: the area of everything played on it since its last reset,
    counted over the **executed path** -- a play in a branch not taken counts nothing, and a play
    in a loop counts once per pass. A compensation pulse is never itself accumulated.

    The listed channels are compensated together: they start aligned, as after a barrier on all of
    them; each plays a square wave whose amplitude, from its own accumulator, brings its average
    back to zero; and they end aligned, as after a barrier, so the next operation on any of them
    starts after the longest compensation. Inside a strict block, aligning them must add no gap
    (:class:`~.control_flow.StrictBase`).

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

    _channel_use_: ClassVar[ChannelUse | None] = "out"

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
        check_ramps("dc_comp", self.duration, rise_time=self.rise_time, fall_time=self.fall_time)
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
    | ResetPhase
    | Record
    | Trace
    | Measure
    | MeasureTrace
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
ResetPhase.model_rebuild()
SetFrequency.model_rebuild()
ShiftFrequency.model_rebuild()
SetPhase.model_rebuild()
ShiftPhase.model_rebuild()
Record.model_rebuild()
Trace.model_rebuild()
Measure.model_rebuild()
MeasureTrace.model_rebuild()
CompensateDC.model_rebuild()
