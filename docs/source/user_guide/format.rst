The 1.0 Program Format
======================

This page states what a 1.0 pulse program means: what a compiler, simulator or other tool reading
one may assume, and what it must refuse. The :doc:`builder_guide` shows how to write a program in
Python, the :doc:`migration` page lists what changed from 0.x, and the committed schema files
(:ref:`format-schema`) carry the grammar. Where this page and the schema both describe a field,
the schema gives its exact wire form and this page its meaning.

Some words are used throughout:

* A **consumer** is a tool that reads a program: a compiler for control hardware, a simulator, a
  converter. A **compiler** is a consumer that lowers a program to a target.
* A **target** is the hardware and its configuration a program is compiled for.
* The **bind step** comes after compilation and before a run: the consumer binds the program's
  arguments (parameters and sweeps) and its external constants.
* To **refuse** a program is to report an error naming what is wrong, and not run it. eq1_pulse's
  own validation refuses everything it can check without a target; a consumer refuses the rest.

.. contents:: On this page
   :local:
   :depth: 1

The Program
-----------

A program, stored, is a JSON document with one object at its root:

.. code-block:: json

    {
      "eq1_pulse": "1.0",
      "channels": {"q1_drive": {"direction": "out"}, "q1_readout": {"direction": "in"}},
      "body": [
        {"var_decl": {"dtype": "complex", "unit": "mV", "name": "iq"}},
        {"set_frequency": {"channel": "q1_drive", "frequency": {"GHz": 5.1}}},
        {
          "play": {
            "channel": "q1_drive",
            "pulse": {
              "pulse_type": "sine",
              "duration": {"ns": 40},
              "amplitude": {"mV": 100},
              "frequency": {"MHz": 50}
            }
          }
        },
        {"barrier": {"channels": ["q1_drive", "q1_readout"]}},
        {
          "record": {
            "channel": "q1_readout",
            "var": "iq",
            "duration": {"us": 1},
            "integration": {"integration_type": "full"},
            "time_of_flight": {"ns": 200}
          }
        },
        {"store": {"key": "iq", "source": "iq"}}
      ]
    }

``eq1_pulse``
    The format's version, ``"MAJOR.MINOR"``. A consumer refuses a major version it doesn't know and
    a minor version newer than its own; a minor version only adds. A program uses the lowest version
    that covers the features it uses.

``channels``
    The configured channels the program uses, each with the direction it needs: ``out``, ``in`` or
    ``inout`` (see `Channels, Lines and Frames`_). An operation naming a channel that isn't
    declared is refused, and so is one whose direction the declaration doesn't allow: a ``play`` on
    an ``in`` channel, a ``record`` on an ``out`` one. A declared channel no operation uses is
    allowed: an external block may reserve it. A channel is always a name: which line and frame
    stand behind it is the channel map's business, so it can't be an external reference.

``durations``
    ``"round"`` (the default, left out of the wire form) or ``"exact"``: what a consumer does with a
    duration off its target's timing grid (see `Time`_). It covers the whole program.

``body``
    The program's operations, run in order. A nested array is a nested sequence. A bare array at
    the root, the top level of a 0.x JSON document, is not a program and is refused, with a message
    saying how to wrap it.

Every operation is an object with a single key, which names it; ``break``, ``continue`` and
``reset_phase`` may also be written as a bare string. Core operation names are identifiers without a
dot. A name with a dot is reserved for operations from separately installed packages, which a later
version adds; 1.0 refuses one.

.. _format-schema:

The Schema
----------

``python -m eq1_pulse.schema`` writes the two committed schema files, and ``--check`` fails when
either is stale:

* ``schema/eq1_pulse.schema.json``: a JSON Schema (draft 2020-12) whose root is the program object,
  with ``$id`` ``urn:eq1-pulse:document:1.0``.
* ``schema/eq1_pulse.openapi.json``: OpenAPI 3.1 with the same definitions, and a named
  ``PulseProgram`` schema for an API to reference.

Both also define ``ProgramArguments``, what a program is invoked with (see `Values`_).

Both are deterministic, so a tool can pin one by commit. The discriminators are the operation keys,
the expression tags, ``pulse_type`` and ``integration_type``. Three marks on fields carry meaning
that a type alone can't:

``x-eq1-resource``
    The field names a resource: ``channel`` (a timeline) or ``stream`` (a result key, whose save
    order is the stream's order). A compiler knows from these alone which operations it must keep
    in order.

``x-eq1-dimension``
    The quantity's physical dimension: ``time``, ``frequency``, ``voltage``, ``angle`` or ``none``,
    on every branch of the field's type, so a compiler converts each value to its own units.

``x-eq1-stage``
    When the field's value may be known: ``compile``, ``bind`` (from the arguments and external
    constants, before the run) or ``run``. A consumer may support fewer stages than a field allows,
    and refuses a program that needs one it lacks.

Channels, Lines and Frames
--------------------------

* A **channel** is a timeline: it plays or records one thing at a time. On Qblox it is a sequencer,
  on QUA an element. Operations name channels.
* A **line** is the physical output or input a channel uses: a Qblox port, a QUA controller port.
  Several channels may use one line, and their plays are summed on it.
* A **frame** is frequency and phase state: a Qblox clock, a QUA oscillator. Each channel has one.

The channels are configured outside the program, in the target's channel map: which line and frame
stand behind each channel name, which channels share a frame, and each line's local oscillator. A
program only names the configured channels it uses, so its meaning is relative to the channel map
it is compiled against, as it is relative to its calibration values. A compiler checks the
program's channels against the map before anything else.

