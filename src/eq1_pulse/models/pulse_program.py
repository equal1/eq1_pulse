"""The pulse program: the top level of the eq1_pulse format.

A :class:`PulseProgram` names the format it follows and its version, lists the configured channels
it uses, and holds its operations. Stored, it is a JSON document::

    {
        "eq1_pulse": "1.0",
        "channels": {"q1_drive": {"direction": "out"}, "q1_readout": {"direction": "inout"}},
        "body": [ ... ]
    }

**Version.** ``eq1_pulse`` is ``"MAJOR.MINOR"``. A consumer refuses a major version it does not
know and a minor version newer than its own; a minor version only adds. The builder writes the
lowest version that covers the features a program uses.

**Channels.** The channel map -- which line and frame stand behind a channel name -- is the
target's configuration, not part of this format; a program only names the configured channels it
uses, each with the direction it needs: ``out``, ``in`` or ``inout``. Validation refuses an
operation naming a channel the program does not declare, and one whose direction the declaration
does not allow (a ``play`` on an ``in`` channel, a ``record`` on an ``out`` one). A declared channel
no operation uses is allowed: an external block may reserve it. A channel given as an external
reference (``{"ext": "q1.drive"}``) is only known once it is resolved, so a consumer checks it
against the declarations then.

**Durations.** Durations keep their units; a consumer puts each on its target's *timing grid*: the
resolution at which operations start (1 ns on Qblox, 4 ns on QUA). That grid is neither the sample
grid a waveform is computed on nor a minimum instruction length.

- With ``"durations": "round"``, the default and left out of the wire form, each duration that
  places something on the timeline -- a wait, a record or trace, a time of flight, a frame change's
  duration -- is rounded on its own to the nearest grid point, a tie away from zero, and the
  consumer reports how far it rounded.
- A played pulse is sampled as written: :math:`T f_s` samples, rounded the same way. It plays
  exactly those samples, padded with zeros to the next grid point, and is never stretched,
  compressed or cut. A shape parameter inside a pulse -- a rise, fall or ramp time, an external
  pulse's time parameters -- is sampled with it, not placed on the grid.
- With ``"durations": "exact"``, a duration off the grid is refused, a pulse whose samples do not
  fill whole grid steps included.
- An operation shorter than the target's minimum instruction length is merged into a neighbour
  where that moves no point in time; otherwise, under ``round`` and outside a strict block, it is
  lengthened and reported, and under ``exact`` or inside a strict block it is refused. Nothing is
  lengthened without a report.
- A duration is checked when it becomes known: a literal by the compiler, a parameter or an
  external constant by the consumer's bind-time check. A run-time duration is rounded the same way
  by code the compiler emits; under ``exact`` the compiler warns that it cannot check one, and
  rounds it.

The setting covers the whole program, strict blocks included. A strict block does not make its
durations exact, but its rounding keeps every coincidence (:class:`~.control_flow.StrictBase`).

**Results.** The rules a store must satisfy in its program -- every loop is an axis unless folded,
one key stored on several paths must agree, no buffered slot left unfilled, every sweep iterated --
are checked here too; see :mod:`~.results`.

**Pulse functions.** An external pulse whose function is registered with its parameters
(:func:`~eq1_pulse.pulse_functions.register_pulse_function`) has its ``params`` checked against
them; see :mod:`eq1_pulse.pulse_functions`.

**Body.** An operation sequence. A bare sequence -- the top level of a 0.x JSON document -- is not a
program and is refused with a message saying to wrap it.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal

from pydantic import BaseModel, Field, RootModel, model_validator

from .base_models import LeanModel, NoExtrasModel
from .channel_ops import ChannelOpBase, ChannelsOpBase, ChannelUse
from .identifier_str import IdentifierStr
from .program_checks import check_control_flow, check_declarations, check_dimensions, check_types
from .reference_types import ChannelRef
from .results import check_results
from .sequence import OpSequence

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = (
    "FORMAT_VERSION",
    "ChannelDecl",
    "ChannelDirection",
    "DurationPolicy",
    "PulseProgram",
    "channel_uses",
    "infer_channel_directions",
)

FORMAT_VERSION: Final = "1.0"
"""The newest format version this package reads and writes."""

_SUPPORTED_MAJOR: Final = 1
_SUPPORTED_MINOR: Final = 0

type FormatVersionStr = Annotated[str, Field(pattern=r"^[0-9]+\.[0-9]+$")]


class ChannelDirection(StrEnum):
    """The direction a program needs a channel to have."""

    Out = "out"
    In = "in"
    InOut = "inout"

    def allows(self, use: ChannelUse) -> bool:
        """Whether a channel declared with this direction allows an operation needing *use*."""
        return self is ChannelDirection.InOut or self.value == use


type ChannelDirectionLike = ChannelDirection | Literal["out", "in", "inout"]


class ChannelDecl(LeanModel):
    """A configured channel the program uses, as ``{"direction": "out"}``.

    An object rather than a bare direction, so that channel additions can add fields to it.
    """

    direction: ChannelDirection
    """The direction the program needs: ``out``, ``in`` or ``inout``."""


def channel_uses(node: Any) -> Iterator[tuple[str, ChannelUse | None]]:
    """Yield every literal channel name *node* reaches, with the direction its operation needs.

    Channels given as external references are not yielded: their names are known only once they
    are resolved.

    :param node: A model, a sequence, or any value nested in one.
    :return: An iterator of ``(channel name, needed direction or None)``.
    """

    def walk(value: Any, use: ChannelUse | None) -> Iterator[tuple[str, ChannelUse | None]]:
        if isinstance(value, ChannelRef):
            yield value.root, use
        elif isinstance(value, RootModel):
            yield from walk(value.root, use)
        elif isinstance(value, BaseModel):
            if isinstance(value, ChannelOpBase | ChannelsOpBase):
                use = type(value)._channel_use_
            for item in value.__dict__.values():
                yield from walk(item, use)
        elif isinstance(value, list | tuple):
            for item in value:
                yield from walk(item, use)
        elif isinstance(value, dict):
            for item in value.values():
                yield from walk(item, use)

    yield from walk(node, None)


def infer_channel_directions(body: Any) -> dict[str, ChannelDirection]:
    """Infer the direction each channel *body* uses needs.

    A channel only played on is ``out``, one only recorded from is ``in``, one used both ways, or
    measured on, is ``inout``. A channel no operation needs a direction of -- only waited on, or only changing its
    frame -- is ``out``.

    :param body: The program, or any part of one.
    :return: The channel declarations, in order of first use.
    """
    uses: dict[str, set[str]] = {}
    for name, use in channel_uses(body):
        found = uses.setdefault(name, set())
        if use == "inout":
            found.update(("out", "in"))
        elif use is not None:
            found.add(use)
    return {
        name: ChannelDirection.InOut
        if found == {"out", "in"}
        else ChannelDirection.In
        if found == {"in"}
        else ChannelDirection.Out
        for name, found in uses.items()
    }


class DurationPolicy(StrEnum):
    """What a consumer does with a duration off its target's time grid."""

    ROUND = "round"
    """Round it to the nearest grid point, a tie away from zero, and report how far it rounded."""
    EXACT = "exact"
    """Refuse it, a played pulse whose samples do not fill whole grid steps included."""


