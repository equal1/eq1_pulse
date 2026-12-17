"""The pulse-function registry: what an ``external_pulse``'s ``function`` names, and how to sample it.

An :class:`~eq1_pulse.models.pulse_types.ExternalPulse` names a function and passes it ``params``. A
function returns a normalised envelope, real or I/Q, computed from the parameters, the pulse's
duration and the sample period a consumer asks for. Every sample's magnitude (an I/Q sample's
complex magnitude) is at most 1, and :func:`sample` refuses one beyond it; the play's ``amplitude``,
the reference amplitude, usually the peak, scales it.

Registration is in-process and optional:

- A function registered with ``params`` has the parameters of every document checked against
  them when the document is validated: an unknown name, a missing required one, or a value of the
  wrong dimension is refused.
- A function registered with ``sample`` can be sampled. Some targets map a function to an operation
  of their own and never sample it, so ``sample`` is optional; :func:`sample` refuses a function
  registered without one.
- A name not registered is accepted, for the target to resolve.

Discovery of functions from installed packages (entry points) comes with the extension mechanism,
in 1.1.

:func:`sample` also samples a :class:`~eq1_pulse.models.pulse_types.SinePulse`, the reference for
its formula.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from pydantic import BaseModel, RootModel

from .models.basic_types import Angle, ComplexVoltage, Frequency, Time, Voltage
from .models.pulse_types import ExternalPulse, SinePulse
from .models.reference_types import PulseRef

if TYPE_CHECKING:
    from numpy.typing import NDArray

__all__ = (
    "ParamDimension",
    "ParamSpec",
    "PulseFunction",
    "SampleFunction",
    "check_registered_params",
    "get_pulse_function",
    "register_pulse_function",
    "sample",
    "unregister_pulse_function",
)

type ParamDimension = Literal["time", "frequency", "voltage", "angle", "none", "str", "pulse"]
"""A parameter's kind: a quantity's dimension; ``none`` for a plain number (``bool``, ``int``,
``float``, ``complex``); ``str`` for a string, which is never read as a quantity (``"5ns"`` is a
string, ``{"ns": 5}`` a time); or ``pulse`` for a pulse or a reference to one."""

type SampleFunction = Callable[[Mapping[str, Any], float, float], Any]
"""``fn(params, duration_s, sample_period_s)``: the normalised envelope, one sample per period.

The parameters reach it in SI units: a time in seconds, a frequency in hertz, a voltage in volts
(complex for a complex voltage), an angle in radians; a number, a string or a pulse as written. It
returns a 1-D array of real or complex samples, each of magnitude at most 1.
"""

_MAGNITUDE_TOLERANCE = 1e-9
"""How far past 1 a sample's magnitude may round before :func:`sample` refuses it."""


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
    raise ValueError(f"{where} is {value!r}, known only once bound: bind the document's values before sampling")


def _is_pulse(value: BaseModel) -> bool:
    return hasattr(value, "pulse_type")


def _sample_count(duration_s: float, sample_period_s: float) -> int:
    # Rounded, not truncated: int() of a product that should be whole loses a sample to rounding.
    return round(duration_s / sample_period_s)


def _sine(pulse: SinePulse, duration_s: float, sample_period_s: float) -> NDArray[np.complex128]:
    f0 = _si(pulse.frequency, "the sine pulse's frequency")
    f1 = f0 if pulse.to_frequency is None else _si(pulse.to_frequency, "the sine pulse's to_frequency")
    nyquist = 0.5 / sample_period_s
    for f in (f0, f1):
        if abs(f) > nyquist:
            raise ValueError(f"sine pulse: {f} Hz is beyond half the sample rate, {nyquist} Hz")
    t = np.arange(_sample_count(duration_s, sample_period_s)) * sample_period_s
    rate = (f1 - f0) / duration_s if duration_s else 0.0
    phase = 2 * np.pi * (rate * t / 2 + f0) * t
    return np.asarray(np.exp(1j * phase), dtype=np.complex128)


def sample(pulse: ExternalPulse | SinePulse, sample_period: Time | str | float) -> NDArray[Any]:
    """Sample *pulse*, scaled by its amplitude, at *sample_period*.

    An external pulse's envelope comes from its registered function, which must have a sampler; a
    sine pulse's from its formula (:class:`~eq1_pulse.models.pulse_types.SinePulse`). Either way
    there are ``round(duration / sample_period)`` samples, at ``t = k * sample_period``.

    :param pulse: The pulse; its duration, amplitude and parameters must be literal values
    :param sample_period: The sample period: a :class:`~eq1_pulse.models.basic_types.Time`, a string
        such as ``"1ns"``, or seconds
    :return: The samples in volts: real for a real envelope and a real amplitude, complex otherwise
    :raises ValueError: If the function is not registered or has no sampler, a value is not literal,
        an envelope sample's magnitude is beyond 1, or the envelope has the wrong length
    :raises TypeError: For a pulse of another type
    """
    period_s = sample_period if isinstance(sample_period, float | int) else Time(sample_period).s  # type: ignore[arg-type]
    if period_s <= 0:
        raise ValueError(f"sample period {sample_period!r} is not positive")
    duration_s = _si(pulse.duration, "the pulse's duration")
    amplitude = _si(pulse.amplitude, "the pulse's amplitude")

    if isinstance(pulse, SinePulse):
        envelope: NDArray[Any] = _sine(pulse, duration_s, period_s)
    elif isinstance(pulse, ExternalPulse):
        function = _REGISTRY.get(str(pulse.function))
        if function is None:
            raise ValueError(f"external pulse {str(pulse.function)!r} is not a registered pulse function")
        if function.sampler is None:
            raise ValueError(f"pulse function {function.name!r} is registered without a sampler")
        check_params(pulse)
        params = {key: _si(value, f"parameter {key!r}") for key, value in (pulse.params or {}).items()}
        envelope = np.asarray(function.sampler(params, duration_s, period_s))
        expected = _sample_count(duration_s, period_s)
        if envelope.shape != (expected,):
            raise ValueError(
                f"pulse function {function.name!r} returned shape {envelope.shape}, not ({expected},): "
                "one sample per period"
            )
        if not function.iq and np.iscomplexobj(envelope) and np.any(np.imag(envelope)):
            raise ValueError(f"pulse function {function.name!r} is registered real but returned complex samples")
    else:
        raise TypeError(f"sample() takes an external pulse or a sine pulse, not {type(pulse).__name__}")

    if envelope.size and np.max(np.abs(envelope)) > 1 + _MAGNITUDE_TOLERANCE:
        raise ValueError(f"the envelope's largest magnitude is {np.max(np.abs(envelope))}, beyond 1")
    return np.asarray(amplitude * envelope)
