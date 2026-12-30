# ruff: noqa: D100, D107
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, Self

import numpy as np
from pydantic import (
    ConfigDict,
    Discriminator,
    Tag,
    model_validator,
)

from .base_models import LeanModel as _LeanModel
from .basic_types import (
    COMPLEX_VOLTAGE_TAG,
    Amplitude,
    Angle,
    ComplexVoltage,
    Duration,
    Frequency,
    Time,
    Voltage,
    dimension_tag_of,
    dimension_tag_of_unit_mapping,
    dimension_unit_tag_map,
)
from .complex import complex_from_tuple
from .identifier_str import FullyQualifiedIdentifier
from .nd_array import NumpyArray, NumpyComplexArray1D, NumpyFloatArray1D
from .reference_types import ExternalRef, ExtRefDict, PulseRef, VariableRef
from .schema_marks import branches_overlap, tag_is_required

if TYPE_CHECKING:
    from .basic_types import AngleLike, ComplexVoltageLike, FrequencyLike, TimeLike, VoltageLike
    from .expressions import ValueRefLike
    from .reference_types import PulseRefLike, VariableRefLike

__all__ = (
    "AnalogPulseBase",
    "ArbitrarySampledPulse",
    "DigitalTriggerPulse",
    "ExternalParamScalarValue",
    "ExternalParamValue",
    "ExternalParamValueLike",
    "ExternalPulse",
    "PulseParamScalarValue",
    "PulseParamValue",
    "PulseParamValueLike",
    "PulseType",
    "SinePulse",
    "SquarePulse",
    "StepPulse",
)


def check_ramps(what: str, duration: Any, **ramps: Any) -> None:
    """Refuse linear ramps that take longer than the pulse they are part of.

    Only literal durations are compared: a ramp known later adds nothing, as no duration is negative.

    :param what: The pulse or operation, for the message.
    :param duration: Its duration.
    :param ramps: Its ramp times, by field name.
    :raises ValueError: If the literal ramps add up to more than the literal duration.
    """
    if not isinstance(duration, Duration):
        return
    known = {name: ramp for name, ramp in ramps.items() if isinstance(ramp, Duration)}
    total = sum(ramp.s for ramp in known.values())
    # A tolerance, as 0.1 us + 0.2 us comes out a rounding step past 0.3 us.
    if total > duration.s and not math.isclose(total, duration.s, rel_tol=1e-9):
        spelled = ", ".join(f"{name} {ramp.model_dump()}" for name, ramp in known.items())
        raise ValueError(
            f"{what}: its ramps ({spelled}) are part of its duration ({duration.model_dump()}) and may not exceed it"
        )


class PulseBase(_LeanModel):
    """Base class for all pulse types."""

    pulse_type: Any  # str
    """The type discriminator for pulse types."""
    duration: Duration | ValueRef
    """The duration of the pulse."""

    model_config = ConfigDict(json_schema_extra=tag_is_required("pulse_type"))

    if TYPE_CHECKING:

        def __init__(
            self,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            **data,
        ): ...


class AnalogPulseBase(PulseBase):
    """Base class for pulse types that carry an amplitude.

    Split out from :class:`PulseBase` so that a pulse with no analog level -- such as
    :class:`DigitalTriggerPulse` -- is not forced to declare one.
    """

    amplitude: Amplitude | ValueRef
    """The amplitude of the pulse."""

    if TYPE_CHECKING:

        def __init__(
            self,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            **data,
        ): ...


class SquarePulse(AnalogPulseBase):
    """Square pulse with optional rise and fall times.

    If rise and fall times are specified, the pulse will
    have linear ramps at the beginning and end.

    These ramps shorten the flat top duration accordingly.
    """

    pulse_type: Literal["square"] = "square"
    """The type discriminator, always "square"."""
    rise_time: Duration | ValueRef | None = None
    """The rise time of the pulse. It's also included in the total duration."""
    fall_time: Duration | ValueRef | None = None
    """The fall time of the pulse. It's also included in the total duration."""

    if TYPE_CHECKING:

        def __init__(
            self,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            rise_time: Duration | dict[str, float] | ValueRefLike | None = None,
            fall_time: Duration | dict[str, float] | ValueRefLike | None = None,
            **data,
        ): ...

    @model_validator(mode="after")
    def _validate_ramps(self) -> Self:
        check_ramps("square pulse", self.duration, rise_time=self.rise_time, fall_time=self.fall_time)
        return self