type DurationPolicyLike = DurationPolicy | Literal["round", "exact"]
"""A :class:`DurationPolicy` or its value."""


class PulseProgram(NoExtrasModel):
    """An eq1_pulse pulse program: the format version, the channels it uses, and its body.

    See :mod:`~eq1_pulse.models.pulse_program` for the rules. Build one with
    :func:`~eq1_pulse.builder.build_program`, or validate one from JSON with
    :meth:`~pydantic.BaseModel.model_validate`.
    """

    eq1_pulse: FormatVersionStr = FORMAT_VERSION
    """The format version, ``"MAJOR.MINOR"``."""

    channels: dict[IdentifierStr, ChannelDecl] = Field(default_factory=dict)
    """The configured channels the program uses, by name."""

    durations: DurationPolicy = Field(
        default=DurationPolicy.ROUND, exclude_if=lambda policy: policy == DurationPolicy.ROUND
    )
    """What a consumer does with a duration off its target's grid; ``round`` when not written."""

    body: OpSequence
    """The program's operations."""

    if TYPE_CHECKING:

        def __init__(  # noqa: D107
            self,
            *,
            eq1_pulse: str = FORMAT_VERSION,
            channels: Mapping[str, ChannelDecl | Mapping[str, Any]] | None = None,
            durations: DurationPolicyLike = DurationPolicy.ROUND,
            body: OpSequence | list[Any],
        ) -> None: ...

    @model_validator(mode="before")
    @classmethod
    def _refuse_bare_sequence(cls, data: Any) -> Any:
        if isinstance(data, list | OpSequence):
            raise ValueError(
                "a bare operation sequence is not a program; wrap it as "
                f'{{"eq1_pulse": "{FORMAT_VERSION}", "channels": {{...}}, "body": [...]}}'
            )
        return data

    @model_validator(mode="after")
    def _check(self) -> PulseProgram:
        self.check()
        return self

    def check(self) -> None:
        """Check the version, the channel declarations against the body, and the result rules.

        Run by validation, and by the builder once it has filled in the channels.

        :raises ValueError: If the version is not supported, a channel is undeclared or declared
            without the direction an operation needs, a rule of :mod:`~.program_checks` or
            :mod:`~.results` is broken, or an external pulse's ``params`` don't match its
            registered function (:mod:`eq1_pulse.pulse_functions`).
        """
        major, minor = (int(part) for part in self.eq1_pulse.split("."))
        if major != _SUPPORTED_MAJOR:
            raise ValueError(f"format version {self.eq1_pulse} is not supported: this package reads {FORMAT_VERSION}")
        if minor > _SUPPORTED_MINOR:
            raise ValueError(
                f"format version {self.eq1_pulse} is newer than this package's {FORMAT_VERSION}: update eq1_pulse"
            )

        for name, use in channel_uses(self.body):
            declared = self.channels.get(name)
            if declared is None:
                raise ValueError(f"channel {name!r} is used but not declared in the program's channels")
            if use is not None and not declared.direction.allows(use):
                raise ValueError(
                    f"channel {name!r} is declared {declared.direction.value!r} but an operation needs it {use!r}"
                )

        check_control_flow(self.body)
        check_declarations(self.body)
        check_types(self.body)
        check_dimensions(self.body)
        check_results(self.body)

        # Imported here: the registry samples pulses, so it imports the models this module is part of.
        from ..pulse_functions import check_registered_params

        check_registered_params(self.body)
