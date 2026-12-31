"""The pulse-function registry: what an ``external_pulse``'s ``function`` names, and how to sample it.

An :class:`~eq1_pulse.models.pulse_types.ExternalPulse` names a function and passes it ``params``. A
function returns a normalised envelope, real or I/Q, computed from the parameters, the pulse's
duration and the sample period a consumer asks for. Every sample's magnitude (an I/Q sample's
complex magnitude) is at most 1; the play's ``amplitude``, the reference amplitude, usually the
peak, scales it. One rule holds for every consumer: a magnitude that rounds past 1 by at most
``1e-9`` is clipped to exactly 1 (:func:`clip_to_unit`), and one further past 1 is refused.

A consumer that applies the amplitude itself -- as a gain known only at run time, or rescaled to
each output's full scale -- samples a copy of the pulse with an amplitude of 1 V:
``sample(pulse.model_copy(update={"amplitude": Amplitude("1V")}), period)`` gives the normalised
envelope.

Registration is in-process and optional:

- A function registered with ``params`` has the parameters of every program checked against
  them when the program is validated: an unknown name, a missing required one, or a value of the
  wrong dimension is refused.
- A function registered with ``sample`` can be sampled. Some targets map a function to an operation
  of their own and never sample it, so ``sample`` is optional; :func:`sample` refuses a function
  registered without one.
- A name not registered is accepted, for the target to resolve.

Discovery of functions from installed packages (entry points) comes with the extension mechanism,
in 1.1.

:func:`sample` also samples a :class:`~eq1_pulse.models.pulse_types.SinePulse`, the reference for
its formula, and a :class:`~eq1_pulse.models.pulse_types.SquarePulse` or
:class:`~eq1_pulse.models.pulse_types.StepPulse`, the reference for their ramps, and resamples an
:class:`~eq1_pulse.models.pulse_types.ArbitrarySampledPulse` onto the sample period: see
:func:`sample` for the conventions.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from pydantic import BaseModel, RootModel

from .models.arithmetic import round_half_away
from .models.basic_types import Angle, ComplexVoltage, Frequency, Time, Voltage
from .models.pulse_types import (
    AnalogPulseBase,
    ArbitrarySampledPulse,
    ExternalPulse,
    SinePulse,
    SquarePulse,
    StepPulse,
)
from .models.reference_types import PulseRef

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = (
    "ParamDimension",
    "ParamSpec",
    "PulseFunction",
    "SampleFunction",
    "check_registered_params",
    "clip_to_unit",
    "get_pulse_function",
    "register_pulse_function",
    "sample",
    "sample_count",
    "unregister_pulse_function",
)

type ParamDimension = Literal["time", "frequency", "voltage", "angle", "none", "str", "pulse"]
"""A parameter's kind: a quantity's dimension; ``none`` for a plain number (``bool``, ``int``,
``float``, ``complex``); ``str`` for a string, which is never read as a quantity (``"5ns"`` is a
string, ``{"ns": 5}`` a time); or ``pulse`` for a pulse or a reference to one."""

type SampleFunction = Callable[[Mapping[str, Any], float, float], Any]
"""``fn(params, duration_s, sample_period_s)``: the normalised envelope, one sample per period.

It returns :func:`sample_count` samples, at ``t = k * sample_period_s``.

The parameters reach it in SI units: a time in seconds, a frequency in hertz, a voltage in volts
(complex for a complex voltage), an angle in radians; a number, a string or a pulse as written. It
returns a 1-D array of real or complex samples, each of magnitude at most 1.
"""

_MAGNITUDE_TOLERANCE = 1e-9
"""How far past 1 a sample's magnitude may round before :func:`sample` refuses it; within it, the
sample is clipped to 1."""


@dataclass(frozen=True)
class ParamSpec:
    """What a registered function accepts for one parameter."""

    dimension: ParamDimension | None = None
    """The value's dimension; :obj:`None` accepts any value."""
    required: bool = True
    """Whether every pulse naming the function must give the parameter."""


@dataclass(frozen=True)
class PulseFunction:
    """A registered pulse function."""

    name: str
    """The name an ``external_pulse`` gives as its ``function``."""
    params: Mapping[str, ParamSpec] | None
    """The parameters it accepts, by name; :obj:`None` leaves a pulse's ``params`` unchecked."""
    sampler: SampleFunction | None
    """What computes its envelope; :obj:`None` for a function a target maps to an operation of its own."""
    iq: bool
    """Whether its envelope is I/Q (complex) rather than real."""