class SinePulse(AnalogPulseBase):
    r"""A complex sinusoid, or a linear chirp, as an envelope over the frame's carrier.

    Its samples, as quantify-scheduler computes them, are

    .. math::

        s(t) = A \exp\left(i 2\pi \left(\frac{f_1 - f_0}{2T} t + f_0\right) t\right)

    where :math:`A` is the (complex) :attr:`amplitude`, :math:`T` the :attr:`duration`, :math:`f_0`
    the :attr:`frequency` and :math:`f_1` the :attr:`to_frequency` (:math:`f_0` without one), at
    :math:`t_k = k / f_s` for :math:`k = 0, \ldots, N-1`, where :math:`f_s` is the target's sample
    rate and :math:`N` is :math:`T f_s` rounded to the nearest whole number, a tie away from zero. The
    phase is 0 at :math:`t = 0`. Each frequency is relative to the frame's carrier, may be negative,
    and must satisfy :math:`|f| \le f_s / 2`. Like every played pulse it is sampled for its written
    duration, and its time on the channel is rounded up to the target's timing grid by padding it
    with zeros (:mod:`~.pulse_program`).
    """

    pulse_type: Literal["sine"] = "sine"
    """The type discriminator, always "sine"."""
    frequency: Frequency | ValueRef
    """The frequency of the sine wave."""
    to_frequency: Frequency | ValueRef | None = None
    """The target frequency for frequency sweeps."""

    if TYPE_CHECKING:

        def __init__(
            self,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            frequency: Frequency | dict[str, float] | ValueRefLike,
            to_frequency: Frequency | dict[str, float] | ValueRefLike | None = None,
            **data,
        ): ...


class ExternalPulse(AnalogPulseBase):
    """Pulse type that references an externally defined pulse function.

    The amplitude refers to the reference amplitude of the pulse, which is usually the peak amplitude.
    The duration refers to the total duration of the pulse.

    The pulse function is expected to be defined elsewhere, such as in a pulse library or a hardware definition.
    """

    pulse_type: Literal["external"] = "external"
    """The type discriminator for external pulses. It is always "external"."""
    function: FullyQualifiedIdentifier
    """The name of the externally defined pulse function to use."""
    duration: Duration | ValueRef
    """The duration of the pulse."""
    amplitude: Amplitude | ValueRef
    """The reference amplitude of the pulse. This is usually the peak amplitude."""
    params: dict[str, ExternalParamValue] | None = None
    """Additional parameters to pass to the pulse function."""

    if TYPE_CHECKING:

        def __init__(
            self,
            function: FullyQualifiedIdentifier,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            params: dict[str, ExternalParamValueLike] | None = None,
        ): ...

    else:

        def __init__(self, /, function, **data):
            super().__init__(function=function, **data)