Channels share a frame only where the channel map says so. A frame operation acts on the frame of
the channel it names, so on every channel sharing it, and is a barrier across those channels:
sharing a frame costs a synchronisation, so it is something a program asks for.

Values
------

**Quantities** are written as an object with one key, the unit: ``{"mV": 410}``. The units are:

==========  ==============================================================
Dimension   Units
==========  ==============================================================
time        ``s``, ``ms``, ``us``, ``ns`` and ``ps``; ``ns`` and ``ps`` take integers
frequency   ``Hz``, ``kHz``, ``MHz``, ``GHz``
voltage     ``V``, ``mV``; a complex voltage is a pair, ``{"mV": [3, -1]}``
angle       ``rad``, ``deg``, ``turns``, ``half_turns``
==========  ==============================================================

**Declarations** name the values a program reads and writes. Each states a ``dtype`` (``bool``,
``int``, ``float`` or ``complex``), an optional ``unit``, and an optional ``shape`` for an array:

* ``var_decl``: a variable, written by the program. A stored array variable also names its own
  axes, ``axes``.
* ``param_decl``: a parameter, supplied by the caller for each run, with an optional ``default``
  and ``limits``.
* ``extern_decl``: an external constant, read from the target's calibration at the bind step, under
  a dotted name such as ``q1.f01`` (the grammar is below).
* ``sweep_decl``: a sweep, a list the caller supplies; ``sweep_group`` groups sweeps that advance
  together.
* ``pulse_decl``: a named pulse, played by reference as ``{"pulse_name": "x90"}``.

An external constant's name is a path:

.. code-block:: text

    external_symbol ::= first ( "." segment )*
    first           ::= identifier ( "[" integer "]" )?
    segment         ::= ( identifier | integer ) ( "[" integer "]" )?

``integer`` is ASCII digits. A name is kept exactly as written: ``qubits.0`` and ``qubits[0]`` are
different strings, and so are ``qubits.0`` and ``qubits.00``. The exact meaning of the string is
implementation-defined.
:func:`~eq1_pulse.utilities.external_symbol.split_external_symbol` is a reference implementation,
provided as an example.

A declaration holds from where it is written to the end of the sequence it is in, including the
nested sequences, branches and loop bodies inside it. One written in a nested body ends with that
body, and may shadow an outer declaration of the same name while it lasts.

A loop binds its own variables for its body: a ``repeat``'s counter and a ``for``'s variables. A
``var_decl`` may give a ``for``'s variable its ``dtype`` and ``unit``. The loop's variable exists
only in its body, and a write to its name there, as by ``assign`` or ``record``, writes that
variable. The loop doesn't write the declared variable, which keeps the value it had before, or
none: it doesn't hold the loop's last value.

Reading a variable, parameter, external constant or sweep, or playing a named pulse, where none is
declared is refused, and so is writing to an undeclared variable.

**References.** A variable or a parameter is read as ``{"var": "amp"}``, an external constant as
``{"ext": "q1.f01"}``, and a sweep, only as a loop's items, as ``{"sweep": "vg"}``. A field typed as
a bare variable name, such as ``record``'s ``var``, holds the name itself.

**A named pulse is a definition.** A ``pulse_decl`` reads the variables in its pulse where it is
written, with the values they have there. A play of it uses those values, whatever was assigned
since, so a later assignment doesn't supply a value that was missing either. A declaration in a
loop's body reads its variables again on every pass. What should vary from play to play goes into
the play: its ``scale_amp``, or the pulse itself in place of a name.

**Sweeps are contracts.** A sweep declaration states a list-valued argument the caller supplies,
and only a ``for`` loop consumes it; a sweep read anywhere else is refused. A declared sweep that no
loop iterates is refused, naming it. A sweep may be iterated by several loops, each its own axis. A
program describes one run: looping over runs is the caller's business.

**Arguments.** :class:`~eq1_pulse.models.arguments.ProgramArguments` is the invocation contract:
the parameters and the sweeps a caller supplies, the sweeps nested as the caller believes the
program nests them. A compiled program binds them without recompiling where its target allows: an
affine sweep as a start and a step, an array as a table. A ``for`` loop with ``unroll`` is the
exception (see `Control Flow`_). :func:`~eq1_pulse.utilities.check_arguments.check_arguments` is
the bind-time check of arguments against a program.

Expressions
-----------

A field that takes a reference also takes an expression: arithmetic, comparisons, boolean
connectives and function calls over literals and references. eq1_pulse records the tree and never
evaluates it. When a value may be known is each field's ``x-eq1-stage`` (see `The Schema`_):
literals, parameters and external constants are known by the bind step, and variables, loop
variables and sweep items only at run time. A consumer evaluates the tree as it chooses: folding at
compile time what it knows then, binding at the bind step, or computing at run time.

**Types** follow the declarations of what an expression reads. Refused: an ordering comparison
(``<``, ``<=``, ``>``, ``>=``), ``min`` or ``max`` on a complex value; a complex condition; a
``switch`` value that isn't integer-valued. ``real``, ``imag`` and ``abs`` of a complex value are
real; ``conj`` and ``exp`` of one are complex.

A complex value is also refused where only a real one makes sense: in any field with an
``x-eq1-dimension`` other than an amplitude, such as a ``threshold``, a duration or ``scale_cos``;
in a ``play``'s ``cond``; and as what a variable that isn't ``complex`` is assigned or iterates.
An amplitude and ``scale_amp`` take complex values. A demodulated ``record`` or ``measure`` writes a
``complex`` variable, and a ``discriminate`` writes a ``bool`` one.