_REGISTRY: dict[str, PulseFunction] = {}


def register_pulse_function(
    name: str,
    *,
    params: Mapping[str, ParamSpec | ParamDimension | None] | None = None,
    sample: SampleFunction | None = None,
    iq: bool = False,
    replace: bool = False,
) -> PulseFunction:
    """Register a pulse function under *name*.

    :param name: The name an ``external_pulse`` gives as its ``function``, e.g. ``"mylib.drag"``
    :param params: The parameters it accepts, by name: a :class:`ParamSpec`, or just a dimension
        (``None`` for any value), which makes the parameter required. Without it a pulse's
        ``params`` are not checked
    :param sample: What computes its envelope; see :data:`SampleFunction`. Without it the function
        is known but cannot be sampled
    :param iq: Whether its envelope is I/Q (complex)
    :param replace: Replace a function already registered under *name* instead of refusing
    :return: The registered function
    :raises ValueError: If *name* is already registered and *replace* is not set
    """
    if name in _REGISTRY and not replace:
        raise ValueError(f"pulse function {name!r} is already registered; pass replace=True to replace it")
    specs = (
        None
        if params is None
        else {key: spec if isinstance(spec, ParamSpec) else ParamSpec(dimension=spec) for key, spec in params.items()}
    )
    function = PulseFunction(name=name, params=specs, sampler=sample, iq=iq)
    _REGISTRY[name] = function
    return function


def unregister_pulse_function(name: str) -> None:
    """Remove the function registered under *name*, if any.

    :param name: The function's name
    """
    _REGISTRY.pop(name, None)


def get_pulse_function(name: str) -> PulseFunction | None:
    """Return the function registered under *name*.

    :param name: The function's name
    :return: The function, or :obj:`None` if none is registered under that name
    """
    return _REGISTRY.get(name)


def _dimension_of(value: Any) -> ParamDimension | None:
    """The dimension of a parameter value, or :obj:`None` where it is not known before the run."""
    if isinstance(value, Time):
        return "time"
    if isinstance(value, Frequency):
        return "frequency"
    if isinstance(value, Voltage | ComplexVoltage):
        return "voltage"
    if isinstance(value, Angle):
        return "angle"
    if isinstance(value, bool | int | float | complex):
        return "none"
    if isinstance(value, str):
        return "str"
    if isinstance(value, PulseRef) or (isinstance(value, BaseModel) and _is_pulse(value)):
        return "pulse"
    return None


def _external_pulses(node: Any) -> Iterator[ExternalPulse]:
    if isinstance(node, ExternalPulse):
        yield node
    if isinstance(node, RootModel):
        yield from _external_pulses(node.root)
    elif isinstance(node, BaseModel):
        for value in node.__dict__.values():
            yield from _external_pulses(value)
    elif isinstance(node, list | tuple):
        for item in node:
            yield from _external_pulses(item)
    elif isinstance(node, dict):
        for item in node.values():
            yield from _external_pulses(item)


def check_params(pulse: ExternalPulse) -> None:
    """Check *pulse*'s ``params`` against its function's registered parameters, if it has any.

    A value whose dimension is known only at run time -- a reference or an expression -- is not
    checked here.

    :param pulse: The pulse
    :raises ValueError: Naming the function and the parameter, for an unknown parameter, a missing
        required one, or a value of the wrong dimension
    """
    function = _REGISTRY.get(str(pulse.function))
    if function is None or function.params is None:
        return
    given = pulse.params or {}
    for key in given:
        if key not in function.params:
            known = ", ".join(sorted(function.params)) or "none"
            raise ValueError(f"external pulse {function.name!r}: unknown parameter {key!r} (it takes {known})")
    for key, spec in function.params.items():
        if key not in given:
            if spec.required:
                raise ValueError(f"external pulse {function.name!r}: parameter {key!r} is required")
            continue
        found = _dimension_of(given[key])
        if spec.dimension is not None and found is not None and found != spec.dimension:
            raise ValueError(
                f"external pulse {function.name!r}: parameter {key!r} is a {found}, not a {spec.dimension}"
            )