class ArbitrarySampledPulse(AnalogPulseBase):
    """Pulse type that uses arbitrary sampled waveform data.

    The amplitude refers to the reference amplitude of the pulse, which is usually the peak amplitude.
    The duration refers to the total duration of the pulse.
    The samples (complex or real) are expected to be normalized between -1 and 1, and will be scaled by the amplitude.
    The samples are distributed over the duration of the pulse (uniformly or according to custom `time_points`),
    with interpolation applied as needed.
    """

    pulse_type: Literal["arbitrary"] = "arbitrary"
    """The type discriminator for arbitrary sampled pulses. It is always "arbitrary"."""
    samples: NumpyFloatArray1D | NumpyComplexArray1D
    """The normalized samples of the pulse waveform."""
    interpolation: str | None = None
    """The interpolation between samples when resampling: ``"linear"`` (also :obj:`None`), ``"nearest"``,
    ``"previous"`` (each sample held until the next) or ``"cubic"`` (a natural cubic spline); a
    target may know others. Past the last sample its value is held."""
    time_points: NumpyFloatArray1D | None = None
    """The times of the samples, normalised: increasing, within 0 to 1, scaled by the duration.

    If :obj:`None`, ``n`` samples sit at ``i * duration / n``, one period apart when ``n`` is the
    number of periods in the duration."""

    if TYPE_CHECKING:

        def __init__(
            self,
            samples: list[float] | list[complex] | NumpyArray | VariableRefLike,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            interpolation: str | None = None,
            time_points: list[float] | NumpyArray | None = None,
        ): ...

    else:

        def __init__(self, /, samples, **data):
            super().__init__(samples=samples, **data)

    model_config = ConfigDict(
        arbitrary_types_allowed=True,
    )


class StepPulse(AnalogPulseBase):
    """Pulse that moves the channel to a new held level and leaves it there.

    ``amplitude`` is **absolute**: the level the channel holds afterwards, not a change from the
    level it holds now. Unlike every other pulse, the level does not return when the pulse ends: it
    **persists** and becomes the channel's held level, which subsequent pulses on that channel are
    relative to. A channel holds 0 until its first step.

    Without ``ramp_time`` the level is reached instantaneously at the start of the pulse. With it,
    the channel ramps linearly from the level it holds now -- which need not be known when the
    program is written: a swept or computed level is fine -- to ``amplitude`` over ``ramp_time``,
    and holds it from then on. A ramp to zero is a step to amplitude 0 with a ``ramp_time``.

    ``duration`` is how long the step **occupies the channel**, not how long the level lasts -- the
    level outlives the pulse. ``duration`` exists so that the next operation on the channel is
    correctly ordered after this one, and it includes ``ramp_time``, which may not exceed it. This
    is what distinguishes a step from a :class:`SquarePulse` of the same duration and amplitude,
    and it cannot be inferred from the fields alone::

        amp                                      amp
             ┌──────────────────────                   /──────────────────
             │                                        /
        ─────┘                                   ────/
             |<-dur->|                               |<-ramp->|
                     ^ next operation                |<---dur--->|
                                                                 ^ next operation
    """

    pulse_type: Literal["step"] = "step"
    """The type discriminator, always "step"."""
    ramp_time: Duration | ValueRef | None = None
    """The time of a linear ramp from the held level to ``amplitude``, at the start of the pulse and
    included in ``duration``; :obj:`None` for an instantaneous step."""

    if TYPE_CHECKING:

        def __init__(
            self,
            *,
            duration: Duration | dict[str, float] | ValueRefLike,
            amplitude: Amplitude | dict[str, float | complex] | ValueRefLike,
            ramp_time: Duration | dict[str, float] | ValueRefLike | None = None,
            **data,
        ): ...

    @model_validator(mode="after")
    def _validate_ramp_time(self) -> Self:
        ramp, duration = self.ramp_time, self.duration
        if isinstance(ramp, Duration) and isinstance(duration, Duration) and ramp > duration:
            raise ValueError(
                f"A step's ramp_time ({ramp.model_dump()}) is part of its duration ({duration.model_dump()}) "
                "and may not exceed it."
            )
        return self


class DigitalTriggerPulse(PulseBase):
    """Pulse that sets a digital trigger line high for its duration.

    The line goes high at the start of the pulse and returns low at the end -- unlike
    :class:`StepPulse`, nothing persists past the pulse. It carries no amplitude: it is played on a
    digital output line, which the target's hardware configuration -- not this model -- identifies as
    digital.
    """

    pulse_type: Literal["trigger"] = "trigger"
    """The type discriminator, always "trigger"."""