**Dimensions** are checked leniently. An expression's dimension follows its quantity literals and
the units of the declarations it reads. ``+``, ``-``, ``%``, a comparison, ``min`` and ``max`` are
refused where both operands have known dimensions that differ, and so is a value whose dimension
differs from its field's ``x-eq1-dimension``, or an ``assign`` to a variable declared in another
dimension. A bare number, or a value declared without a unit, has no dimension and combines with
anything. ``*`` and ``/`` are not checked. A ``for``'s variable declared without a unit, or not
declared, takes its sweep's unit.

**Units** of one dimension convert into one another. A value keeps its physical size when it goes
into a variable declared in another of them, by ``assign`` or as a ``for``'s item: 5 ns in a
variable declared in ``us`` is 0.005. So do operands in different units of one dimension, in ``+``,
``-``, ``/``, ``%``, a comparison, ``min`` and ``max``: 1 us equals 1000 ns, and 1 us / 1 ns is
1000. Only the units in the table of quantities convert; any other unit string has no dimension, so
nothing converts it.

The format doesn't define yet which unit a bare number takes beside or in place of a quantity, what a
variable declared without a unit holds, or what happens when an ``int`` or ``bool`` variable is given
a value it can't hold, such as a fraction.

None of this applies to :func:`~eq1_pulse.utilities.check_arguments.check_arguments`, which compares
a supplied unit with the declared one as written and never converts.

The functions are ``min``, ``max`` (at least two operands), ``abs``, ``sqrt``, ``sin``, ``cos``,
``tan``, ``exp``, ``log``, ``real``, ``imag`` and ``conj``. The expression wire forms are listed in
:doc:`/examples/expression_examples`.

Time
----

Operations on one channel run one after another, each starting when the previous one ends;
operations on different channels run independently until something aligns them: a ``barrier``, a
loop, a strict block, a frame operation on a shared frame, or a ``reset_phase``, ``dc_comp`` or
external block over several channels. An acquisition's window opens a time of flight after the operation starts and stays open
that long after the channel moves on, and whatever aligns the channel waits for it to close (see
`Acquisition`_). A ``wait`` on several channels doesn't align them: each starts its wait when it
can. No path is padded to the length of another: an
``if`` whose branch is skipped, a ``switch`` case not taken and a loop left early take only the
time of the path that runs. Where a target can't skip outright, a compiler may leave a residual on
the skipped path, a few nanoseconds per skipped instruction, so a longer body leaves more (Qblox's
conditional execution turns each skipped instruction into a wait of at least 4 ns), and reports
it, naming the conditional.

**A loop aligns its channels.** The channels of a loop (a ``repeat``, ``for``, ``while`` or
``unrolled``) are all those an operation in its body uses, one in a nested loop or in a branch not
taken included; for an ``unrolled``, in any of its bodies.

* Every pass starts as after a barrier on the loop's channels, and the loop ends with one, even if no
  pass ran: what follows it on any of them starts when the last of them is done.
* A ``continue`` ends the pass where it is written, and a ``break`` the loop. The operations before it
  run to their end, and the channels then align as after any other pass.
* ``unroll`` changes none of this: it is how a compiler writes the loop, not what the loop means.
* Channels the loop doesn't use aren't held up. What is written on them before or after the loop runs
  alongside it, and so do two loops in a row that share no channel.

Channels that should loop independently of each other therefore need a loop each.

**A result can't be used before the target delivers it.** An operation that depends on a measured
result -- a branch on it, a ``play`` whose ``cond`` reads it -- starts no earlier than the result
reaches the hardware that acts on it. A compiler delays the operation by that latency and reports
the delay, naming the operation. Inside a strict block neither the residual nor the delay is
allowed: the program writes the waits itself.

**Durations keep their units**, and a consumer puts each on its target's *timing grid*: the
resolution at which operations start (1 ns on Qblox, 4 ns on QUA). That grid is neither the sample
grid a waveform is computed on nor a minimum instruction length.

