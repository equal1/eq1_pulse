"""Core builder functions for constructing pulse sequences.

This module provides global functions for creating pulse programs with:

- Context managers for sequences, iterations, and conditionals
- Function calls for operations like playing pulses, recording, and barriers
- Shorthand functions for common pulse types
- Measure functions for simultaneous play + record operations

For the unused, experimental schedule API (explicit timing with reference points),
see :mod:`eq1_pulse.builder.experimental`.

Examples

.. code-block:: python

    from eq1_pulse.builder import *

    # Building a sequence
    with build_sequence() as seq:
        play("ch1", square_pulse(duration="10us", amplitude="100mV"))
        wait("ch1", duration="5us")
        play("ch1", sine_pulse(duration="20us", amplitude="50mV", frequency="50MHz"))

    # Using control flow
    with build_sequence() as seq:
        with repeat(10, var="shot"):
            play("qubit", square_pulse(duration="50ns", amplitude="100mV"))
            measure("qubit", result_var="readout", duration="1us", amplitude="50mV",
                    integration=full_integration())

        var_decl("f", "int", unit="MHz")
        with for_("f", range(5100, 5200, 10)):  # absolute frequencies, 5.10 to 5.19 GHz
            set_frequency("qubit", var("f"))
            play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal, cast, overload

from ..models.basic_types import Range
from ..models.channel_ops import (
    Barrier,
    CompensateDC,
    DemodIntegration,
    FullIntegration,
    Measure,
    MeasureTrace,
    Play,
    Record,
    ResetPhase,
    SetFrequency,
    SetPhase,
    ShiftFrequency,
    ShiftPhase,
    Trace,
    TraceDType,
    TraceModeLike,
    TraceUnit,
    Wait,
    WaitForTrigger,
)
from ..models.control_flow import Break, Continue
from ..models.data_ops import (
    Assign,
    Discriminate,
    ExternalDecl,
    ParameterDecl,
    PulseDecl,
    Store,
    StoreMode,
    StoreModeLiteral,
    ValueLimits,
    VariableDecl,
)
from ..models.expressions import ExprBase
from ..models.external_block import ExternalBlock
from ..models.pulse_program import (
    FORMAT_VERSION,
    ChannelDecl,
    ChannelDirection,
    DurationPolicy,
    PulseProgram,
    infer_channel_directions,
)
from ..models.pulse_types import PulseType
from ..models.reference_types import ChannelRef, ExternalRef, PulseRef, VariableRef
from ..models.sequence import (
    Conditional,
    Iteration,
    OpSequence,
    Repetition,
    Strict,
    Switch,
    SwitchCase,
    Unrolled,
    While,
)
from ._coerce import (
    as_channel_ref,
    as_duration,
    as_frequency,
    as_magnitude,
    as_phase,
    as_pulse_ref,
    as_symbol_value,
    as_threshold,
)
from ._expressions import Expr
from ._expressions import call_expr_ as call_expr_
from ._expressions import expr as expr
from ._expressions import len_ as len_
from ._factories import _coerce_or_ref as _coerce_or_ref
from ._factories import _validate_explicit_variable_ref as _validate_explicit_variable_ref
from ._factories import (
    _validate_iteration_item,
    _validate_variable_ref,
    arbitrary_pulse,
    channel,
    demod_integration,
    ext,
    external_pulse,
    full_integration,
    phase,
    pulse_ref,
    sine_pulse,
    square_pulse,
    step_pulse,
    trigger_pulse,
    var,
)
from ._factories import _validate_or_pass_through as _validate_or_pass_through
from ._factories import indices as indices
from ._state import (
    SwitchFrame,
    _add_to_sequence,
    _current_context,
    _in_schedule,
    _in_sequence,
    _not_a_sequence_context,
    _pop_context,
    _push_context,
    _register_external,
    _register_pulse,
    _register_variable,
)
from ._state import _get_state as _get_state
from ._sweeps import _check_zipped_lock_step
from ._sweeps import sweep as sweep
from ._sweeps import sweep_decl as sweep_decl
from ._sweeps import sweep_group as sweep_group

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from ..models.basic_types import AmplitudeLike, DurationLike, FrequencyLike, MagnitudeLike, PhaseLike, ThresholdLike
    from ..models.control_flow import LoopOrderLike
    from ..models.data_ops import ComparisonModeLike, ComplexToRealProjectionModeLike, SymbolValueLike
    from ..models.pulse_program import ChannelDirectionLike, DurationPolicyLike
    from ..models.reference_types import ChannelRefLike, PulseRefLike, SymbolRefLike, VariableRefLike
    from ._expressions import ExprLike
    from ._factories import IterableLike

__all__ = (
    "arbitrary_pulse",
    "assign",
    "barrier",
    "break_",
    "build_program",
    "build_sequence",
    "call_expr_",
    "case_",
    "channel",
    "compensate_dc",
    "continue_",
    "default_",
    "demod_integration",
    "discriminate",
    "elif_",
    "else_",
    "expr",
    "ext",
    "extern_decl",
    "external_block",
    "external_pulse",
    "for_",
    "full_integration",
    "if_",
    "indices",
    "len_",
    "measure",
    "measure_trace",
    "nested_sequence",
    "param_decl",
    "phase",
    "play",
    "pulse_ref",
    "record",
    "repeat",
    "reset_phase",
    "set_frequency",
    "set_phase",
    "shift_frequency",
    "shift_phase",
    "sine_pulse",
    "square_pulse",
    "step_pulse",
    "store",
    "strict",
    "sub_sequence",
    "sweep",
    "sweep_decl",
    "sweep_group",
    "switch_",
    "trace",
    "trigger_pulse",
    "unrolled",
    "var",
    "var_decl",
    "wait",
    "wait_for_trigger",
    "while_",
)


# ============================================================================
# Context managers
# ============================================================================


@contextmanager
def build_sequence() -> Iterator[OpSequence]:
    """Context manager for building an operation sequence.

    :yield: The operation sequence being built

    :raises RuntimeError: If a build_schedule() context is already active

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence() as seq:
            play("ch1", square_pulse(duration="10us", amplitude="100mV"))
            wait("ch1", duration="5us")
    """
    state = _get_state()
    if state.context_stack and _in_schedule(state.context_stack[-1]):
        raise RuntimeError(
            "build_sequence() cannot be nested inside a build_schedule() context. "
            "Schedules are built with eq1_pulse.builder.experimental and cannot contain "
            "sequence operations."
        )
    seq = OpSequence([])
    _push_context(seq)
    try:
        yield seq
    finally:
        _pop_context()


@contextmanager
def build_program(
    *,
    channels: Mapping[str, ChannelDirectionLike] | None = None,
    durations: DurationPolicyLike = "round",
) -> Iterator[PulseProgram]:
    """Context manager for building a :class:`~eq1_pulse.models.PulseProgram`: a program ready to store.

    The body is built exactly as with :func:`build_sequence`. When the block ends, the program's
    channel list is filled in: every channel an operation names, with the direction its operations
    need -- ``out`` for one only played on, ``in`` for one only recorded from, ``inout`` for both,
    and ``out`` for one no operation needs a direction of. *channels* adds channels or overrides an
    inferred direction (a wider one, or a channel only an external block uses), and the finished
    program is checked as validation would check it.

    :param channels: Channel declarations to add or override, as ``{name: direction}``
    :param durations: ``"round"`` (the default) to have a consumer round a duration off its
        target's grid, ``"exact"`` to have it refuse one
    :yield: The program being built; its ``channels`` are filled in when the block ends

    :raises RuntimeError: If a build_schedule() context is already active
    :raises ValueError: If an explicit declaration doesn't allow what an operation needs

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_program() as program:
            play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))

        program.channels["q1_drive"].direction  # "out"
    """
    with build_sequence() as body:
        program = PulseProgram.model_construct(
            eq1_pulse=FORMAT_VERSION, channels={}, durations=DurationPolicy(durations), body=body
        )
        yield program

    declared = infer_channel_directions(body)
    for name, direction in (channels or {}).items():
        declared[name] = ChannelDirection(direction)
    program.channels = {name: ChannelDecl(direction=direction) for name, direction in declared.items()}
    program.check()


def unrolled[T: str | int | float | bool](axis: str, values: Iterable[T]) -> Iterable[T]:
    """Mark a Python loop as an axis of the results stored inside it.

    Written ``for q in unrolled("qubit", ["q1", "q2"]):``.

    A Python loop runs when the program is *built*, so it writes its body once per value. This keeps
    those copies together as one ``unrolled`` operation -- an axis named *axis*, its coordinates
    *values*, one body per value, run in order -- so that a result key stored in every copy gets
    that axis. Use it when the body differs per value in ways a :func:`for_` loop's single body
    can't express: a loop over qubits, whose channel names are literal.

    A key stored in exactly one copy has no such axis; one stored in some copies but not all is
    refused when the program is checked. Leaving the loop early with ``break`` keeps the copies
    already written. Each ``for`` over the returned value makes its own iterator, which the
    ``break`` closes; an iterator kept past the loop (``it = iter(unrolled(...))``) is not closed,
    and the block around it refuses to close while it is open.

    :param axis: The axis name
    :param values: The coordinates, one per copy: strings, numbers or booleans, all different
    :return: An iterable over *values*, each step building the next copy

    :raises RuntimeError: If not called within a sequence context
    :raises ValueError: If *values* is empty, or a value is not a JSON scalar

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_program():
            var_decl("s", "bool")
            with repeat(1000, var="shot"):
                for q in unrolled("qubit", ["q1", "q2", "q3"]):
                    play(f"{q}_drive", square_pulse(duration="20ns", amplitude="100mV"))
                    record(f"{q}_readout", "s", duration="1us", integration=full_integration())
                    store("p1", "s", mode="average", fold=["shot"])   # shape (qubit=3,)
    """
    if not _in_sequence(_current_context("unrolled()")):
        raise _not_a_sequence_context("unrolled()")

    items = list(values)
    if not items:
        raise ValueError(f"unrolled({axis!r}): needs at least one value")
    for item in items:
        if not isinstance(item, str | int | float | bool):
            raise ValueError(
                f"unrolled({axis!r}): {item!r} is not a coordinate -- use strings, numbers or booleans, "
                "and look the objects up inside the loop"
            )
    return _UnrolledLoop(axis, items)


class _UnrolledLoop[T]:
    """What :func:`unrolled` returns: an iterable, so that the iterator a ``for`` makes is the loop's own.

    A ``break`` drops the ``for``'s iterator, which closes it at once and pops the copy being built.
    Returning the generator itself would let a caller keep it past a ``break``, leaving that copy
    open for whatever is built next.
    """

    def __init__(self, axis: str, items: list[T]) -> None:
        self._axis = axis
        self._items = items

    def __iter__(self) -> Iterator[T]:
        return _unroll(self._axis, self._items)


def _unroll[T](axis: str, items: list[T]) -> Iterator[T]:
    """Build one :class:`Unrolled` copy per item, each while the caller's loop body runs."""
    parent = _current_context("unrolled()")
    if not _in_sequence(parent):
        raise _not_a_sequence_context("unrolled()")
    op = Unrolled(axis=axis, values=items, bodies=[OpSequence([]) for _ in items])  # type: ignore[arg-type]
    _add_to_sequence(parent, op)
    entered = 0
    try:
        for item, body in zip(items, op.bodies, strict=True):
            _push_context(body)
            _get_state().unrolled_bodies.add(id(body))
            entered += 1
            try:
                yield item
            finally:
                # Still listed unless the block around it closed first and refused (see _pop_context).
                state = _get_state()
                if id(body) in state.unrolled_bodies:
                    state.unrolled_bodies.discard(id(body))
                    _pop_context()
    finally:
        # A `break` closes the generator part-way: keep only the copies written.
        del op.values[entered:]
        del op.bodies[entered:]