def check_registered_params(body: Any) -> None:
    """Check every external pulse in *body* against its registered function; see :func:`check_params`.

    :param body: A program, or any part of one
    :raises ValueError: At the first parameter refused
    """
    for pulse in _external_pulses(body):
        check_params(pulse)


def _si(value: Any, where: str) -> Any:
    """A parameter or field value in SI units, as a sampler receives it."""
    if isinstance(value, Time):
        return value.s
    if isinstance(value, Frequency):
        return value.Hz
    if isinstance(value, Voltage | ComplexVoltage):
        return value.V
    if isinstance(value, Angle):
        return value.rad
    if isinstance(value, bool | int | float | complex | str | PulseRef) or (
        isinstance(value, BaseModel) and _is_pulse(value)
    ):
        return value
    raise ValueError(f"{where} is {value!r}, known only once bound: bind the program's values before sampling")


def _is_pulse(value: BaseModel) -> bool:
    return hasattr(value, "pulse_type")


def sample_count(duration_s: float, sample_period_s: float) -> int:
    """The number of samples a pulse of *duration_s* has at *sample_period_s*: the one a sampler returns.

    Rounded to the nearest, a tie away from zero -- not truncated, since :func:`int` of a product
    that should be whole loses a sample to floating point, and not Python's :func:`round`, which
    sends a tie to the even neighbour.

    :param duration_s: The pulse's duration, in seconds
    :param sample_period_s: The sample period, in seconds
    :return: The number of samples
    """
    return round_half_away(duration_s / sample_period_s)


def _sine(pulse: SinePulse, duration_s: float, sample_period_s: float) -> NDArray[np.complex128]:
    f0 = _si(pulse.frequency, "the sine pulse's frequency")
    f1 = f0 if pulse.to_frequency is None else _si(pulse.to_frequency, "the sine pulse's to_frequency")
    nyquist = 0.5 / sample_period_s
    for f in (f0, f1):
        if abs(f) > nyquist:
            raise ValueError(f"sine pulse: {f} Hz is beyond half the sample rate, {nyquist} Hz")
    t = np.arange(sample_count(duration_s, sample_period_s)) * sample_period_s
    rate = (f1 - f0) / duration_s if duration_s else 0.0
    phase = 2 * np.pi * (rate * t / 2 + f0) * t
    return np.asarray(np.exp(1j * phase), dtype=np.complex128)


def _ramp(value: Any, distance_s: NDArray[np.floating[Any]], where: str) -> NDArray[np.floating[Any]]:
    """A linear ramp from 0 to 1 over the time *value*, *distance_s* from its start; 1 without a ramp."""
    ramp_s = 0.0 if value is None else _si(value, where)
    if not ramp_s:
        return np.ones_like(distance_s)
    return np.clip(distance_s / ramp_s, 0.0, 1.0)


def _level(pulse: SquarePulse | StepPulse, duration_s: float, sample_period_s: float) -> NDArray[np.floating[Any]]:
    """The envelope of a square or step pulse, read in the middle of each sample's interval."""
    middle = (np.arange(sample_count(duration_s, sample_period_s)) + 0.5) * sample_period_s
    if isinstance(pulse, StepPulse):
        return _ramp(pulse.ramp_time, middle, "the step pulse's ramp_time")
    rise = _ramp(pulse.rise_time, middle, "the square pulse's rise_time")
    fall = _ramp(pulse.fall_time, duration_s - middle, "the square pulse's fall_time")
    return np.asarray(np.minimum(rise, fall))


_INTERPOLATIONS = ("linear", "nearest", "previous", "cubic")
"""The ``interpolation`` values :func:`sample` knows; :obj:`None` is ``linear``."""