* With ``"durations": "round"``, each duration that places something on the timeline (a ``wait``, a
  ``record`` or ``trace``, a time of flight, a frame change's ``duration``) is rounded on its own to
  the nearest grid point, a tie away from zero, and the consumer reports how far it rounded.
  Identical operations stay identical.
* A played pulse is sampled as written: :math:`T f_s` samples, rounded the same way, for a duration
  :math:`T` and a sample rate :math:`f_s`. It plays exactly those samples, padded with zeros to the
  next grid point: never stretched, compressed or cut, so its shape and area are as written. A
  shape parameter (a rise, fall or ramp time, an external pulse's time parameters) is sampled with
  it, not placed on the grid.
* With ``"durations": "exact"``, a duration off the grid is refused, a pulse whose samples don't
  fill whole grid steps included.
* An operation shorter than the target's minimum instruction length (4 ns on Qblox, 16 ns per pulse
  on QUA) is merged into a neighbour where that moves no point in time. Otherwise it is lengthened
  and reported under ``"round"`` outside a strict block, and refused under ``"exact"`` or inside a
  strict block. Nothing is lengthened without a report.
* A duration is checked when it becomes known: a literal by the compiler, a parameter or an
  external constant at the bind step. A duration known only at run time is rounded the same way by
  the compiled program (on QUA, ``(t + 2) // 4``); under ``"exact"`` the compiler warns that it
  can't check it.
* One rule for ties, away from zero, holds everywhere: in a compiler's rounding, in sample counts
  (:func:`~eq1_pulse.pulse_functions.sample_count`), and in eq1_pulse's own ``Time.ns`` and
  ``Time.ps``.

**Unbounded durations are allowed.** A ``while`` loop without ``max_passes`` and a
``wait_for_trigger`` have no upper bound on their duration, and need none. A compiler refuses one only where its target needs a bound
and none is stated, naming it. Whether a run ends is the consumer's concern: it runs programs with
a timeout.

Strict Blocks
-------------

``{"strict": {"body": [...]}}`` runs its body without gaps. The block's channels, every channel an
operation inside it uses, start together, as after a barrier on all of them. Each channel's
operations then run back to back: a consumer inserts no time inside the block, moves nothing into
or out of it, and refuses the program, naming the block, the channel and the operation, rather than
add a gap. Any operation may sit inside, and strict blocks nest, an inner one adding nothing. For
the result rules, a strict block is neither a loop nor a branch. A strict block inside a loop says
nothing about the time between passes; for passes without a gap, the loop goes inside the block.

Strict is about gaps, not rounding: durations inside the block are rounded as the program's
``"durations"`` says. Rounding keeps every coincidence, though. Two points in time that coincide as
written (on two channels, or a measurement's pulse and its window) still coincide after rounding
and padding, or the consumer refuses, naming them; a point that depends on a run-time value counts
as kept only when both sides are the same expression. Inside a strict block, a consumer also
refuses:

* an operation shorter than its target's minimum that it cannot merge without moving a point;
* a ``barrier``, a ``reset_phase`` or ``dc_comp`` over several channels, or the start of a loop's pass
  or its end, unless the channels have already reached the same point: the channels of a loop inside
  the block take equally long in each pass, as written;
* an operation whose realisation needs time the program doesn't give it, such as a frame change a
  target can't apply for free; a ``duration`` covering the cost makes it legal;
* a branch whose paths differ in length as written. With the paths made equal by explicit
  ``wait`` operations, a consumer runs the branch at that length, leaving no residual;
* an operation that depends on a result before the target delivers it. A ``wait`` covering the
  latency, written before the operation, makes it legal;
* an operation an acquisition's open window would delay (see `Acquisition`_), the end of a loop
  pass or a branch included. A ``wait`` with ``"duration": "stretch"``, or one covering the rest of
  the window, written before it, makes it legal.

Operations on Channels
----------------------

``play``
    ``channel``, ``pulse`` (a pulse, or a ``pulse_decl`` by reference), an optional ``scale_amp``
    (a factor on the amplitude) and an optional ``cond`` (a boolean: the pulse is played only when
    it holds). Needs an ``out`` channel.

``wait``
    ``channels`` and ``duration``: each channel idles for the duration, starting as soon as it can;
    it doesn't align them. ``barrier`` and then ``wait`` is OpenQASM's multi-channel ``delay``. A
    ``duration`` of ``"stretch"`` waits until an acquisition's open window on the channel closes, and
    takes no time where none is open (see `Acquisition`_).

``barrier``
    ``channels``: each waits until all of them have reached the barrier.

``wait_for_trigger``
    ``channel``: the channel's timeline waits until a digital trigger line goes high. It isn't a
    barrier; combine it with one to make several channels wait.

``record``
    ``channel``, ``var``, ``duration``, ``integration`` and an optional ``time_of_flight`` (see
    `Acquisition`_). Needs an ``in`` channel.

``trace``
    ``channel``, ``key``, ``duration`` and optional ``time_of_flight``, ``dtype``, ``unit``,
    ``mode`` and ``fold`` (see `Acquisition`_).

``measure``
    ``channel``, ``pulse``, ``var``, ``integration`` and optional ``scale_amp`` and
    ``time_of_flight``: a pulse played and recorded together, the window as long as the pulse (see
    `Acquisition`_). Needs an ``inout`` channel.

``measure_trace``
    ``channel``, ``pulse``, ``key`` and optional ``scale_amp``, ``time_of_flight``, ``dtype``,
    ``unit``, ``mode`` and ``fold``: a pulse played and traced together, timed as a ``measure``.
    Needs an ``inout`` channel.

``dc_comp``
    DC compensation (see `DC Compensation`_).

``external_block``
    An opaque block reserving channels (see `External Blocks`_).

The frame operations are described under `Frames`_. A measurement, the builder's ``measure()``, is
one ``measure`` operation: the pulse and its acquisition together (see `Acquisition`_).

Pulses
------

A pulse is an object with ``pulse_type``, a ``duration`` and, except for a trigger, an
``amplitude``. The amplitude is a voltage, complex where a phase is wanted, and it scales the
pulse's shape. Every pulse is played over the channel's carrier (see `Frames`_).

``square``
    A constant ``amplitude``, with optional linear ``rise_time`` and ``fall_time`` inside the
    duration: together they may not exceed it. :ref:`Sampling <format-sampling>` says where the ramps'
    samples lie.

``step``
    A level the channel holds afterwards: ``amplitude`` is absolute, the level after the step, and
    a channel holds 0 before its first step. With ``ramp_time`` the channel ramps linearly, inside
    the step's ``duration``, from the level it holds to ``amplitude``; a ramp to zero is a step to 0
    with a ``ramp_time``. The level may be a run-time value. The ramp is sampled as a ``square``'s.

``sine``
    A complex envelope, also used for chirps from ``frequency`` to ``to_frequency``. With amplitude
    :math:`A`, duration :math:`T`, frequencies :math:`f_0` and :math:`f_1` (:math:`f_1 = f_0`
    without ``to_frequency``), its samples are

    .. math::

        s(t_k) = A \exp\left(i 2\pi \left(\frac{f_1 - f_0}{2T} t_k + f_0\right) t_k\right),
        \qquad t_k = k / f_s,\ k = 0 \ldots N - 1,

    with :math:`N = T f_s` rounded to the nearest, a tie away from zero. The phase is 0 at
    :math:`t = 0`. Each frequency is relative to the carrier, a sideband: it may be negative, and
    must satisfy :math:`|f| \le f_s / 2`.

``arbitrary``
    Normalised ``samples``, real or complex, scaled by the amplitude. They lie at
    :math:`i T / n` for :math:`n` samples, or at ``time_points`` (normalised, increasing, within 0
    to 1) times the duration. A consumer resampling them interpolates as ``interpolation`` says:
    ``linear`` (the default), ``nearest`` (a tie going to the earlier sample), ``previous`` or
    ``cubic`` (a natural spline), and holds the last value past the last sample.

``external``
    A ``function``, named by a dotted identifier, and its ``params``. The function computes a
    normalised envelope, real or I/Q, from the params, the duration and the sample period the
    consumer asks for. Every sample's magnitude (an I/Q sample's complex magnitude) is at most 1; the
    ``amplitude``, the reference amplitude, usually the peak, scales it. A params value is passed as written: a time is written
    as a quantity, ``{"ns": 40}``. A function registered with eq1_pulse
    (:func:`~eq1_pulse.pulse_functions.register_pulse_function`) has its params checked against the
    dimensions it declares; a name not registered is accepted, for the target to resolve.

``trigger``
    A digital trigger line held high for the ``duration``; it has no amplitude, and nothing persists
    past it.

.. _format-sampling:

**Sampling.** :func:`~eq1_pulse.pulse_functions.sample` is the reference for a pulse's samples: an
external pulse's from its registered function, a sine pulse's from its formula, a square or step
pulse's with its ramps, and an arbitrary pulse resampled by its interpolation. One rule holds for every consumer: a normalised sample whose
magnitude rounds past 1 by at most :math:`10^{-9}` is clipped to exactly 1, keeping its sign or
phase, and one further past 1, or one that isn't finite, is refused. A full-scale complex sinusoid
lands a rounding step past 1 at some samples, so the clipping matters. A consumer that applies the
amplitude itself, as a gain known only at run time or rescaled to each output's full scale,
samples a copy of the pulse with an amplitude of 1 V: its samples are the normalised envelope.

**A linear ramp is sampled in the middle of each sample's interval.** This holds for the
``rise_time`` and ``fall_time`` of a ``square`` or a ``dc_comp`` and for a ``step``'s ``ramp_time``:
sample :math:`k` of the pulse has the value the pulse has at :math:`t = (k + 1/2) / f_s`. Where that
is exactly the pulse's end, as for the last sample of 2.5 ns at one sample per nanosecond, it is the
value just before the end: a pulse without a ``fall_time`` plays its full amplitude there. A rise of
:math:`n` whole samples to an amplitude :math:`A` is

.. math::

    s_i = A \, \frac{i + 1/2}{n}, \qquad i = 0 \ldots n - 1,

and a fall the same samples in reverse. The area of such a ramp is exactly :math:`A T / 2` for a ramp
time :math:`T`, so a compensation computed from the durations cancels what was played. The area of a
ramp that isn't a whole number of samples differs slightly from that, so its compensation is computed
from the samples. A ``step``'s ramp runs from the level :math:`L` the channel holds:
:math:`L + (A - L)(i + 1/2) / n`.

Frames
------

A frame is a carrier, running at the frame's frequency, and a phase offset over it.

* ``set_phase`` sets the offset over the running carrier; ``shift_phase`` adds to it.
  ``set_phase`` to 0 zeroes the offset and leaves the carrier running. Neither touches the carrier.
* ``set_frequency`` sets an absolute frequency, such as the qubit's: the compiler subtracts the
  line's local oscillator, read from the channel map. ``shift_frequency`` changes it by a
  difference. A frequency change is continuous: the carrier's phase carries over.
* ``reset_phase`` resets the frames of the channels it names, every declared channel when it names
  none, aligning them as at a barrier: from it, the carrier's phase and the offset are both 0. A
  ``set_phase`` or ``shift_phase`` after it sets the offset from 0, so the two give the same
  offset. A per-shot reset is a ``reset_phase`` at the top of the shot loop.

.. code-block:: json

    {"reset_phase": {"channels": ["q1_drive", "q1_readout"], "duration": {"ns": 4}}}

**When a frame change applies.** A frame change takes no time in the program. It is held until the
next ``play``, ``record`` or ``measure`` on a channel of its frame, and applied there; a
``record`` demodulates with the frame, so it sees the change. Changes held to the same play apply in
the order written: a reset first, then a ``set_phase`` or ``shift_phase`` written after it. A
``wait`` leaves a channel idle and applies no held change; a ``play`` of a zero-amplitude pulse is a
play, and applies them. A compiler may apply a ``shift_phase`` sooner, while nothing on the frame is running. ``set_phase`` and ``shift_phase`` may
be written anywhere. ``set_frequency`` and ``reset_phase`` are refused while a ``play`` or
``record`` on a channel of the frame is still running, an acquisition's open window included. In a
run-time branch with no play after it, a held ``set_phase`` or ``set_frequency`` is carried in a
run-time variable to the next play: that is allowed, at that cost, which a compiler may warn about.

**A frequency change counts from its own point in time.** A compiler that applies it at the next
play corrects the carrier's phase as if it had been applied where it is written, unless a
``reset_phase`` on the frame follows it before that play: the reset restarts the carrier at that
play, at the new frequency, so no history is left to correct. Where the delay to the next play is
known only at run time (a swept or computed wait, a run-time branch, a ``while`` loop between
them), the correction would have to be computed by the running program: a 1.0 compiler refuses that
held change, naming it, and suggests a ``duration`` or a ``reset_phase`` before the play.

**With a duration.** ``set_frequency``, ``shift_frequency`` and ``reset_phase`` take an optional
``duration``. With one, the change is applied at its own point in time and occupies that time on
its channels; a compiler that needs longer refuses. Without one, a ``reset_phase`` is held like the
other changes, and each carrier starts at 0 with the next play or record on its frame, which costs
nothing on a target that resets at a play (Qblox's ``reset_ph``; QUA's ``reset_if_phase``, with
``reset_frame``). Channels whose carriers start at the same instant are in phase with each other.

.. code-block:: json

    {"set_frequency": {"channel": "q1_drive", "frequency": {"GHz": 5.1}, "duration": {"ns": 8}}}

**Initial state.** A program starts with each frame at the frequency the channel map gives it, an
offset of 0 and its carrier reset. Within a run nothing is reset implicitly: shots are loops in the
program, and frames carry over between their passes. Nothing carries over between runs or
programs. A frame change inside a conditional follows the path it is written on.

Acquisition
-----------

**A recorded value is a mean.** A ``record``'s result is the mean of its samples over its window,
demodulated with the frame for ``{"integration_type": "demod"}`` (which also takes an optional
``phase``, ``scale_cos`` and ``scale_sin``), not their sum. It is a voltage in the variable's
declared unit, and a ``discriminate`` threshold is a voltage too. A consumer returns results in
their declared units, and records for each result a scale factor combining the window length, the
hardware's own scaling and the unit conversion.

**Acquisition windows.** Every acquisition -- a ``record``, ``trace``, ``measure`` or
``measure_trace`` -- has a window that opens ``time_of_flight`` after the operation starts (left
out, the channel's configured value) and lasts its ``duration``, a measurement's being its pulse's.
The channel continues when the duration has passed, so acquisitions on it run back to back with no
gap, while the window stays open, hidden, for up to its time of flight:

.. code-block:: text

    time of flight 200 ns, windows of 1 us
    measure, measure:  pulse    [0 ----- 1000][1000 ----- 2000]
                       window       [200 ----- 1200][1200 ----- 2200]
    record, record:    channel  [0 ----- 1000][1000 ----- 2000]
                       window       [200 ----- 1200][1200 ----- 2200]

Whatever aligns the channel waits for the window to close: a ``barrier``, a frame change on its
frame (delaying the play the change is held to), a ``reset_phase``, ``dc_comp`` or external block
over it, and every control-flow boundary: a loop, conditional or ``unrolled`` block is entered with
no window open on its channels, and each of its passes, branches and bodies ends with none. A ``play`` or a
``wait`` on the channel doesn't wait for it; a ``wait`` with ``"duration": "stretch"`` waits
exactly until it closes.

On the channel, the next window opens no earlier than the open one closes. Each window opens at its
own operation's start plus that operation's time of flight, so back to back the times of flight set
the gap exactly: with equal ones the windows meet, with no gap; when the second is longer, the
windows are the difference apart; when it is shorter, the second operation starts the difference
late, so that its window opens as the first closes.

Some targets can't start an acquisition at the same instant as a play, so a ``measure`` or
``measure_trace`` needs a time of flight above 0 there. They treat a time of flight of 0 as an
operation shorter than their minimum (see `Time`_): raised to the minimum and reported under
``"round"``, refused under ``"exact"`` or inside a strict block. A ``record`` or ``trace`` takes a
time of flight of 0.

Some targets are stricter: the time of flight is part of the channel's configuration, so it is the
same for every acquisition on the channel throughout a run, known before the run, and has a
minimum. They refuse a program that gives one channel's acquisitions different times of flight,
one known only at run time, or one below their minimum. A program meant for every target leaves
``time_of_flight`` out and lets the channel's configured value apply.

**A measurement plays and records together.** On one channel a ``play`` and a ``record`` run one
after the other, so a pulse and the acquisition of its response are one operation, ``measure``, on
an ``inout`` channel; ``measure_trace`` is the same with a ``trace``'s result. The pulse starts with
the operation and the window lasts as long as the pulse: a ``record`` is a ``measure`` that plays
no pulse. A window of another length or offset is a ``play`` on one channel and a ``record`` on
another, aligned by a ``barrier``.

.. code-block:: json

    {"measure": {"channel": "q1_readout", "pulse": {"pulse_name": "readout_pulse"}, "var": "iq",
                 "integration": {"integration_type": "demod"}}}

**Directions.** The frame is the reference: a tone that leads the frame by an angle :math:`\alpha`
records at :math:`+\alpha`, so raising the frame's phase by :math:`\theta` turns the record by
:math:`-\theta`, and a tone played and recorded on the same frame keeps its record. A rotation
of a result turns the other way, by :math:`+\theta`, multiplying it by :math:`e^{i\theta}`: the
``phase`` of a demodulation, and the ``rotation`` of a ``discriminate``. Qblox's thresholding
rotation turns the same way, so a ``rotation`` maps onto it unchanged.

**A trace writes its result.** A ``trace`` captures the raw samples of a channel's input straight
into the result ``key``, with no variable:

.. code-block:: json

    {
      "trace": {
        "channel": "q1_readout",
        "key": "adc",
        "duration": {"us": 1},
        "time_of_flight": {"ns": 200},
        "mode": "average",
        "fold": ["shot"]
      }
    }

``dtype`` is ``float`` (one input, the default) or ``complex`` (two, I + jQ), and a target refuses a
channel that doesn't match. ``unit`` is a voltage, ``V`` by default. The result's own axis is
``sample``, after the loop axes; its coordinates are the sample times, from the start of the trace,
so they carry the time of flight, the target's window offset and its sample period. No enclosing
loop's axis may take that name, and no key is both stored and traced. Every trace of one key is the
same operation apart from where it sits. A target with one scope memory folds every loop around a
trace, and all traces on that scope write one key: traces of that key on mutually exclusive paths
count as one acquisition.

**Discrimination.** ``discriminate`` writes a ``bool`` ``target`` from a ``source``: a record, or a
linear combination of records with coefficients known at compile time, and nothing more general.
The source :math:`z = I + iQ` is turned by ``rotation`` :math:`\theta` (0 by default), giving
:math:`z e^{i\theta}`; projected to a real value by ``project``: ``real``, the default, is
:math:`I\cos\theta - Q\sin\theta`, ``imag`` is :math:`I\sin\theta + Q\cos\theta`, and ``abs``
ignores the rotation; and compared with ``threshold`` by ``compare`` (``>=``, the default, ``>``,
``<=`` or ``<``). There is no phase projection: an angle wraps around, so one threshold can't say
which side of the circle is true.

Control Flow
------------

Every loop aligns the channels its body uses, at the start of each pass and at its end (see `Time`_).

``repeat``
    ``{"repeat": {"count": n, "var": "shot", "body": [...]}}``. ``var`` is required: an integer
    counter from 0 to ``n - 1`` that expressions can read.

``for``
    ``{"for": {"var": ..., "items": ..., "body": [...]}}``. The items are a list, a range, a linear
    space, a sweep (``{"sweep": "vg"}``) or a transform of one, or ``{"count": n}``, the positions
    0 to ``n - 1`` (often a sweep's positions, ``n`` its length). Several
    variables over several iterables advance in lock-step, and then ``axis`` is required. ``order``
    is ``linear`` (the default) or ``zigzag`` (``0, N-1, 1, N-2, ...``): order belongs to execution,
    the stored data follows the grid, and the consumer puts a zigzag axis back in grid order.
    ``unroll`` has the compiler write one copy of the body per item, each seeing its item as a
    compile-time constant; its items are then fixed at compile time, and rebinding them recompiles.

``unrolled``
    ``{"unrolled": {"axis": ..., "values": [...], "bodies": [[...], ...]}}``: one body per value, run
    in order, the values (any JSON scalars) its coordinates. It is how a Python loop at build time
    stays one axis.

``if``
    ``{"if": {"cond": ..., "body": [...], "else": [...]}}``. The condition is a literal boolean, a
    reference, a comparison or a boolean connective. An ``elif`` is an ``if`` standing alone in the
    ``else`` body.

``switch``
    An integer-valued ``value``, and cases each matching one or more integer literals; a literal
    appears in one case only, there is no fall-through, and ``default`` is optional. It is timed as
    an ``if`` chain, taking only the time of the case that runs:

    .. code-block:: json

        {
          "switch": {
            "value": {"var": "m"},
            "cases": [
              {"match": [0], "body": []},
              {"match": [1, 2], "body": [{"wait": {"channels": ["q1_drive"], "duration": {"ns": 20}}}]}
            ],
            "default": [{"wait": {"channels": ["q1_drive"], "duration": {"ns": 40}}}]
          }
        }

``while``
    ``{"while": {"cond": ..., "axis": ..., "max_passes": n, "body": [...]}}``, ``axis`` required.
    ``max_passes`` is optional, known before the run (a literal, a parameter or an external
    constant), and a hard stop: the loop ends after that many passes even if its condition still
    holds. A compiler uses it where a bound helps, and refuses only where its target needs one and
    none is stated.

``break`` and ``continue``
    The bare tags ``"break"`` and ``"continue"`` act on the innermost ``for``, ``repeat`` or
    ``while``. One outside every loop is refused, and so is one whose innermost loop is an
    ``unrolled``.

**Branches fixed before the run.** A conditional whose condition reads no variable, loop variable
or sweep (only literals, parameters and external constants) is decided at the bind step, so its
branches never meet in one run. A ``switch`` whose value is fixed before the run is the same.

Results
-------

``{"store": {"key": ..., "source": ..., "mode"?: ..., "fold"?: [...]}}`` writes a variable's value
to a result ``key``. The program declares each result's axes, their order and its unit; the shape
is the compiler's output.

* **Every loop is an axis.** Each loop enclosing a store (a ``for``, a ``repeat``, a ``while``, an
  ``unrolled``) is an axis of its result, unless the store lists it in ``fold``, by its axis name.
  Nothing is folded implicitly. Axes follow the nesting order, outermost first; a store inside no
  loop stores one value.
* **Every loop has a name.** A loop's ``axis`` defaults to its single variable, and is required on a
  ``for`` over several variables and on a ``while``. An axis name may equal a variable's name only
  when it is that loop's own variable, and the axis names along a store's enclosing loops are
  unique. ``fold`` naming a loop that doesn't enclose the store is refused.
* **Modes.** ``mode`` is given exactly when ``fold`` names a loop: ``last``, ``average`` or
  ``count`` (the number of true values) say how the folded passes combine. With nothing folded,
  each pass fills its own slot.
* **What must be folded.** A buffered loop's length must be known by the bind step. A loop whose
  length is known only at run time must be folded, and so must a ``while`` loop and a loop a
  ``break`` or ``continue`` may leave early. The mean of a folded loop left early is over the
  passes executed.
* **Array variables.** A stored array variable's own axes, named by its declaration, come after the
  loop axes.
* **One key, several paths.** One key may be stored from mutually exclusive paths (the branches of
  an ``if``, the cases of a ``switch``) and from the bodies of an ``unrolled``, each body counting as
  one pass. Every store of one key has the same source type and shape, mode, folds and loops (the
  same lengths and coordinates, as written), and stores at most once per pass. Under a buffered
  axis, a path that doesn't store the key is refused: there is no fill value. Under a folded loop,
  a store on some paths folds only the passes that stored, and the consumer reports how many
  contributed. In an ``unrolled``, a key stored in every body has its axis, a key stored in exactly
  one body has none, and a key stored in some bodies but not all is refused.
* **Branches fixed before the run** are each checked as if they were the only one: the stores of
  one key may differ between them, a store under one is taken on every pass or on none, and a key
  stored only under one may be missing from a run's results.

A consumer records each result's shape (each axis's name, size, order and coordinates), how many
passes contributed, and its scale factor. A size is a number, or the length of a bound argument.

.. code-block:: json

    {
      "eq1_pulse": "1.0",
      "channels": {"p1": {"direction": "out"}, "q1_readout": {"direction": "in"}},
      "body": [
        {"sweep_decl": {"name": "vg", "dtype": "float", "unit": "mV"}},
        {"var_decl": {"dtype": "float", "unit": "mV", "name": "v"}},
        {"var_decl": {"dtype": "complex", "unit": "mV", "name": "iq"}},
        {"var_decl": {"dtype": "bool", "name": "s"}},
        {
          "repeat": {
            "count": 1000,
            "var": "shot",
            "body": [
              {
                "for": {
                  "var": "v",
                  "items": {"sweep": "vg"},
                  "order": "zigzag",
                  "body": [
                    {
                      "play": {
                        "channel": "p1",
                        "pulse": {"pulse_type": "step", "duration": {"us": 1}, "amplitude": {"var": "v"}}
                      }
                    },
                    {
                      "record": {
                        "channel": "q1_readout",
                        "var": "iq",
                        "duration": {"us": 1},
                        "integration": {"integration_type": "full"}
                      }
                    },
                    {"discriminate": {"target": "s", "source": "iq", "threshold": {"mV": 0.5}}},
                    {"store": {"key": "iq_avg", "source": "iq", "mode": "average", "fold": ["shot"]}},
                    {"store": {"key": "shots", "source": "s"}}
                  ]
                }
              }
            ]
          }
        }
      ]
    }

Here ``iq_avg`` has one axis, ``v``, and ``shots`` two, ``shot`` and ``v``.

DC Compensation
---------------

``dc_comp`` plays, on each of its ``channels``, a pulse that cancels the DC its earlier plays put
on the line:

.. code-block:: json

    {"dc_comp": {"channels": ["p1", "p2"], "duration": "auto", "max_amp": {"mV": 50}}}

* Each channel has one accumulator, counting the plays executed on it: a branch not taken adds
  nothing, a loop's plays count once per pass, and a compensation pulse is never counted.
  Compensation is linear, so a channel that compensates its own contribution also compensates its
  share of a shared line.
* ``duration`` is a duration, ``"auto"`` or ``"reset"``. With ``"auto"``, ``max_amp`` is required,
  and the compiler takes, for each channel, the shortest duration on the grid whose compensating
  amplitude stays within it. ``"reset"`` zeroes the accumulators and takes no other field: it plays
  nothing, takes no time and aligns nothing.
* The channels start aligned and end aligned, as between two barriers, each compensated from its
  own accumulator. ``rise_time`` and ``fall_time`` add linear ramps at the start and end of each
  compensating pulse, counted in its area and its duration, which they may not exceed. They are
  sampled as a ``square``'s (see :ref:`Sampling <format-sampling>`).

External Blocks
---------------

``external_block`` reserves channels for contents defined outside the program: a calibrated gate,
a vendor routine, another program.

* It occupies every channel in ``channels`` (a mapping from the role each plays to a channel) for
  its whole extent, and nothing else may run on them then. Entry and exit synchronise those
  channels; channels not listed are unaffected.
* Its contents are opaque: nothing may be assumed about them, and no operation moves into or out
  of it.
* ``program`` names the contents, ``params`` passes it arguments, and ``results`` binds variables it
  writes. With a ``duration``, the contents must fit within it; without one, its duration is the
  contents', resolved by whatever holds them, and then a ``params`` value known only at run time is
  refused. With no ``program``, a ``duration`` reserves the channels for that long.

Later Versions
--------------

Later versions add, each without breaking a 1.0 program: channel additions and frame sharing
declared in the program; operations from separately installed packages; a ``stretch`` duration a
compiler solves; input streams and a resident program; run-time random numbers and casts;
``else`` on ``for`` and ``while``; results buffered over a ``while``; nested DC-compensation scopes;
more trace and record forms; coherent frequency changes; a duration policy per value or per strict
block. They are tracked under the `1.1 milestone <https://github.com/equal1/eq1_pulse/milestone/1>`_.
A 1.0 consumer recognises a program that uses one by its version, and refuses it.