@contextmanager
def sub_sequence() -> Iterator[OpSequence]:
    """Context manager for building a nested sub-sequence.

    This creates a sub-sequence that will be added to the parent sequence.
    Only works within a sequence context (including nested control flow contexts).

    :yield: The sub-sequence being built

    :raises RuntimeError: If not called within a sequence context

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence() as main:
            # Create a reusable operation block as sub-sequence
            with sub_sequence():
                play("qubit", square_pulse(duration="100ns", amplitude="200mV"))
                wait("qubit", duration="50ns")

            # Main sequence continues
            play("qubit", square_pulse(duration="20ns", amplitude="150mV"))

            # Another sub-sequence for measurement
            with sub_sequence():
                play("drive", square_pulse(duration="1us", amplitude="50mV"))
                record("readout", "result", duration="1us", integration=full_integration())
    """
    # Must be called within a sequence context
    context = _current_context("sub_sequence()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("sub_sequence()")

    # Create the nested sequence
    nested_seq = OpSequence([])

    # Add it to the parent sequence
    _add_to_sequence(context, nested_seq)

    # Push nested sequence as current context for operations inside it
    _push_context(nested_seq)
    try:
        yield nested_seq
    finally:
        _pop_context()


@contextmanager
def strict() -> Iterator[Strict]:
    """Context manager for building a strict block: gapless, with an aligned start.

    The block's channels start together, as after a barrier on all of them, and each channel's
    operations then run back to back: a consumer inserts no gap inside the block, and refuses the
    program rather than add one. Its durations are rounded as the program's ``durations``
    setting says -- a strict block does not make them exact -- but rounding keeps every point in
    time that coincides as written. Strict blocks nest; an inner one adds nothing to the outer.

    :yield: The strict block being built

    :raises RuntimeError: If not called within a sequence context

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            with strict():
                play("q1_readout_out", square_pulse(duration="2us", amplitude="50mV"))
                wait("q1_readout_in", duration="200ns")
                record("q1_readout_in", "r", duration="1.6us", integration=full_integration())
    """
    parent = _current_context("strict()")
    if not _in_sequence(parent):
        raise _not_a_sequence_context("strict()")

    block = Strict(body=OpSequence([]))
    _add_to_sequence(parent, block)
    _push_context(block)
    try:
        yield block
    finally:
        _pop_context()


@contextmanager
def repeat(
    count: int | str | SymbolRefLike | ExprLike,
    *,
    var: str,
    axis: str | None = None,
) -> Iterator[Repetition]:
    """Context manager for building a repetition block.

    Every loop is named: the loop is an axis of each result stored inside it, unless the store
    folds it (``store(..., fold=["shot"])``).

    :param count: Number of times to repeat, or a variable/external reference resolved at run time
    :param var: The loop's counter, declared by the loop: an integer from 0 to ``count - 1``,
        readable in the body as ``var("shot")``
    :param axis: The loop's axis name in results; *var* when not given

    :yield: The repetition being built

    :raises RuntimeError: If not called within a sequence context

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            with repeat(10, var="shot"):
                play("qubit", square_pulse(duration="50ns", amplitude="100mV"))

            var_decl("n", "int")
            with repeat(var("n"), var="i"):
                play("qubit", square_pulse(duration="50ns", amplitude="100mV"))
    """
    parent = _current_context("repeat()")

    if not _in_sequence(parent):
        raise _not_a_sequence_context("repeat()")

    count = _validate_or_pass_through(count, param_name="count", context="repeat()")
    rep = Repetition(count=count, var=var, axis=axis, body=OpSequence([]))  # type: ignore[arg-type]
    _add_to_sequence(parent, rep)
    _push_context(rep)
    try:
        _register_variable(var)
        yield rep
    finally:
        _pop_context()


@overload
@contextmanager
def for_(
    var: str | VariableRefLike,
    items: IterableLike,
    *,
    axis: str | None = None,
    order: LoopOrderLike = "linear",
    unroll: bool = False,
) -> Iterator[Iteration]: ...


@overload
@contextmanager
def for_(
    var: list[str | VariableRefLike],
    items: list[IterableLike] | IterableLike,
    *,
    axis: str | None = None,
    order: LoopOrderLike = "linear",
    unroll: bool = False,
) -> Iterator[Iteration]: ...


@contextmanager
def for_(
    var: str | VariableRefLike | list[str | VariableRefLike],
    items: IterableLike | list[IterableLike],
    *,
    axis: str | None = None,
    order: LoopOrderLike = "linear",
    unroll: bool = False,
) -> Iterator[Iteration]:
    """Context manager for building an iteration (for loop).

    The loop is an axis of each result stored inside it, named by *axis* or the loop variable,
    unless the store folds it. It is one loop in the program, compiled to one loop on the target --
    not a Python loop: see :func:`unrolled` for that.

    Supports both single and zipped iteration:

    - Single iteration: single variable over single iterable
    - Zipped iteration: multiple variables over corresponding iterables (like Python's zip())

    :param var: Variable reference(s) for the loop variable(s).
        Can be a single variable or list of variables for zipped iteration.
    :param items: Iterable(s) to iterate over.

        - For single iteration: Range, LinSpace, any iterable, a sweep or a transform of one
          (``sweep("vg")``, ``sweep("vg") * ext("gain")``), or :func:`indices`
        - For zipped iteration: list of iterables, one per variable. A single iterable
          is broadcast across all of the variables.

    :param axis: The loop's axis name in results; the loop variable when not given. Required for
        zipped iteration, which has no single variable
    :param order: ``"linear"`` (the default) or ``"zigzag"`` (``0, N-1, 1, N-2, ...``). Results are
        stored in grid order either way
    :param unroll: Unroll the loop at compile time, each copy seeing its item as a constant; the
        items are then fixed when the program is compiled

    :yield: The iteration being built

    :raises RuntimeError: If not called within a sequence context, if an item references an
        undeclared symbol or sweep, or if a zipped loop's items read sweeps that do not advance
        together
    :raises ValueError: If var/items length mismatch in zipped iteration

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        # Single iteration in sequence context
        with build_sequence():
            var_decl("f", "int", unit="MHz")
            with for_("f", range(5100, 5200, 10)):  # absolute frequencies
                set_frequency("qubit", var("f"))

        # Zipped iteration over multiple variables
        with build_sequence():
            var_decl("freq", "float", unit="MHz")
            var_decl("amp", "float", unit="mV")
            with for_(
                ["freq", "amp"],
                [range(4000, 6000, 100), LinSpace(start=10, stop=100, num=20)], axis="freq_amp"
            ):
                set_frequency("qubit", var("freq"))
                play("qubit", square_pulse(
                    duration="100ns",
                    amplitude=var("amp")
                ))

        # Iteration over a sweep, and over its positions
        with build_sequence():
            sweep_decl("vg", "float", unit="mV")
            var_decl("v", "float", unit="mV")
            with for_("v", sweep("vg")):
                play("gate", step_pulse(duration="40ns", amplitude=var("v")))
    """
    # Validate variable reference(s)
    if isinstance(var, list):
        validated_vars: list[VariableRefLike] | VariableRefLike = [_validate_variable_ref(v) for v in var]
    else:
        validated_vars = _validate_variable_ref(var)

    # Handle both single and zipped iteration items
    # For zipped iteration, items should be a list; convert single iterable to list
    # `_validate_iteration_item` unwraps an `Expr` and passes everything but a Python `range`
    # through unchanged, so this matches its own return type rather than restating `for_()`'s --
    # an item may be an `Expression` (a sweep or a transform of one) or `Indices`, neither of
    # which is an `Iterable[Any]`.
    validated_items: list[Range | list[Any] | Any] | Range | list[Any] | Any
    if isinstance(validated_vars, list):
        # Multiple variables - items must be a list of iterables (zipped iteration)
        if not isinstance(items, list):
            # A single iterable provided for multiple variables is broadcast, so that
            # for_(["i", "j"], range(10), axis="i_j") iterates the same range for both. Wrapping it
            # in a one-element list instead would fail the model's length check.
            validated_items = [_validate_iteration_item(items)] * len(validated_vars)
        else:
            if len(items) != len(validated_vars):
                names = [ref.var for ref in cast("list[VariableRef]", validated_vars)]
                raise ValueError(
                    f"Zipped iteration needs one iterable per variable: got {len(names)} "
                    f"variable(s) {names} but {len(items)} iterable(s)."
                )
            # Convert any range objects in the list
            validated_items = [_validate_iteration_item(item) for item in items]
    else:
        # Single variable - items can be single iterable
        validated_items = _validate_iteration_item(items)

    parent = _current_context("for_()")

    if not _in_sequence(parent):
        raise _not_a_sequence_context("for_()")

    # A zipped loop -- one level of nesting -- may only zip sweeps that advance together
    # (parameter sweeps plan, section 7). A sweep may be iterated by any number of loops.
    _check_zipped_lock_step(validated_items)

    iter_obj = Iteration(
        var=validated_vars,
        items=validated_items,
        axis=axis,
        order=order,
        unroll=unroll,
        body=OpSequence([]),
    )  # type: ignore[arg-type]
    _add_to_sequence(parent, iter_obj)
    _push_context(iter_obj)
    try:
        yield iter_obj
    finally:
        _pop_context()


@contextmanager
def if_(cond: str | SymbolRefLike | ExprLike) -> Iterator[Conditional]:
    """Context manager for building a conditional block.

    Follow it with :func:`elif_` or :func:`else_` for the other paths. Only the path taken takes
    time: a skipped body is not padded.

    :param cond: The condition: a variable/external reference, an expression built with
        :func:`~eq1_pulse.builder.expr` (a comparison or boolean connective -- an arithmetic
        expression is rejected), a bare :data:`~.expressions.Expression` fragment, or a literal
        boolean

    :yield: The conditional being built

    :raises RuntimeError: If not called within a sequence context, or *cond* is an expression
        naming an undeclared variable or external symbol
    :raises pydantic.ValidationError: If *cond* is an expression but not a condition (e.g. an
        arithmetic node)
    :raises TypeError: If *cond* is a literal boolean, as ``expr(a) == b`` gives

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("result", "bool")
            # ... perform measurement to populate result ...
            with if_("result"):
                play("qubit", square_pulse(duration="50ns", amplitude="100mV"))

            var_decl("count", "int")
            with if_(expr(var("count")) > 5):
                play("qubit", square_pulse(duration="50ns", amplitude="100mV"))
    """
    validated = _validate_cond(cond, "if_()")
    parent = _current_context("if_()")
    if not _in_sequence(parent):
        raise _not_a_sequence_context("if_()")

    conditional = Conditional(cond=validated, body=OpSequence([]))  # type: ignore[arg-type]
    _add_to_sequence(parent, conditional)
    _push_context(conditional)
    try:
        yield conditional
    finally:
        _pop_context()


def _validate_cond(cond: Any, context: str, *, allow_true: bool = False) -> Any:
    """Resolve a condition: a reference or an expression, or ``True`` where *allow_true* says so.

    A literal boolean is refused otherwise. ``expr(x) == 0`` is a Python comparison, not an
    expression -- :class:`~eq1_pulse.builder._expressions.Expr` spells equality ``.eq()`` -- and
    yields a plain :obj:`False`, which would otherwise pass for a condition never taken.
    """
    if isinstance(cond, bool):
        if cond and allow_true:
            return cond
        raise TypeError(
            f"{context}: the condition is the literal {cond!r}. To compare expressions for equality use "
            "expr(a).eq(b) or .ne(b): == and != compare the Python objects"
        )
    return _validate_or_pass_through(cond, param_name="cond", context=context)


def _attach_else(context_name: str, body: OpSequence) -> None:
    """Give the ``if`` just before the current position *body* as its ``else``.

    The ``if`` continued is the operation just before, followed down to the end of its chain: an
    ``elif`` is an ``if`` standing alone in the ``else`` of the one before. Operations are frozen,
    so the ``if`` is replaced in its list by a copy carrying the ``else``; its body is shared, not
    copied.

    :raises RuntimeError: If the operation just before is not an ``if``, or its chain already ends
        in an ``else``
    """
    parent = _current_context(context_name)
    if not _in_sequence(parent):
        raise _not_a_sequence_context(context_name)
    items = parent.items if isinstance(parent, OpSequence) else parent.body.items
    last = items[-1] if items else None
    if not isinstance(last, Conditional):
        raise RuntimeError(f"{context_name} must follow an if_() block (or an elif_() one) directly")
    index, previous = len(items) - 1, last
    while previous.else_ is not None:
        inner = previous.else_.items
        first = inner[0] if len(inner) == 1 else None
        if not isinstance(first, Conditional):
            raise RuntimeError(f"{context_name}: the if_() block before it already has an else_()")
        items, index, previous = inner, 0, first
    items[index] = previous.model_copy(update={"else_": body})


@contextmanager
def elif_(cond: str | SymbolRefLike | ExprLike) -> Iterator[Conditional]:
    """Context manager for an ``elif``: an ``if`` standing alone in the ``else`` of the one before.

    Written directly after an :func:`if_` block or another ``elif_`` one.

    :param cond: The condition, as :func:`if_` takes it
    :yield: The inner conditional being built

    :raises RuntimeError: If it does not directly follow an ``if_``/``elif_`` block, or that block
        already has an ``else_``

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("n", "int")
            with if_(expr(var("n")).eq(0)):
                play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
            with elif_(expr(var("n")).eq(1)):
                play("q1_drive", square_pulse(duration="40ns", amplitude="100mV"))
            with else_():
                wait("q1_drive", duration="40ns")
    """
    conditional = Conditional(cond=_validate_cond(cond, "elif_()"), body=OpSequence([]))  # type: ignore[arg-type]
    _attach_else("elif_()", OpSequence([conditional]))
    _push_context(conditional)
    try:
        yield conditional
    finally:
        _pop_context()


@contextmanager
def else_() -> Iterator[OpSequence]:
    """Context manager for the ``else`` of the :func:`if_` (or :func:`elif_`) block just before it.

    :yield: The ``else`` body being built

    :raises RuntimeError: If it does not directly follow an ``if_``/``elif_`` block, or that block
        already has an ``else_``

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("excited", "bool")
            # ... measure and discriminate into "excited" ...
            with if_("excited"):
                play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))  # active reset
            with else_():
                wait("q1_drive", duration="20ns")
    """
    body = OpSequence([])
    _attach_else("else_()", body)
    _push_context(body)
    try:
        yield body
    finally:
        _pop_context()


@contextmanager
def switch_(value: int | str | SymbolRefLike | ExprLike) -> Iterator[SwitchFrame]:
    """Context manager for a ``switch``: the case whose literals match *value* runs.

    Inside it write :func:`case_` blocks, then at most one :func:`default_` block, and nothing else.
    The switch is added when the block closes. It is timed as the ``if``/``elif`` chain it stands
    for: only the path taken takes time.

    :param value: The integer value the cases match: a literal, a variable/external reference, or
        an arithmetic expression built with :func:`~eq1_pulse.builder.expr`
    :yield: The block being built; its cases and ``default`` so far

    :raises RuntimeError: If not called within a sequence context, if an operation is written
        directly inside it, or if it closes with no case
    :raises TypeError: If *value* is a literal boolean
    :raises pydantic.ValidationError: If *value* is a condition, or a literal is matched twice

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("outcome", "int")
            # ... measure two qubits and compute outcome, 0 to 3 ...
            with switch_("outcome"):
                with case_(1):
                    play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
                with case_(2, 3):
                    play("q2_drive", square_pulse(duration="20ns", amplitude="100mV"))
                with default_():
                    wait("q1_drive", duration="20ns")
    """
    if isinstance(value, bool):
        raise TypeError(f"switch_(): the value is the literal {value!r}; a switch matches an integer, use if_()")
    parent = _current_context("switch_()")
    if not _in_sequence(parent):
        raise _not_a_sequence_context("switch_()")
    validated = (
        value if isinstance(value, int) else _validate_or_pass_through(value, param_name="value", context="switch_()")
    )
    frame = SwitchFrame(validated)
    _push_context(frame)  # type: ignore[arg-type]
    try:
        yield frame
    finally:
        _pop_context()
    if not frame.cases:
        raise RuntimeError("switch_(): the block has no case_(); write at least one")
    switch = Switch(value=validated, cases=frame.cases, default=frame.default)  # type: ignore[arg-type]
    _add_to_sequence(parent, switch)


def _switch_frame(context_name: str) -> SwitchFrame:
    frame = _current_context(context_name)
    if not isinstance(frame, SwitchFrame):
        raise RuntimeError(f"{context_name} must be directly inside a switch_() block")
    if frame.default is not None:
        raise RuntimeError(f"{context_name}: the switch_() block already has its default_(), which comes last")
    return frame


@contextmanager
def case_(*values: int) -> Iterator[OpSequence]:
    """Context manager for one case of the :func:`switch_` block it is directly inside.

    :param values: The integer literals the case matches, at least one; each belongs to one case
    :yield: The case's body being built

    :raises RuntimeError: If not directly inside a ``switch_`` block, or after its :func:`default_`
    :raises TypeError: If no value is given, or one is not an integer
    :raises ValueError: If a value is already matched by an earlier case or listed twice
    """
    frame = _switch_frame("case_()")
    if not values:
        raise TypeError("case_() needs at least one value")
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"case_(): {value!r} is not an integer literal")
    seen = {value for each in frame.cases for value in each.match}
    for index, value in enumerate(values):
        if value in seen or value in values[:index]:
            raise ValueError(f"case_(): {value} is matched twice; each literal belongs to one case")
    body = OpSequence([])
    frame.cases.append(SwitchCase(match=list(values), body=body))
    _push_context(frame.cases[-1].body)
    try:
        yield frame.cases[-1].body
    finally:
        _pop_context()