type PulseType = Annotated[
    SquarePulse | SinePulse | ExternalPulse | ArbitrarySampledPulse | StepPulse | DigitalTriggerPulse,
    Discriminator("pulse_type"),
]
"""All the supported pulse types, discriminated by the "pulse_type" field."""


type ExternalParamScalarValue = bool | float | int | complex_from_tuple | str
"""Scalar parameter value for externally defined pulses and blocks.

:obj:`complex` is represented as :data:`~.complex.complex_from_tuple` (a ``(real, imag)`` pair)
rather than a bare :obj:`complex`: :class:`complex`'s native JSON form is a string, which would
otherwise be indistinguishable from a plain :obj:`str` value in :data:`ExternalParamValue`.
"""


_EXTERNAL_PARAM_UNIT_TAGS: Final = dimension_unit_tag_map()
"""Unit key -> dimension tag (``"time"``, ``"voltage"``, ``"frequency"`` or ``"angle"``), read from
the shared unit registry."""

_EXTERNAL_PARAM_REFERENCE_TAGS: Final[dict[type, str]] = {
    VariableRef: "var",
    PulseRef: "pulse_name",
    ExternalRef: "ext",
}
"""Reference type -> the sole key its wire object carries."""

_EXTERNAL_PARAM_PULSE_TAG: Final = "pulse_type"

_EXTERNAL_PARAM_EXPR_TAG: Final = "expr"
"""Tag for an :data:`~.expressions.Expression` member -- named separately from the node key that
resolves the specific node once this outer tag has selected it.
"""


def _external_param_value_tag(value: Any) -> str | None:
    """Return the tag *value* is spelled with, or :obj:`None` to report an unknown tag.

    :param value: Raw input for an :data:`ExternalParamValue`
    """
    if isinstance(value, Mapping):
        if _EXTERNAL_PARAM_PULSE_TAG in value:
            return _EXTERNAL_PARAM_PULSE_TAG
        if expression_tag_of(value) is not None:
            return _EXTERNAL_PARAM_EXPR_TAG
        if len(value) == 1:
            key: str = next(iter(value))
            if key in _EXTERNAL_PARAM_UNIT_TAGS:
                return dimension_tag_of_unit_mapping(value, _EXTERNAL_PARAM_UNIT_TAGS)
            if key in _EXTERNAL_PARAM_REFERENCE_TAGS.values():
                return key
        return None
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, str):
        return "str"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, complex | list | tuple | np.complexfloating):
        return "complex"
    if isinstance(value, np.ndarray) and value.shape == (2,) and issubclass(value.dtype.type, np.integer | np.floating):
        return "complex"
    if isinstance(value, PulseBase):
        return _EXTERNAL_PARAM_PULSE_TAG
    if isinstance(value, ExprBase):
        return _EXTERNAL_PARAM_EXPR_TAG
    for reference, tag in _EXTERNAL_PARAM_REFERENCE_TAGS.items():
        if isinstance(value, reference):
            return tag
    return dimension_tag_of(value)