def _natural_cubic(x: NDArray[np.floating[Any]], y: NDArray[Any], at: NDArray[np.floating[Any]]) -> NDArray[Any]:
    """A natural cubic spline through (*x*, *y*), evaluated at *at*, which lies within ``x[0] .. x[-1]``."""
    n = len(x)
    h = np.diff(x)
    slopes = np.diff(y) / h
    # Second derivatives, zero at both ends: a tridiagonal system, solved by the Thomas algorithm.
    m = np.zeros(n, dtype=y.dtype)
    if n > 2:
        diag = 2 * (h[:-1] + h[1:])
        rhs = 6 * (slopes[1:] - slopes[:-1])
        for i in range(1, n - 2):
            w = h[i] / diag[i - 1]
            diag[i] -= w * h[i]
            rhs[i] -= w * rhs[i - 1]
        inner = np.zeros(n - 2, dtype=y.dtype)
        inner[-1] = rhs[-1] / diag[-1]
        for i in range(n - 4, -1, -1):
            inner[i] = (rhs[i] - h[i + 1] * inner[i + 1]) / diag[i]
        m[1:-1] = inner
    k = np.clip(np.searchsorted(x, at, side="right") - 1, 0, n - 2)
    left, right, width = at - x[k], x[k + 1] - at, h[k]
    return np.asarray(
        m[k] * right**3 / (6 * width)
        + m[k + 1] * left**3 / (6 * width)
        + (y[k] / width - m[k] * width / 6) * right
        + (y[k + 1] / width - m[k + 1] * width / 6) * left
    )


def _resample(pulse: ArbitrarySampledPulse, duration_s: float, sample_period_s: float) -> NDArray[Any]:
    values = pulse.samples
    if not isinstance(values, np.ndarray):
        raise ValueError(
            f"the arbitrary pulse's samples are {values!r}, known only once bound: bind them before sampling"
        )
    method = pulse.interpolation or "linear"
    if method not in _INTERPOLATIONS:
        raise ValueError(f"interpolation {method!r} is not one sample() knows: {', '.join(_INTERPOLATIONS)}")
    n = len(values)
    if pulse.time_points is None:
        source = np.arange(n) * (duration_s / n)
    else:
        points = np.asarray(pulse.time_points, dtype=float)
        if len(points) != n:
            raise ValueError(f"the arbitrary pulse has {n} samples but {len(points)} time points")
        if np.any(np.diff(points) <= 0) or points[0] < 0 or points[-1] > 1:
            raise ValueError("an arbitrary pulse's time points increase strictly, within 0 to 1")
        source = points * duration_s
    at = np.clip(np.arange(sample_count(duration_s, sample_period_s)) * sample_period_s, source[0], source[-1])
    if n == 1 or method == "previous":
        return np.asarray(values[np.clip(np.searchsorted(source, at, side="right") - 1, 0, n - 1)])
    if method == "nearest":
        right = np.clip(np.searchsorted(source, at), 1, n - 1)
        nearer_left = (at - source[right - 1]) <= (source[right] - at)
        return np.asarray(values[np.where(nearer_left, right - 1, right)])
    if method == "cubic" and n > 2:
        return np.asarray(_natural_cubic(source, values, at))
    if np.iscomplexobj(values):
        return np.asarray(np.interp(at, source, values.real) + 1j * np.interp(at, source, values.imag))
    return np.asarray(np.interp(at, source, values))