@contextmanager
def default_() -> Iterator[OpSequence]:
    """Context manager for the ``default`` of the :func:`switch_` block it is directly inside.

    It runs when no case matches, and comes after every :func:`case_`.

    :yield: The ``default`` body being built

    :raises RuntimeError: If not directly inside a ``switch_`` block, or it already has a ``default``
    """
    frame = _switch_frame("default_()")
    frame.default = OpSequence([])
    _push_context(frame.default)
    try:
        yield frame.default
    finally:
        _pop_context()


@contextmanager
def while_(
    cond: Literal[True] | str | SymbolRefLike | ExprLike,
    *,
    axis: str,
    max_passes: int | str | SymbolRefLike | ExprLike | None = None,
) -> Iterator[While]:
    """Context manager for a ``while`` loop: its body runs while *cond* holds, checked before each pass.

    ``while_(True, ...)`` runs until a :func:`break_`. The loop has no counter; it is an axis of
    the results stored inside it, which in 1.0 must fold it.

    :param cond: The condition, as :func:`if_` takes it, or ``True``
    :param axis: The loop's axis name, required: there is no loop variable to name it
    :param max_passes: A hard stop: the loop ends after this many passes, as if *cond* had failed.
        A literal, a parameter or an external constant; without it the loop is unbounded
    :yield: The loop being built

    :raises RuntimeError: If not called within a sequence context

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("ok", "bool")
            with while_(True, axis="attempt", max_passes=3):
                # ... measure and discriminate into "ok" ...
                with if_("ok"):
                    break_()
                play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
    """
    parent = _current_context("while_()")
    if not _in_sequence(parent):
        raise _not_a_sequence_context("while_()")

    passes = (
        max_passes
        if max_passes is None or isinstance(max_passes, int)
        else _validate_or_pass_through(max_passes, param_name="max_passes", context="while_()")
    )
    loop = While(
        cond=_validate_cond(cond, "while_()", allow_true=True),
        axis=axis,
        max_passes=passes,  # type: ignore[arg-type]
        body=OpSequence([]),
    )
    _add_to_sequence(parent, loop)
    _push_context(loop)
    try:
        yield loop
    finally:
        _pop_context()


