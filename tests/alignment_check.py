"""Find measurements that may overlap a pulse on another channel, for lack of an alignment.

Channels run independently until something aligns them, so a program that plays on a drive
channel and then measures on a readout channel measures *while* the pulse plays, unless a
``barrier`` (or another aligning operation) sits between them. The same holds the other way: a play
after a measurement on another channel starts without waiting for it. A loop aligns the channels its
body uses, at the start of every pass and at its end.

:func:`unaligned` walks a sequence and reports both cases. It is a lint for the examples, not a
rule of the format: concurrent operations on different channels are legal. Two measurements on
different channels are not reported (simultaneous readout is the point), and a play inside a branch
on a run-time value is taken to wait for the result it reads, as a compiler delays it.

It reads every body as written, without asking whether an operation can be reached: the body of a
loop with no passes, and what follows a ``break`` or ``continue``, are reported like any other. That
is on purpose: a barrier missing there is still a mistake in an example.
"""

from __future__ import annotations

from collections.abc import Iterable

from eq1_pulse.models import (
    Barrier,
    CompensateDC,
    Measure,
    MeasureTrace,
    Play,
    Record,
    ResetPhase,
    Trace,
)
from eq1_pulse.models.external_block import ExternalBlock
from eq1_pulse.models.pulse_program import channel_uses
from eq1_pulse.models.reference_types import ChannelRef, VariableRef
from eq1_pulse.models.sequence import Conditional, Iteration, OpSequence, Repetition, Strict, Switch, Unrolled, While

_ACQUISITIONS = (Record, Trace, Measure, MeasureTrace)

type _Since = dict[str, frozenset[str]]
"""For each channel, the channels it has been aligned with since its last play (or acquisition)."""


def _names(node: object) -> frozenset[str]:
    return frozenset(name for name, _ in channel_uses(node))


def _reads_a_variable(node: object) -> bool:
    if isinstance(node, VariableRef):
        return True
    if isinstance(node, list | tuple):
        return any(_reads_a_variable(item) for item in node)
    fields = getattr(node, "__dict__", None)
    return fields is not None and any(_reads_a_variable(value) for value in fields.values())


class _Walk:
    def __init__(self, program_channels: frozenset[str]) -> None:
        self.program_channels = program_channels
        self.problems: set[str] = set()

    def align(self, states: tuple[_Since, _Since], names: Iterable[str]) -> None:
        names = frozenset(names)
        for since in states:
            for channel in names & since.keys():
                since[channel] = since[channel] | names

    def sequence(self, seq: OpSequence, played: _Since, acquired: _Since) -> tuple[_Since, _Since]:
        for item in seq.root:
            played, acquired = self.item(item, played, acquired)
        return played, acquired

    def loop(self, passes: list[OpSequence], played: _Since, acquired: _Since) -> tuple[_Since, _Since]:
        channels = _names(passes)
        for body in passes:
            self.align((played, acquired), channels)
            played, acquired = self.sequence(body, played, acquired)
        self.align((played, acquired), channels)
        return played, acquired

    def branches(self, bodies: list[OpSequence], played: _Since, acquired: _Since) -> tuple[_Since, _Since]:
        ends = [self.sequence(body, dict(played), dict(acquired)) for body in bodies]
        return _merge([end[0] for end in ends]), _merge([end[1] for end in ends])

    def item(self, item: object, played: _Since, acquired: _Since) -> tuple[_Since, _Since]:
        if isinstance(item, _ACQUISITIONS) and isinstance(item.channel, ChannelRef):
            here = item.channel.root
            for other, since in played.items():
                if other != here and here not in since:
                    self.problems.add(f"{item.op_type} on {here!r} after a play on {other!r}, with no barrier between")
            acquired[here] = frozenset({here})
        elif isinstance(item, Play) and isinstance(item.channel, ChannelRef):
            here = item.channel.root
            for other, since in acquired.items():
                if other != here and here not in since:
                    self.problems.add(f"play on {here!r} after a measurement on {other!r}, with no barrier between")
            played[here] = frozenset({here})
        elif isinstance(item, Barrier | ExternalBlock) or (isinstance(item, CompensateDC) and item.duration != "reset"):
            self.align((played, acquired), _names(item))  # a dc_comp "reset" plays nothing and aligns nothing
        elif isinstance(item, OpSequence):  # a sub_sequence() or @nested_sequence block, inline
            played, acquired = self.sequence(item, played, acquired)
        elif isinstance(item, ResetPhase):
            self.align((played, acquired), _names(item) or self.program_channels)
        elif isinstance(item, Strict):
            self.align((played, acquired), _names(item.body))
            played, acquired = self.sequence(item.body, played, acquired)
        elif isinstance(item, Repetition | Iteration | While):
            if isinstance(item, While) and _reads_a_variable(item.cond):
                acquired = {}
            played, acquired = self.loop([item.body, item.body], played, acquired)
        elif isinstance(item, Conditional):
            if _reads_a_variable(item.cond):
                acquired = {}
            played, acquired = self.branches([item.body, item.else_ or OpSequence([])], played, acquired)
        elif isinstance(item, Switch):
            if _reads_a_variable(item.value):
                acquired = {}
            bodies = [case.body for case in item.cases] + [item.default or OpSequence([])]
            played, acquired = self.branches(bodies, played, acquired)
        elif isinstance(item, Unrolled):
            played, acquired = self.loop(item.bodies, played, acquired)
        return played, acquired


def _merge(ends: list[_Since]) -> _Since:
    merged: _Since = {}
    for channel in {channel for end in ends for channel in end}:
        merged[channel] = frozenset.intersection(*(end[channel] for end in ends if channel in end))
    return merged


def unaligned(seq: OpSequence) -> list[str]:
    """Report every measurement after a play, and play after a measurement, on another channel with no alignment."""
    walk = _Walk(_names(seq))
    walk.sequence(seq, {}, {})
    return sorted(walk.problems)