type ExternalParamValue = Annotated[
    Annotated[Time, Tag("time")]
    | Annotated[Voltage, Tag("voltage")]
    | Annotated[ComplexVoltage, Tag(COMPLEX_VOLTAGE_TAG)]
    | Annotated[Frequency, Tag("frequency")]
    | Annotated[Angle, Tag("angle")]
    | Annotated[VariableRef, Tag("var")]
    | Annotated[PulseRef, Tag("pulse_name")]
    | Annotated[ExternalRef, Tag("ext")]
    | Annotated[PulseType, Tag(_EXTERNAL_PARAM_PULSE_TAG)]
    | Annotated[ScalarExpression, Tag(_EXTERNAL_PARAM_EXPR_TAG)]
    | Annotated[bool, Tag("bool")]
    | Annotated[int, Tag("int")]
    | Annotated[float, Tag("float")]
    | Annotated[complex_from_tuple, Tag("complex")]
    | Annotated[str, Tag("str")],
    Discriminator(_external_param_value_tag),
    branches_overlap(),
]
"""Dimensional, reference, or scalar parameter value for externally defined pulses and blocks.

Lists one type per dimension -- :class:`~.basic_types.Time`, :class:`~.basic_types.Voltage`,
:class:`~.basic_types.ComplexVoltage`, :class:`~.basic_types.Frequency`, :class:`~.basic_types.Angle`
-- rather than per refinement, the same narrowing :data:`~.data_ops.SymbolValue` makes and for the
same reason (issue #10): :class:`~.basic_types.Duration`, :class:`~.basic_types.Amplitude`,
:class:`~.basic_types.Threshold`, :class:`~.basic_types.Magnitude` and :class:`~.basic_types.Phase`
are indistinguishable on the wire from their base dimension. The two voltage dimensions share their
unit keys and are told apart by the shape of the value, exactly as in
:data:`~.data_ops.SymbolValue`.

Every reference here is its own tagged object -- ``{"var": name}``, ``{"pulse_name": name}``,
``{"ext": name}`` -- so each round-trips through JSON as its own type with nothing in this module
to tag it. An expression is tagged the same way, on its own node key, because a variable or an
external constant resolved out of band is already the same obligation an expression tree over them
is one level up.

The expression member is :data:`~.expressions.ScalarExpression`, not
:data:`~.expressions.Expression`: a parameter is one value, so the rank rule applies here exactly as
it does at a :data:`~.expressions.ValueRef` field. This union and ``ValueRef`` are the only two
places that guard it -- the two value sites in the IR that are not the same alias. A sweep reaches
an external program by being indexed (``{"index_op": ...}``) or measured (``{"len_op": ...}``),
both of which are scalars; a bare ``{"sweep": "vg"}`` is rejected.

Unlike :data:`~.data_ops.SymbolValue`, this union keeps a plain :obj:`str` member: a bare string is
now *only* ever a string, since it is opaque data passed to an external program rather than an
authored quantity. It is never coerced to a dimensional type, however unit-suffixed it looks.
"""
type ExternalParamValueLike = (
    TimeLike
    | VoltageLike
    | ComplexVoltageLike
    | FrequencyLike
    | AngleLike
    | VariableRefLike
    | PulseRefLike
    | ExternalRef
    | ExtRefDict
    | PulseType
    | Expression
    | ExternalParamScalarValue
)
"""Acceptable input types for :data:`ExternalParamValue`."""


type PulseParamScalarValue = ExternalParamScalarValue
"""Deprecated alias of :data:`ExternalParamScalarValue`, retained for backwards compatibility.

This widens the previous ``float | int | complex | str`` definition to also accept :obj:`bool`.
"""
type PulseParamValue = ExternalParamValue
"""Deprecated alias of :data:`ExternalParamValue`, retained for backwards compatibility.

This widens the previous pulse-only union to also accept :class:`~.basic_types.Angle`,
:class:`~.basic_types.Voltage`, :class:`~.reference_types.PulseRef`, :data:`PulseType`, and
:obj:`bool`.
"""
type PulseParamValueLike = ExternalParamValueLike
"""Deprecated alias of :data:`ExternalParamValueLike`, retained for backwards compatibility."""

# Deferred: `expressions` imports `SymbolValue` from `data_ops`, and `data_ops` imports `PulseType`
# from this module at its own top -- importing `expressions` at this module's top would recurse
# back through that edge before `PulseType` exists to satisfy it. By the time this runs, `PulseType`
# and `ExternalParamValue` are already defined, so `data_ops`'s import of them (if it is the one
# still waiting on this module) succeeds regardless of which of the three modules went first.
from .expressions import ExprBase, Expression, ScalarExpression, ValueRef, expression_tag_of  # noqa: E402

PulseBase.model_rebuild()
SquarePulse.model_rebuild()
SinePulse.model_rebuild()
ExternalPulse.model_rebuild()
ArbitrarySampledPulse.model_rebuild()