def break_() -> None:
    """Leave the innermost enclosing :func:`for_`, :func:`repeat` or :func:`while_` loop.

    Every store inside that loop must fold it: a pass cut short stores nothing.

    :raises RuntimeError: If not inside such a loop, or directly inside an :func:`unrolled` one --
        use Python's own ``break`` there
    """
    _add_to_sequence(_loop_exit_context("break_()"), Break())


def continue_() -> None:
    """Go on to the next pass of the innermost enclosing :func:`for_`, :func:`repeat` or :func:`while_` loop.

    Every store inside that loop must fold it: a pass cut short stores nothing.

    :raises RuntimeError: If not inside such a loop, or directly inside an :func:`unrolled` one --
        use Python's own ``continue`` there
    """
    _add_to_sequence(_loop_exit_context("continue_()"), Continue())


def _loop_exit_context(context_name: str) -> Any:
    """The current context, after checking a ``break``/``continue`` there has a loop to act on."""
    context = _current_context(context_name)
    if not _in_sequence(context):
        raise _not_a_sequence_context(context_name)
    state = _get_state()
    for enclosing in reversed(state.context_stack):
        if isinstance(enclosing, Repetition | Iteration | While):
            return context
        if _is_unrolled_body(enclosing):
            raise RuntimeError(
                f"{context_name} is directly inside an unrolled() loop: use Python's own break or continue there"
            )
    raise RuntimeError(f"{context_name} is outside every loop: use it inside for_(), repeat() or while_()")


def _is_unrolled_body(context: Any) -> bool:
    """Whether *context* is one body of an ``unrolled`` operation being built."""
    return isinstance(context, OpSequence) and id(context) in _get_state().unrolled_bodies


# ============================================================================
# Variable declaration
# ============================================================================