def sample(
    pulse: ExternalPulse | SinePulse | ArbitrarySampledPulse | SquarePulse | StepPulse,
    sample_period: Time | str | float,
) -> NDArray[Any]:
    """Sample *pulse*, scaled by its amplitude, at *sample_period*.

    An external pulse's envelope comes from its registered function, which must have a sampler; a
    sine pulse's from its formula (:class:`~eq1_pulse.models.pulse_types.SinePulse`). Either way
    there are ``duration / sample_period`` samples, rounded to the nearest whole number, a tie away
    from zero, at ``t = k * sample_period``.

    An arbitrary pulse is resampled onto that grid. Its samples sit at ``i * duration / n`` for
    ``n`` samples -- so ``n`` samples, one per period, pass through unchanged -- or, with
    ``time_points`` (normalised, increasing, within 0 to 1), at ``time_point * duration``. Between
    them its ``interpolation`` applies: ``linear`` (the default), ``nearest``, ``previous`` (each
    sample held until the next) or ``cubic`` (a natural cubic spline). Past the last sample, the
    last value is held.

    A square or step pulse has as many samples as a sine, each the pulse's value in the middle of its
    interval, ``t = (k + 1/2) * sample_period``, or just before the pulse's end where that is exactly
    the end. A ramp of ``n`` whole samples is therefore
    ``(i + 1/2) / n`` of the way at its sample ``i``, and its area exactly half of its time times its
    height. A step is sampled as from a level of 0. On a channel holding ``L``, a step to ``A`` plays
    ``L + (A - L) * s``, with ``s`` its normalised envelope.

    :param pulse: The pulse; its duration, amplitude and parameters must be literal values
    :param sample_period: The sample period: a :class:`~eq1_pulse.models.basic_types.Time`, a string
        such as ``"1ns"``, or seconds
    An envelope sample whose magnitude rounds past 1 by at most ``1e-9`` is clipped to 1
    (:func:`clip_to_unit`) before the amplitude scales it. For the normalised envelope, sample a copy
    of the pulse with an amplitude of 1 V.

    :return: The samples in volts: real for a real envelope and a real amplitude, complex otherwise
    :raises ValueError: If the function is not registered or has no sampler, a value is not literal,
        an envelope sample is not finite or its magnitude is beyond ``1 + 1e-9``, or the envelope has
        the wrong length
    :raises TypeError: For a pulse of another type
    """
    period_s = sample_period if isinstance(sample_period, float | int) else Time(sample_period).s  # type: ignore[arg-type]
    if period_s <= 0:
        raise ValueError(f"sample period {sample_period!r} is not positive")
    if not isinstance(pulse, AnalogPulseBase):
        raise TypeError(f"sample() takes a pulse with an amplitude, not {type(pulse).__name__}")
    duration_s = _si(pulse.duration, "the pulse's duration")
    amplitude = _si(pulse.amplitude, "the pulse's amplitude")

    if isinstance(pulse, SinePulse):
        envelope: NDArray[Any] = _sine(pulse, duration_s, period_s)
    elif isinstance(pulse, ArbitrarySampledPulse):
        envelope = _resample(pulse, duration_s, period_s)
    elif isinstance(pulse, SquarePulse | StepPulse):
        envelope = _level(pulse, duration_s, period_s)
    elif isinstance(pulse, ExternalPulse):
        function = _REGISTRY.get(str(pulse.function))
        if function is None:
            raise ValueError(f"external pulse {str(pulse.function)!r} is not a registered pulse function")
        if function.sampler is None:
            raise ValueError(f"pulse function {function.name!r} is registered without a sampler")
        check_params(pulse)
        params = {key: _si(value, f"parameter {key!r}") for key, value in (pulse.params or {}).items()}
        envelope = np.asarray(function.sampler(params, duration_s, period_s))
        expected = sample_count(duration_s, period_s)
        if envelope.shape != (expected,):
            raise ValueError(
                f"pulse function {function.name!r} returned shape {envelope.shape}, not ({expected},): "
                "one sample per period"
            )
        if not function.iq and np.iscomplexobj(envelope) and np.any(np.imag(envelope)):
            raise ValueError(f"pulse function {function.name!r} is registered real but returned complex samples")
    else:
        raise TypeError(f"sample() doesn't know how to sample {type(pulse).__name__}")

    if not np.all(np.isfinite(envelope)):
        raise ValueError("the envelope has a sample that is not a finite number (NaN or infinite)")
    if envelope.size and np.max(np.abs(envelope)) > 1 + _MAGNITUDE_TOLERANCE:
        raise ValueError(f"the envelope's largest magnitude is {np.max(np.abs(envelope))}, beyond 1")
    return np.asarray(amplitude * clip_to_unit(envelope))


def clip_to_unit(samples: NDArray[Any]) -> NDArray[Any]:
    """Clip every sample whose magnitude is past 1 to magnitude 1, keeping its sign or phase.

    The rule every consumer shares: a normalised sample may round past 1 by at most ``1e-9``, and is
    then clipped to exactly 1 (a real sample to ``±1``, a complex one to magnitude 1 at its own
    phase, never above it); one further past 1 is refused, by :func:`sample` here. A full-scale
    complex sinusoid, for one, lands a rounding step past 1 at some samples.

    :param samples: Real or complex samples, each of magnitude at most ``1 + 1e-9``
    :return: The samples, none of magnitude above 1
    """
    samples = np.asarray(samples)
    magnitude = np.abs(samples)
    over = magnitude > 1
    if not np.any(over):
        return samples
    clipped = samples.copy()
    if np.iscomplexobj(samples):
        unit = samples[over] / magnitude[over]
        # Dividing by the magnitude can itself land a rounding step past 1: step back below it.
        unit = np.where(np.abs(unit) > 1, unit * np.nextafter(1.0, 0.0), unit)
        clipped[over] = unit
    else:
        clipped[over] = np.sign(samples[over])
    return clipped