def var_decl(
    name: str,
    dtype: Literal["bool", "int", "float", "complex"],
    *,
    shape: tuple[int, ...] | None = None,
    unit: str | None = None,
    axes: tuple[str, ...] | None = None,
) -> VariableRef:
    """Declare a variable for use in the current context.

    Variables should be declared before they are used in iterations or conditionals.
    The declaration specifies the variable's data type, optional shape (for arrays),
    and optional unit for dimensional consistency.

    :param name: Name of the variable (must be a valid identifier)
    :param dtype: Data type of the variable ("bool", "int", "float", or "complex")
    :param shape: Optional shape for array variables (e.g., (10,) for 1D array)
    :param unit: Optional unit string (e.g., "mV", "ns", "GHz") for the variable
    :param axes: Names for the variable's own axes, one per entry of *shape*. A stored array
        variable's axes follow the loop axes of its result, so storing one needs them

    :return: A reference to the variable, as ``var(name)`` gives it

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            # Declare a float variable for amplitude with unit
            var_decl("amp", "float", unit="mV")

            # Declare an integer variable for iteration
            var_decl("count", "int")

            # Declare a complex array variable, naming its axis for storing
            var_decl("iq_data", "complex", shape=(100,), axes=("sample",))
    """
    var_decl_obj = VariableDecl(name=name, dtype=dtype, shape=shape, unit=unit, axes=axes)

    # Register the variable as declared in the current context
    _register_variable(name)

    context = _current_context("var_decl()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("var_decl()")
    _add_to_sequence(context, var_decl_obj)
    return VariableRef(name)


def _build_limits(
    min: SymbolValueLike | None,
    max: SymbolValueLike | None,
    allowed: list[SymbolValueLike] | None,
) -> ValueLimits | None:
    """Assemble a :class:`ValueLimits` from flat ``min``/``max``/``allowed`` keywords.

    :param min: Smallest allowed value, or :obj:`None` if unbounded below
    :param max: Largest allowed value, or :obj:`None` if unbounded above
    :param allowed: Set of allowed values, or :obj:`None` if not restricted to a fixed set

    :return: The assembled limits, or :obj:`None` if all three are :obj:`None`
    """
    if min is None and max is None and allowed is None:
        return None
    return ValueLimits(
        minimum=None if min is None else as_symbol_value(min),
        maximum=None if max is None else as_symbol_value(max),
        allowed=None if allowed is None else [as_symbol_value(value) for value in allowed],
    )


def param_decl(
    name: str,
    dtype: Literal["bool", "int", "float", "complex"],
    *,
    shape: tuple[int, ...] | None = None,
    unit: str | None = None,
    default: SymbolValueLike | None = None,
    min: SymbolValueLike | None = None,
    max: SymbolValueLike | None = None,
    allowed: list[SymbolValueLike] | None = None,
) -> VariableRef:
    """Declare a parameter for use in the current context.

    A parameter is a variable whose value is supplied by the caller when the program is
    submitted, rather than computed inside the program. It is otherwise an ordinary variable:
    reference it with :func:`var`, it obeys the same lexical scoping, and it shares the variable
    namespace, so declaring a parameter and then a variable of the same name (or vice versa) is a
    redeclaration error.

    ``min``, ``max`` and ``allowed`` are declared and never enforced by eq1_pulse itself; see
    :class:`~eq1_pulse.models.ValueLimits`.

    :param name: Name of the parameter (must be a valid identifier)
    :param dtype: Data type of the parameter ("bool", "int", "float", or "complex")
    :param shape: Optional shape for array parameters (e.g., (10,) for 1D array)
    :param unit: Optional unit string (e.g., "mV", "ns", "GHz") for the parameter
    :param default: Value used if none is supplied at submission time, or :obj:`None` if required
    :param min: Smallest allowed value, or :obj:`None` if unbounded below
    :param max: Largest allowed value, or :obj:`None` if unbounded above
    :param allowed: Set of allowed values, or :obj:`None` if not restricted to a fixed set

    :return: A reference to the parameter, as ``var(name)`` gives it

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            # A required parameter, supplied at submission time
            param_decl("n_shots", "int", min=1, max=100_000)

            # An optional parameter with a fallback default
            param_decl("amp", "float", unit="mV", default=50, min=0, max=200)

            with repeat(var("n_shots"), var="shot"):
                play("qubit", square_pulse(duration="50ns", amplitude=var("amp")))
    """
    param_decl_obj = ParameterDecl(
        name=name,
        dtype=dtype,
        shape=shape,
        unit=unit,
        default=None if default is None else as_symbol_value(default),
        limits=_build_limits(min, max, allowed),
    )

    # Parameters share the variable namespace: a var_decl() of the same name is a redeclaration error.
    _register_variable(name)

    context = _current_context("param_decl()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("param_decl()")
    _add_to_sequence(context, param_decl_obj)
    return VariableRef(name)


def extern_decl(
    name: str,
    dtype: Literal["bool", "int", "float", "complex"],
    *,
    shape: tuple[int, ...] | None = None,
    unit: str | None = None,
    default: SymbolValueLike | None = None,
    min: SymbolValueLike | None = None,
    max: SymbolValueLike | None = None,
    allowed: list[SymbolValueLike] | None = None,
) -> ExternalRef:
    """Declare an external constant for use in the current context.

    An external constant is a symbol resolved outside the program: its value is looked up per
    submission in a calibration store by name, rather than supplied directly by the caller. It is
    referenced with :func:`ext`. External symbols are declared in their own namespace, separate
    from variables and parameters.

    ``min``, ``max`` and ``allowed`` are declared and never enforced by eq1_pulse itself; see
    :class:`~eq1_pulse.models.ValueLimits`.

    :param name: Name of the external symbol, e.g. ``"q0.f01"``
    :param dtype: Data type of the external symbol ("bool", "int", "float", or "complex")
    :param shape: Optional shape for array-valued external symbols (e.g., (10,) for 1D array)
    :param unit: Optional unit string (e.g., "mV", "ns", "GHz") for the external symbol
    :param default: Value used if none is resolved at submission time, or :obj:`None` if required
    :param min: Smallest allowed value, or :obj:`None` if unbounded below
    :param max: Largest allowed value, or :obj:`None` if unbounded above
    :param allowed: Set of allowed values, or :obj:`None` if not restricted to a fixed set

    :return: A reference to the external constant, as ``ext(name)`` gives it

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            extern_decl("q0.f01", "float", unit="GHz")
            extern_decl("readout.threshold", "float", unit="mV", default=0)

            set_frequency("q0_drive", ext("q0.f01"))
    """
    extern_decl_obj = ExternalDecl(
        name=name,
        dtype=dtype,
        shape=shape,
        unit=unit,
        default=None if default is None else as_symbol_value(default),
        limits=_build_limits(min, max, allowed),
    )

    _register_external(name)

    context = _current_context("extern_decl()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("extern_decl()")
    _add_to_sequence(context, extern_decl_obj)
    return ExternalRef(name)


def pulse_decl(
    name: str,
    pulse: PulseType,
) -> PulseRef:
    """Declare a pulse for use in the current context.

    Pulses can be declared and given a name, then referenced later using
    :func:`pulse_ref`. This allows reusing the same pulse definition multiple
    times without repeating the full definition.

    The declaration reads the variables in *pulse*, with the values they have where it is written;
    a play of the pulse uses those values, whatever was assigned since.

    :param name: Name of the pulse (must be a valid identifier)
    :param pulse: The pulse definition (e.g., from :func:`square_pulse`, :func:`sine_pulse`)

    :return: A reference to the pulse, as ``pulse_ref(name)`` gives it

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            # Declare a pulse with a name
            pulse_decl("my_square", square_pulse(duration="100ns", amplitude="200mV"))

            # Use the pulse reference later
            play("qubit", pulse_ref("my_square"))
            play("qubit", pulse_ref("my_square"))  # Reuse the same pulse
    """
    pulse_decl_obj = PulseDecl(name=name, pulse=pulse)

    _register_pulse(name)

    context = _current_context("pulse_decl()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("pulse_decl()")
    _add_to_sequence(context, pulse_decl_obj)
    return PulseRef(name)


# ============================================================================
# Decorators for automatic sub-context wrapping
# ============================================================================


def nested_sequence[R, **P](func: Callable[P, R]) -> Callable[P, R]:
    """Decorator that automatically wraps a function body in a sub-sequence.

    This decorator creates a :func:`sub_sequence` context around the function body,
    allowing you to define reusable operation blocks that can be composed together
    in sequence contexts.

    :param func: The function to decorate

    :return: The decorated function that creates a sub-sequence when called

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        @nested_sequence
        def hadamard_gate(qubit: str):
            '''Apply a Hadamard gate.'''
            play(qubit, square_pulse(duration="20ns", amplitude="100mV"))
            shift_phase(qubit, "90deg")
            play(qubit, square_pulse(duration="20ns", amplitude="100mV"))
            shift_phase(qubit, "-90deg")

        @nested_sequence
        def measurement_block(drive_ch: str, readout_ch: str, result_var: str):
            '''Perform readout measurement.'''
            play(drive_ch, square_pulse(duration="1us", amplitude="50mV"))
            record(readout_ch, result_var, duration="1us", integration=full_integration())

        # Use in sequence context - automatically creates sub_sequence
        with build_sequence():
            var_decl("readout", "complex", unit="mV")
            hadamard_gate("qubit0")
            measurement_block("drive0", "readout0", "readout")
    """
    from functools import wraps

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        # Check if we're in a context
        state = _get_state()
        if state.context_stack:
            context = _current_context(f"@nested_sequence function {func.__name__}()")

            # In sequence context (OpSequence or control flow)
            if _in_sequence(context):
                # Use sub_sequence context
                with sub_sequence() as _:
                    return func(*args, **kwargs)  # type: ignore[return-value]
            # Not a sequence context - not supported, raise error
            else:
                raise RuntimeError(
                    "@nested_sequence decorator cannot be used in schedule context. "
                    "eq1_pulse.builder.experimental has its own @nested_schedule decorator "
                    "for functions that need schedule timing parameters."
                )

        # If not in a context, just call the function directly
        return func(*args, **kwargs)

    return wrapper


# ============================================================================
# Channel operations
# ============================================================================


def play(
    channel: ChannelRefLike,
    pulse: PulseType | str | PulseRefLike,
    *,
    scale_amp: float | complex | str | SymbolRefLike | ExprLike | None = None,
    cond: str | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Play a pulse on a channel.

    :param channel: Channel to play on
    :param pulse: Pulse to play
    :param scale_amp: Optional amplitude scaling
    :param cond: Optional condition, as a variable or external reference

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        play("ch1", square_pulse(duration="10us", amplitude="100mV"))
    """
    channel = as_channel_ref(channel)
    if isinstance(pulse, PulseRef | str) or (isinstance(pulse, dict) and "pulse_name" in pulse):
        pulse = as_pulse_ref(pulse)
    scale_amp = _validate_or_pass_through(scale_amp, param_name="scale_amp", context="play()")
    cond = _validate_or_pass_through(cond, param_name="cond", context="play()")

    op = Play(channel=channel, pulse=pulse, scale_amp=scale_amp, cond=cond)

    context = _current_context("play()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("play()")
    _add_to_sequence(context, op)


def wait(
    *channels: ChannelRefLike,
    duration: DurationLike | SymbolRefLike | ExprLike | Literal["stretch"],
) -> None:
    """Add wait operation on channel(s).

    Wait can be applied to multiple channels simultaneously, appending the
    wait time to each channel independently.

    :param channels: Channel(s) to wait on
    :param duration: Wait duration, or ``"stretch"`` to wait until an acquisition's open window on
        each channel closes (see :func:`measure`); it takes no time where none is open

    Examples

    .. code-block:: python

        from eq1_pulse.builder import wait

        # Single channel
        wait("ch1", duration="5us")

        # Multiple channels
        with build_sequence():
            wait("ch1", "ch2", duration="10us")
    """
    context = _current_context("wait()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("wait()")

    channels = tuple(as_channel_ref(ch) for ch in channels)  # type: ignore[assignment]
    if duration != "stretch":
        duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="wait()")  # type: ignore[assignment]

    op = Wait(*channels, duration=duration)  # type: ignore[arg-type]

    _add_to_sequence(context, op)


def barrier(
    *channels: ChannelRefLike,
) -> None:
    """Add barrier (synchronization) on channel(s).

    The barrier operation synchronizes multiple channels, causing them to wait
    until all specified channels have reached the barrier point.

    :param channels: Channels to synchronize

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            # Operations on different channels may have different durations
            play("drive", square_pulse(duration="10us", amplitude="100mV"))
            play("readout", sine_pulse(duration="5us", amplitude="50mV", frequency="50MHz"))

            # Barrier ensures both channels are synchronized before continuing
            barrier("drive", "readout")

            # After barrier, both channels start together
            play("drive", square_pulse(duration="20us", amplitude="80mV"))
            play("readout", square_pulse(duration="20us", amplitude="40mV"))
    """
    op = Barrier(*(as_channel_ref(ch) for ch in channels))

    context = _current_context("barrier()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("barrier()")
    _add_to_sequence(context, op)


def wait_for_trigger(
    channel: ChannelRefLike,
) -> None:
    """Wait on a channel until a digital trigger line goes high.

    The channel must be a digital input line. This blocks only its own channel's timeline --
    it is not a barrier, other channels continue independently. To make several channels wait
    on one trigger, combine :func:`barrier` with a ``wait_for_trigger`` on each:

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            barrier("ch1", "ch2")
            wait_for_trigger("ch1")
            wait_for_trigger("ch2")

    :param channel: Digital input channel to wait on

    Examples

    .. code-block:: python

        from eq1_pulse.builder import wait_for_trigger

        wait_for_trigger("trig_in")
    """
    op = WaitForTrigger(as_channel_ref(channel))

    context = _current_context("wait_for_trigger()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("wait_for_trigger()")
    _add_to_sequence(context, op)


def set_frequency(
    channel: ChannelRefLike,
    frequency: FrequencyLike | SymbolRefLike | ExprLike,
    *,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Set the frequency of a channel's frame: an absolute frequency, applied continuously.

    The compiler subtracts the line's local oscillator. The change counts from where it is written.
    Without *duration* it is held until the next play or record on the frame, and the compiler
    corrects the carrier's phase for the delay unless a :func:`reset_phase` follows before that play;
    with *duration* it is applied where it is written. It is refused while a play or record on the
    frame is still running.

    :param channel: Channel to set frequency on
    :param frequency: The absolute frequency to set
    :param duration: The time the change occupies, applied where it is written; without it the
        change takes no time and is held until the next play or record

    Examples

    .. code-block:: python

        from eq1_pulse.builder import set_frequency

        set_frequency("qubit", "5GHz")
    """
    channel = as_channel_ref(channel)
    frequency = _coerce_or_ref(frequency, coerce=as_frequency, param_name="frequency", context="set_frequency()")  # type: ignore[assignment]

    if duration is not None:
        duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="set_frequency()")  # type: ignore[assignment]
    op = SetFrequency(channel=channel, frequency=frequency, duration=duration)  # type: ignore[arg-type]

    context = _current_context("set_frequency()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("set_frequency()")
    _add_to_sequence(context, op)


def shift_frequency(
    channel: ChannelRefLike,
    frequency: FrequencyLike | SymbolRefLike | ExprLike,
    *,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Shift channel frequency.

    :param channel: Channel to shift frequency on
    :param frequency: Frequency shift amount
    :param duration: The time the change occupies, applied where it is written; without it the
        change takes no time and is held until the next play or record

    Examples

    .. code-block:: python

        from eq1_pulse.builder import shift_frequency

        shift_frequency("qubit", "100MHz")
    """
    channel = as_channel_ref(channel)
    frequency = _coerce_or_ref(frequency, coerce=as_frequency, param_name="frequency", context="shift_frequency()")  # type: ignore[assignment]

    if duration is not None:
        duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="shift_frequency()")  # type: ignore[assignment]
    op = ShiftFrequency(channel=channel, frequency=frequency, duration=duration)  # type: ignore[arg-type]

    context = _current_context("shift_frequency()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("shift_frequency()")
    _add_to_sequence(context, op)


def set_phase(
    channel: ChannelRefLike,
    phase: PhaseLike | SymbolRefLike | ExprLike,
) -> None:
    """Set the phase offset of a channel's frame over its running carrier.

    The carrier keeps running: ``set_phase(ch, 0)`` zeroes the offset, and :func:`reset_phase`
    restarts the carrier and zeroes the offset. The change is held until the next play or record on the frame.

    :param channel: Channel to set phase on
    :param phase: The phase offset to set

    Examples

    .. code-block:: python

        from eq1_pulse.builder import set_phase

        set_phase("qubit", "90deg")
    """
    channel = as_channel_ref(channel)
    phase = _coerce_or_ref(phase, coerce=as_phase, param_name="phase", context="set_phase()")  # type: ignore[assignment]

    op = SetPhase(channel=channel, phase=phase)  # type: ignore[arg-type]

    context = _current_context("set_phase()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("set_phase()")
    _add_to_sequence(context, op)


def shift_phase(
    channel: ChannelRefLike,
    phase: PhaseLike | SymbolRefLike | ExprLike,
) -> None:
    """Add to the phase offset of a channel's frame: a virtual Z.

    :param channel: Channel to shift phase on
    :param phase: Phase shift amount

    Examples

    .. code-block:: python

        from eq1_pulse.builder import shift_phase

        shift_phase("qubit", "45deg")
    """
    channel = as_channel_ref(channel)
    phase = _coerce_or_ref(phase, coerce=as_phase, param_name="phase", context="shift_phase()")  # type: ignore[assignment]

    op = ShiftPhase(channel=channel, phase=phase)  # type: ignore[arg-type]

    context = _current_context("shift_phase()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("shift_phase()")
    _add_to_sequence(context, op)


def reset_phase(
    *channels: ChannelRefLike,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Reset the frames of *channels*, every channel the program declares when none is given.

    The whole frame resets: the carrier's phase and the phase offset are both 0 from the reset, so a
    :func:`set_phase` or :func:`shift_phase` after it sets the offset from 0. The channels align, as
    at a barrier. Without *duration* the reset is held like any frame change, and each carrier
    starts at 0 with the next play or record on its frame; with *duration* it is applied where it is
    written, and the carriers start at 0 there.

    :param channels: The channels whose frames reset; none for every declared channel
    :param duration: The time the reset occupies on every channel, applied where it is written;
        without it the reset takes no time and is held until the next play or record

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            with repeat(1000, var="shot"):
                reset_phase()  # every channel's frame, reset at the top of each shot
                play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
    """
    if duration is not None:
        duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="reset_phase()")  # type: ignore[assignment]
    op = ResetPhase(*(as_channel_ref(ch) for ch in channels), duration=duration)  # type: ignore[arg-type]

    context = _current_context("reset_phase()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("reset_phase()")
    _add_to_sequence(context, op)


def record(
    channel: ChannelRefLike,
    var: str | VariableRefLike,
    *,
    duration: DurationLike | SymbolRefLike | ExprLike,
    integration: FullIntegration | DemodIntegration,
    time_of_flight: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Record (acquire) data from a channel.

    The result is the mean of the (demodulated) samples over the window: a voltage, in the
    variable's declared unit. The channel moves on after *duration*, while the window, opened
    *time_of_flight* after the record starts, stays open until it closes: whatever aligns the
    channel waits for it (see :func:`measure`).

    :param channel: Channel to record from
    :param var: Variable to store the result
    :param duration: Recording duration, or a variable/external reference
    :param integration: Integration configuration (use :func:`full_integration` or :func:`demod_integration`)
    :param time_of_flight: Delay from the start of the operation to the start of the acquisition
        window, or :obj:`None` to use the target's configured time of flight

    Examples

    .. code-block:: python

        from eq1_pulse.builder import (
            build_sequence, record, var_decl,
            full_integration, demod_integration
        )

        var_decl("result", "complex", unit="mV")
        with build_sequence() as seq:
            # Full integration
            record("readout", "result", duration="1us",
                   integration=full_integration())

            # Demodulation with phase rotation
            record("readout", "result", duration="1us",
                   integration=demod_integration(phase="45deg"))
    """
    # Validate variable reference
    validated_var = _validate_variable_ref(var)
    channel = as_channel_ref(channel)
    validated_duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="record()")
    validated_tof = (
        None
        if time_of_flight is None
        else _coerce_or_ref(time_of_flight, coerce=as_duration, param_name="time_of_flight", context="record()")
    )

    op = Record(
        channel=channel,
        var=validated_var,
        duration=validated_duration,  # type: ignore[arg-type]
        integration=integration,
        time_of_flight=validated_tof,  # type: ignore[arg-type]
    )

    context = _current_context("record()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("record()")
    _add_to_sequence(context, op)


def trace(
    channel: ChannelRefLike,
    key: str,
    *,
    duration: DurationLike | SymbolRefLike | ExprLike,
    time_of_flight: DurationLike | SymbolRefLike | ExprLike | None = None,
    dtype: TraceDType = "float",
    unit: TraceUnit = "V",
    mode: TraceModeLike | None = None,
    fold: list[str] | tuple[str, ...] = (),
) -> None:
    """Capture the raw samples of a channel's input, straight into the result *key*.

    No variable is involved: nothing in the program can read a raw trace. The result's axes are the
    enclosing loops not in *fold*, then ``sample``, whose coordinates the target reports: the sample
    times, measured from the start of the trace, so they carry the time of flight and the sample
    period. As with :func:`store`, *mode* says how the folded loops are folded, and is given exactly
    when *fold* names one.

    :param channel: The channel whose input is traced
    :param key: The result the samples are written to
    :param duration: The length of the acquisition window, or a variable/external reference
    :param time_of_flight: The delay from the start of the trace to the opening of its window, or a
        variable/external reference; :obj:`None` (the default) applies the channel's configured
        time of flight
    :param dtype: ``"float"`` (the default) for a channel with one input, ``"complex"`` for one
        with two (I + jQ)
    :param unit: The voltage unit of the samples: ``"V"`` (the default) or ``"mV"``
    :param mode: How the loops in *fold* are folded: ``"last"`` or ``"average"``
    :param fold: Axis names of enclosing loops to fold; every other enclosing loop is an axis

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        # Time-of-flight calibration: the mean raw trace over 500 shots
        with build_program():
            with repeat(500, var="shot"):
                play("readout_drive", square_pulse(duration="1us", amplitude="50mV"))
                trace("readout", "adc", duration="1us", time_of_flight="0ns", mode="average", fold=["shot"])
                wait("readout_drive", duration="1us")
    """
    channel = as_channel_ref(channel)
    validated_duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="trace()")
    validated_tof = _coerce_or_ref(time_of_flight, coerce=as_duration, param_name="time_of_flight", context="trace()")

    op = Trace(
        channel=channel,
        key=key,
        duration=validated_duration,  # type: ignore[arg-type]
        time_of_flight=validated_tof,  # type: ignore[arg-type]
        dtype=dtype,
        unit=unit,
        mode=mode,  # type: ignore[arg-type]
        fold=list(fold),
    )

    context = _current_context("trace()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("trace()")
    _add_to_sequence(context, op)


def compensate_dc(
    *channels: ChannelRefLike,
    duration: Literal["reset", "auto"] | DurationLike | SymbolRefLike | ExprLike,
    max_amp: MagnitudeLike | SymbolRefLike | ExprLike | None = None,
    rise_time: DurationLike | SymbolRefLike | ExprLike | None = None,
    fall_time: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Apply DC offset compensation to one or more channels.

    Each channel plays a square wave sized so its accumulated (integrated) output since its last
    reset returns to a zero average. Accumulation follows the executed path: a play in a branch not
    taken counts nothing, a play in a loop counts once per pass, and a compensation pulse never
    counts. The channels start aligned and end aligned, as between two barriers on all of them.

    Pass ``duration="reset"`` to zero the channels' accumulators without playing anything or
    aligning them, or ``duration="auto"`` with a ``max_amp`` to let the compiler pick, for each
    channel, the shortest duration that stays within it.

    :param channels: Channels to compensate, at least one
    :param duration: Duration of the compensation pulses; ``"auto"``, the shortest duration on the
        target's grid within *max_amp*; or ``"reset"`` to reset the accumulators without playing
        anything
    :param max_amp: Optional cap on each compensation pulse's amplitude. If the ideal amplitude would
        exceed it, only part of the accumulated area is compensated, leaving the rest for a later
        ``compensate_dc()`` call
    :param rise_time: Optional linear ramp-up duration at the start of each pulse
    :param fall_time: Optional linear ramp-down duration at the end of each pulse

    :raises ValueError: If no channel is given, or one is given twice

    Examples

    .. code-block:: python

        from eq1_pulse.builder import build_sequence, compensate_dc, play, square_pulse

        with build_sequence() as seq:
            compensate_dc("p1", "p2", duration="reset")
            play("p1", square_pulse(duration="200ns", amplitude="100mV"))
            play("p2", square_pulse(duration="300ns", amplitude="-40mV"))
            # Bring both gates' accumulated DC offset back to zero, together
            compensate_dc("p1", "p2", duration="200ns", max_amp="150mV")

            # Let the compiler choose each duration, within a 150 mV cap
            compensate_dc("p1", duration="auto", max_amp="150mV")
    """
    channel_refs = [as_channel_ref(channel) for channel in channels]
    validated_duration = (
        duration
        if duration in ("reset", "auto")
        else _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="compensate_dc()")
    )
    validated_max_amp = _coerce_or_ref(max_amp, coerce=as_magnitude, param_name="max_amp", context="compensate_dc()")
    validated_rise_time = _coerce_or_ref(
        rise_time, coerce=as_duration, param_name="rise_time", context="compensate_dc()"
    )
    validated_fall_time = _coerce_or_ref(
        fall_time, coerce=as_duration, param_name="fall_time", context="compensate_dc()"
    )

    op = CompensateDC(  # type: ignore[call-overload]
        channels=channel_refs,
        duration=validated_duration,  # pyright: ignore[reportArgumentType]
        max_amp=validated_max_amp,  # pyright: ignore[reportArgumentType]
        rise_time=validated_rise_time,
        fall_time=validated_fall_time,
    )

    context = _current_context("compensate_dc()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("compensate_dc()")
    _add_to_sequence(context, op)


def discriminate(
    target: str | VariableRefLike,
    source: str | VariableRefLike | ExprLike,
    threshold: ThresholdLike | SymbolRefLike | ExprLike,
    *,
    rotation: PhaseLike | SymbolRefLike | ExprLike = 0,
    compare: ComparisonModeLike = ">=",
    project: ComplexToRealProjectionModeLike = "real",
) -> None:
    """Discriminate a measurement result to a binary outcome.

    This operation applies a rotation, projects complex data to real, and compares
    against a threshold to produce a boolean result.

    :param target: Variable to store the discrimination result (boolean)
    :param source: The record to discriminate -- a complex variable a :func:`record` or
        :func:`measure` wrote -- or a linear combination of records with coefficients known before
        the run, built with :func:`expr`: ``expr(var("a")) - var("b")``
    :param threshold: The threshold, a voltage such as ``"0.5mV"``, or a variable/external reference
    :param rotation: Rotation applied before projection, or a variable/external reference (default: 0).
        The source is multiplied by e^(iθ): with ``project="real"`` the value compared is
        I·cos θ - Q·sin θ, the direction Qblox's thresholding rotation turns
    :param compare: Comparison operator (default: ">="): the outcome is true when
        ``value <compare> threshold`` holds for the projected value
    :param project: Complex-to-real projection mode (default: "real")

    Examples

    .. code-block:: python

        from eq1_pulse.builder import discriminate

        # Simple discrimination with default parameters
        discriminate("bit", "measurement", threshold="0.5mV")

        # With rotation and a strict comparison
        discriminate("bit", "measurement", threshold="0.5mV",
                     rotation="45deg", compare=">")

        # On the magnitude, where a rotation would change nothing
        discriminate("bit", "measurement", threshold="0.5mV", project="abs")
    """
    # Validate variable references
    validated_target = _validate_variable_ref(target)
    validated_source = (
        _validate_or_pass_through(source, param_name="source", context="discriminate()")
        if isinstance(source, Expr | ExprBase)
        else _validate_variable_ref(source)
    )
    validated_threshold = _coerce_or_ref(
        threshold, coerce=as_threshold, param_name="threshold", context="discriminate()"
    )
    validated_rotation = _coerce_or_ref(rotation, coerce=as_phase, param_name="rotation", context="discriminate()")

    op = Discriminate(
        target=validated_target,
        source=validated_source,  # type: ignore[arg-type]
        threshold=validated_threshold,  # type: ignore[arg-type]
        rotation=validated_rotation,  # type: ignore[arg-type]
        compare=compare,  # type: ignore[arg-type]
        project=project,  # type: ignore[arg-type]
    )

    context = _current_context("discriminate()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("discriminate()")
    _add_to_sequence(context, op)


def store(
    key: str,
    source: str | VariableRefLike,
    *,
    mode: StoreMode | StoreModeLiteral | None = None,
    fold: list[str] | tuple[str, ...] = (),
) -> None:
    """Store a variable value for later retrieval.

    This operation stores the value of a variable to persistent storage for analysis after the
    pulse program completes. Every loop enclosing the store is an axis of the result -- named by the
    loop's axis name, outermost first -- unless it is listed in *fold*; nothing is folded
    implicitly. *mode* says how the folded loops are folded, and is given exactly when *fold* names
    one: with nothing folded, each pass fills its own slot.

    :param key: Storage key for retrieving the data: the result's name
    :param source: Source variable to store
    :param mode: How the loops in *fold* are folded: ``"last"``, ``"average"`` or ``"count"`` (of
        true values). Required when *fold* names a loop, and refused when it names none
    :param fold: Axis names of enclosing loops to fold; every other enclosing loop is an axis

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("m", "complex", unit="mV")
            var_decl("s", "bool")
            with repeat(1000, var="shot"):
                measure("readout", result_var="m", duration="1us", amplitude="50mV",
                        integration=full_integration())
                discriminate("s", "m", threshold="0.1mV")

                store("iq", "m", mode="average", fold=["shot"])   # one value: the mean IQ
                store("shots", "s")                               # 1000 values, axis "shot"
    """
    # Validate variable reference
    validated_source = _validate_variable_ref(source)

    op = Store(key=key, source=validated_source, mode=mode, fold=list(fold))  # type: ignore[arg-type]

    context = _current_context("store()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("store()")
    _add_to_sequence(context, op)


def assign(
    target: str | VariableRefLike,
    value: SymbolValueLike | SymbolRefLike | ExprLike,
) -> None:
    """Write a computed value into an already-declared variable.

    :func:`record`'s ``var`` and :func:`discriminate`'s ``target`` each write a variable as a side
    effect of doing something else; ``assign()`` is the general form, with no other effect --
    computing a value and remembering it under a name.

    :param target: The variable to write to. Must already be declared with :func:`var_decl`
    :param value: The value to write: a literal, a variable/external reference, or an expression
        built with :func:`expr`

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        with build_sequence():
            var_decl("count", "int")
            assign("count", 0)

            var_decl("doubled", "int")
            assign("doubled", expr(var("count")) * 2)
    """
    validated_target = _validate_variable_ref(target)
    validated_value = _coerce_or_ref(value, coerce=as_symbol_value, param_name="value", context="assign()")

    op = Assign(target=validated_target, value=validated_value)  # type: ignore[arg-type]

    context = _current_context("assign()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("assign()")
    _add_to_sequence(context, op)


def _measurement_pulse(
    pulse: PulseType | str | PulseRefLike | None,
    duration: DurationLike | SymbolRefLike | ExprLike | None,
    amplitude: AmplitudeLike | SymbolRefLike | ExprLike | None,
    context: str,
) -> PulseType | PulseRef:
    """The pulse a measurement plays: *pulse*, or a square pulse of *duration* and *amplitude*."""
    if pulse is not None:
        if duration is not None or amplitude is not None:
            raise TypeError(f"{context}: give a pulse, or a duration and an amplitude for a square pulse, not both")
        if isinstance(pulse, PulseRef | str) or (isinstance(pulse, dict) and "pulse_name" in pulse):
            return as_pulse_ref(pulse)
        return pulse  # type: ignore[return-value]
    if duration is None or amplitude is None:
        raise TypeError(f"{context}: give a pulse, or a duration and an amplitude for a square pulse")
    return square_pulse(duration=duration, amplitude=amplitude)


def _measurement_channel(channel: Any, context: str) -> ChannelRef:
    if isinstance(channel, tuple):
        raise TypeError(
            f"{context} measures on one inout channel. To play on one channel and record on another, "
            "write a barrier on both, then a play and a record"
        )
    return as_channel_ref(channel)


def measure(
    channel: ChannelRefLike,
    pulse: PulseType | str | PulseRefLike | None = None,
    *,
    result_var: str | VariableRefLike,
    integration: FullIntegration | DemodIntegration,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
    amplitude: AmplitudeLike | SymbolRefLike | ExprLike | None = None,
    scale_amp: float | complex | str | SymbolRefLike | ExprLike | None = None,
    time_of_flight: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Measure: play a pulse and record the response on the same channel, together.

    The window lasts as long as the pulse and opens *time_of_flight* after the pulse starts. The
    channel continues at the end of the pulse, so measurements run back to back with no gap, while
    anything that aligns the channel waits for the window to close
    (:class:`~eq1_pulse.models.channel_ops.Measure` gives the rules). A :func:`play` and a
    :func:`record` on one channel run one after the other.

    :param channel: The channel, which plays and records (``inout``)
    :param pulse: The pulse to play; or leave it out and give *duration* and *amplitude* for a
        square pulse
    :param result_var: Variable to store the measurement result
    :param integration: Integration configuration (use :func:`full_integration` or :func:`demod_integration`)
    :param duration: The square pulse's duration, and so the window's
    :param amplitude: The square pulse's amplitude
    :param scale_amp: Optional amplitude scaling of the pulse
    :param time_of_flight: Delay from the start of the pulse to the start of the acquisition window,
        or :obj:`None` to use the channel's configured time of flight

    Examples

    .. code-block:: python

        from eq1_pulse.builder import (
            build_sequence, measure, pulse_decl, square_pulse, var_decl,
            full_integration, demod_integration
        )

        var_decl("result", "complex", unit="mV")
        with build_sequence() as seq:
            # A square pulse, with full integration
            measure("readout", result_var="result",
                    duration="1us", amplitude="50mV",
                    integration=full_integration())

            # A declared pulse, with demodulation
            pulse_decl("readout_pulse", square_pulse(duration="2us", amplitude="30mV"))
            measure("readout", "readout_pulse", result_var="result",
                    integration=demod_integration(phase="0deg"))
    """
    context = _current_context("measure()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("measure()")

    op = Measure(
        channel=_measurement_channel(channel, "measure()"),
        pulse=_measurement_pulse(pulse, duration, amplitude, "measure()"),
        scale_amp=_validate_or_pass_through(scale_amp, param_name="scale_amp", context="measure()"),  # type: ignore[arg-type]
        var=_validate_variable_ref(result_var),
        integration=integration,
        time_of_flight=_coerce_or_ref(
            time_of_flight, coerce=as_duration, param_name="time_of_flight", context="measure()"
        ),  # type: ignore[arg-type]
    )
    _add_to_sequence(context, op)


def measure_trace(
    channel: ChannelRefLike,
    pulse: PulseType | str | PulseRefLike | None = None,
    *,
    key: str,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
    amplitude: AmplitudeLike | SymbolRefLike | ExprLike | None = None,
    scale_amp: float | complex | str | SymbolRefLike | ExprLike | None = None,
    time_of_flight: DurationLike | SymbolRefLike | ExprLike | None = None,
    dtype: TraceDType = "float",
    unit: TraceUnit = "V",
    mode: TraceModeLike | None = None,
    fold: list[str] | tuple[str, ...] = (),
) -> None:
    """Play a pulse and capture the raw samples of the response on the same channel, together.

    The timing is :func:`measure`'s; the result is :func:`trace`'s, written straight to *key*, with
    the sample times measured from the start of the pulse.

    :param channel: The channel, which plays and records (``inout``)
    :param pulse: The pulse to play; or leave it out and give *duration* and *amplitude* for a
        square pulse
    :param key: The result the samples are written to
    :param duration: The square pulse's duration, and so the window's
    :param amplitude: The square pulse's amplitude
    :param scale_amp: Optional amplitude scaling of the pulse
    :param time_of_flight: Delay from the start of the pulse to the start of the window, or
        :obj:`None` to use the channel's configured time of flight
    :param dtype: ``"float"`` (the default) for a channel with one input, ``"complex"`` for one
        with two (I + jQ)
    :param unit: The voltage unit of the samples: ``"V"`` (the default) or ``"mV"``
    :param mode: How the loops in *fold* are folded: ``"last"`` or ``"average"``
    :param fold: Axis names of enclosing loops to fold; every other enclosing loop is an axis

    Examples

    .. code-block:: python

        from eq1_pulse.builder import *

        # Time-of-flight calibration: the mean raw trace over 500 shots, from the pulse's start
        with build_program():
            with repeat(500, var="shot"):
                measure_trace("readout", key="adc", duration="1us", amplitude="50mV",
                              time_of_flight="0ns", mode="average", fold=["shot"])
                wait("readout", duration="1us")
    """
    context = _current_context("measure_trace()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("measure_trace()")

    op = MeasureTrace(
        channel=_measurement_channel(channel, "measure_trace()"),
        pulse=_measurement_pulse(pulse, duration, amplitude, "measure_trace()"),
        scale_amp=_validate_or_pass_through(scale_amp, param_name="scale_amp", context="measure_trace()"),  # type: ignore[arg-type]
        key=key,
        time_of_flight=_coerce_or_ref(
            time_of_flight, coerce=as_duration, param_name="time_of_flight", context="measure_trace()"
        ),  # type: ignore[arg-type]
        dtype=dtype,
        unit=unit,
        mode=mode,  # type: ignore[arg-type]
        fold=list(fold),
    )
    _add_to_sequence(context, op)


def external_block(
    *positional_channels: ChannelRefLike,
    program: str | None = None,
    channels: dict[str, ChannelRefLike] | None = None,
    params: dict[str, Any] | None = None,
    results: dict[str, str | VariableRefLike] | None = None,
    duration: DurationLike | SymbolRefLike | ExprLike | None = None,
) -> None:
    """Reserve channels for an opaque, externally defined block of operations.

    Two forms are supported for specifying the reserved channels:

    - ``channels={"role": channel, ...}`` when the referenced program distinguishes between the
      channels it uses (e.g. drive vs. readout).
    - Positional channels when roles do not matter. Placeholder role keys are generated
      deterministically as ``"0"``, ``"1"``, ... in argument order.

    :param positional_channels: Channels to reserve when roles do not matter. Mutually exclusive
        with ``channels``
    :param program: Fully qualified reference to the externally defined program supplying the
        block's contents. :obj:`None` is a pure reservation (see :class:`~eq1_pulse.models.ExternalBlock`)
    :param channels: Channels to reserve, keyed by the role each plays in ``program``. Mutually
        exclusive with ``positional_channels``
    :param params: Input arguments passed to ``program``
    :param results: Output bindings: variables ``program`` writes into. Each variable must already
        be declared in an enclosing scope
    :param duration: Total duration. :obj:`None` means *flex*: the duration is whatever ``program``
        naturally takes

    :raises ValueError: If both positional channels and ``channels=`` are given, or if neither is

    Examples

    .. code-block:: python

        from eq1_pulse.builder import build_sequence, external_block, var, var_decl

        with build_sequence():
            var_decl("iq", "complex", unit="mV")

            # Named channel roles, input params, output binding
            external_block(
                program="eq1.cal.measure",
                channels={"drive": "q0", "readout": "q0_ro"},
                params={"amp": "50mV"},
                results={"iq": var("iq")},
            )

            # Positional form when roles do not matter
            external_block("q0", "q1", program="eq1.cal.cz")

            # Pure reservation, no referenced program
            external_block("q1", duration="1us")
    """
    if positional_channels and channels is not None:
        raise ValueError(
            "external_block() cannot accept both positional channels and a channels= mapping. "
            "Use one form or the other."
        )
    if positional_channels:
        resolved_channels: dict[str, ChannelRefLike] = {str(index): ch for index, ch in enumerate(positional_channels)}
    elif channels is not None:
        resolved_channels = channels
    else:
        raise ValueError("external_block() requires at least one channel, either positional or via channels=.")

    # A VariableRef in params is a read, validated the same way external_pulse() validates its params.
    if params is not None:
        params = {
            key: _validate_explicit_variable_ref(value, param_name=f"params['{key}']") for key, value in params.items()
        }

    # results are writes: the target variable must already be declared, exactly as record() enforces for its var.
    if results is not None:
        results = {key: _validate_variable_ref(value) for key, value in results.items()}

    resolved_channels = {role: as_channel_ref(ch) for role, ch in resolved_channels.items()}  # type: ignore[assignment]
    duration = _coerce_or_ref(duration, coerce=as_duration, param_name="duration", context="external_block()")

    op = ExternalBlock(
        program=program,
        channels=resolved_channels,  # type: ignore[arg-type]
        params=params,  # type: ignore[arg-type]
        results=results,  # type: ignore[arg-type]
        duration=duration,  # type: ignore[arg-type]
    )

    context = _current_context("external_block()")
    if not _in_sequence(context):
        raise _not_a_sequence_context("external_block()")
    _add_to_sequence(context, op)
