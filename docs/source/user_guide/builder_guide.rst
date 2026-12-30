Builder Interface Guide
=======================

The builder interface provides a high-level, Pythonic API for constructing pulse programs. It uses Python context managers and provides functions that closely mirror the underlying model structure while offering a more intuitive programming experience.

.. note::

    An explicitly-timed **schedule** builder also exists (:mod:`eq1_pulse.builder.experimental`), but it
    is unused and scheduled for removal -- see :doc:`/experimental/schedule`.

Getting Started
---------------

Import the builder functions:

.. code-block:: python

    from eq1_pulse.builder import *

The Builder vs. the Model
--------------------------

The builder takes what you mean; the model takes what the wire says.

``play("qubit", square_pulse(duration="10us", amplitude="100mV"))`` accepts a channel name as a
bare string, a duration as a unit-suffixed string, and an amplitude the same way. Of these, only the
channel string is a wire form: :class:`~eq1_pulse.models.channel_ops.Play` is typed to accept a bare
string directly, because that *is* the canonical spelling of a channel reference. The duration and
amplitude strings are not -- ``"10us"``/``"100mV"`` are authoring conveniences the builder resolves
into the canonical unit objects (``{"us": 10}``, ``{"mV": 100}``) before constructing anything, and
``model_validate`` never accepts them.

.. code-block:: python

    from eq1_pulse.builder import build_program, play, square_pulse
    from eq1_pulse.models import PulseProgram

    with build_program() as program:
        play("qubit", square_pulse(duration="10us", amplitude="100mV"))

    # The builder produced this JSON document -- durations and amplitudes as unit objects, the
    # channel as its bare name -- not the "10us" / "100mV" strings that were written:
    wire = program.model_dump_json(indent=2)
    print(wire)

    # Anything that produces this same document, from any source, re-reads into an identical
    # program: model_validate() never sees or accepts the authoring strings, only the wire form.
    assert PulseProgram.model_validate_json(wire) == program

This is why a model's `*Like` type aliases (:data:`~eq1_pulse.models.basic_types.DurationLike`,
:data:`~eq1_pulse.models.reference_types.ChannelRefLike`, ...) exist only in the builder's function
signatures, under ``TYPE_CHECKING``: they describe what a *constructor call* accepts, not what
``model_validate`` accepts from the wire.

Wire format
-----------

A program's JSON document is an object with the format version, the channels and the body (see
`Building Programs`_). Inside the body, two conventions coexist, and code that builds or reads a JSON
program by hand needs to know which one applies where.

**Operations nest.** Every operation serializes as a single-key object whose sole key names the
operation, e.g. :class:`~eq1_pulse.models.channel_ops.Play`:

.. code-block:: json

    {
      "play": {
        "channel": "qubit",
        "pulse": {
          "pulse_type": "square",
          "duration": {"ns": 100},
          "amplitude": {"mV": 50}
        }
      }
    }

**Pulses and integrations stay flat.** :obj:`~eq1_pulse.models.pulse_types.PulseType` and the
integration types keep their discriminator field (``pulse_type`` / ``integration_type``) inline
alongside their other fields instead of nesting under a key:

.. code-block:: json

    {"pulse_type": "square", "duration": {"ns": 100}, "amplitude": {"mV": 50}}

.. code-block:: json

    {"integration_type": "full"}

**Expression operator nodes nest, with the operator under** ``op``. A
:class:`~eq1_pulse.models.expressions.BinaryExpr` and its sibling operator nodes serialize the same
way operations do -- keyed by field name -- with the operator symbol carried in an ``op`` field:

.. code-block:: json

    {"binary_op": {"op": "+", "lhs": {"...": "..."}, "rhs": {"...": "..."}}}

``LiteralExpr`` and ``SymbolExpr`` do not opt into this nesting and keep their flat form.

**A bare variable name stays bare.** Fields typed :obj:`~eq1_pulse.models.reference_types.VarName`
-- ``Discriminate.target``/``source``, ``Record.var``, ``IterationBase.var`` among them -- hold the
identifier directly:

.. code-block:: json

    {"for": {"var": "amp", "items": {"...": "..."}, "body": ["..."]}}

Everywhere else a variable reference appears in a union position alongside a literal value or an
external reference -- for example a pulse's ``amplitude`` -- it is a
:class:`~eq1_pulse.models.reference_types.VariableRef` and keeps its own tag:

.. code-block:: json

    {"amplitude": {"var": "amp"}}

The field name and the tag both happen to read ``var`` here, which is exactly the case to watch for:
``"var": "amp"`` (bare, field is ``VarName``) and ``{"var": "amp"}`` (tagged, field holds a
``VariableRef``) are not interchangeable, and only one is valid at a given field.

Building Sequences
-------------------

A **sequence** is an ordered list of operations where timing is implicit. Operations on the same channel execute sequentially.

.. code-block:: python

    with build_sequence() as seq:
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
        wait("qubit", duration="50ns")
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

In this sequence:

1. First pulse plays for 100ns
2. Then waits 50ns
3. Then second pulse plays for 100ns

Total time on the ``"qubit"`` channel: 250ns

Building Programs
-----------------

A **pulse program** (:class:`~eq1_pulse.models.PulseProgram`) is what is stored and compiled: the
format version, the channels the program uses, and its operations. ``build_program()`` builds the
body as ``build_sequence()`` does, then fills in the channels and checks the whole:

.. code-block:: python

    with build_program(durations="exact") as program:
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
        wait("qubit", duration="40ns")

Its JSON document reads:

.. code-block:: json

    {
      "eq1_pulse": "1.0",
      "channels": {"qubit": {"direction": "out"}},
      "durations": "exact",
      "body": [
        {"play": {"channel": "qubit",
                  "pulse": {"pulse_type": "square", "duration": {"ns": 100}, "amplitude": {"mV": 50}}}},
        {"wait": {"channels": ["qubit"], "duration": {"ns": 40}}}
      ]
    }

* ``eq1_pulse`` is the format's version, ``"MAJOR.MINOR"``. A consumer refuses a major version it
  doesn't know and a minor version newer than its own; a minor version only adds.
* ``channels`` names each configured channel the program uses, with the direction it needs: ``out``,
  ``in`` or ``inout``. ``build_program()`` infers them: ``out`` for a channel only played on, ``in``
  for one only recorded from, ``inout`` for both. ``channels={"q1_flux": "out"}`` adds a channel no
  operation names (one only an external block uses) or widens an inferred direction. Validation
  refuses an operation naming an undeclared channel, and one whose direction the declaration doesn't
  allow, such as a ``play`` on an ``in`` channel.
* ``body`` is the operation sequence. A bare sequence, the top level of a 0.x JSON document, is
  refused, with a message saying how to wrap it.

Durations keep their units, and a compiler puts each on its target's *timing grid*: the resolution
at which operations start, 1 ns on Qblox and 4 ns on QUA.

* With ``durations="round"``, the default, a wait, record, trace or time of flight off the grid is
  rounded on its own to the nearest grid point, a tie away from zero, and the compiler reports how
  far it rounded.
* A played pulse keeps its shape: it is sampled for its written duration and plays exactly those
  samples, padded with zeros to the next grid point, never stretched or cut. On QUA a 10 ns pulse
  plays its 10 samples and occupies 12 ns. A rise, fall or ramp time inside a pulse is part of its
  shape and isn't rounded.
* With ``durations="exact"``, a duration off the grid is refused instead; the example above is on
  the grid of both targets.
* An operation shorter than the target's minimum (4 ns per instruction on Qblox, 16 ns per pulse on
  QUA) is merged into a neighbour where that moves nothing, or else lengthened and reported, or
  refused under ``exact`` or inside a strict block.
* A duration known only when the program runs is rounded the same way by the compiled program;
  under ``exact`` the compiler warns that it can't check it.

The setting covers the whole program, strict blocks included. On the wire it is
``"durations": "exact"``, left out when it is ``round``.

A duration below a nanosecond is written in picoseconds, ``"20500ps"`` or ``{"ps": 20500}``: like
``ns``, ``ps`` takes integers only. The library's conversions round the same way as a compiler:
``Duration("2500ps").ns`` is 3.

Core Operations
---------------

Playing Pulses
~~~~~~~~~~~~~~

The ``play()`` function sends a pulse to a channel:

.. code-block:: python

    play(channel, pulse, *, scale_amp=None, cond=None)

Parameters:

* ``channel`` - The channel to play on
* ``pulse`` - The pulse to play
* ``scale_amp`` - Optional amplitude scaling factor (float, complex, or variable)
* ``cond`` - Optional condition variable (pulse plays only if condition is true)

Example:

.. code-block:: python

    with build_sequence() as seq:
        play("drive", square_pulse(duration="10us", amplitude="100mV"))

        # With amplitude scaling
        play("drive", square_pulse(duration="10us", amplitude="100mV"), scale_amp=0.5)

Waiting
~~~~~~~

The ``wait()`` function creates a delay on a channel:

.. code-block:: python

    wait(*channels, duration)

Example:

.. code-block:: python

    wait("qubit", duration="100ns")

Frames: Frequency and Phase
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Each channel has a frame: a carrier at the frame's frequency, and a phase offset over it. Channels
share a frame only where the target's channel map says so, and a frame operation acts on every
channel that shares it.

.. code-block:: python

    set_frequency(channel, frequency, duration=None)  # the frame's frequency, absolute
    shift_frequency(channel, frequency, duration=None)  # add to it
    set_phase(channel, phase)  # the phase offset over the running carrier
    shift_phase(channel, phase)  # add to the offset: a virtual Z
    reset_phase(*channels, duration=None)  # reset the frames: carrier and offset to 0

Example:

.. code-block:: python

    set_frequency("qubit", "5.2GHz")
    set_frequency("qubit", var("freq"))  # or a variable
    set_phase("drive", "90deg")
    shift_phase("drive", "45deg")
    reset_phase("drive", "readout")

* **Absolute frequencies.** ``set_frequency`` takes the carrier's frequency, such as a qubit's; the
  compiler subtracts the line's local oscillator, read from the channel map. A change is
  continuous: the carrier's phase carries over.
* **Offsets, not total phase.** ``set_phase`` sets the offset over the running carrier, so
  ``set_phase(ch, 0)`` zeroes the offset and leaves the carrier running.
* **A reset resets the whole frame.** ``reset_phase`` resets the frames of the channels it names --
  every declared channel when it names none -- aligning them as at a barrier: from it, the
  carrier's phase and the offset are both 0. A ``set_phase`` or ``shift_phase`` after it sets the
  offset from 0, so the two give the same result. ``reset_phase()`` at the top of a shot loop makes
  every shot start from the same phase, virtual Z rotations included.
* **Held until the next play.** A frame change takes no time. It is held until the next ``play`` or
  ``record`` on a channel of the frame, and applied there; changes held to the same play apply in
  the order written. A ``wait`` applies nothing, while a play of a zero-amplitude pulse is a play,
  and does. A ``reset_phase`` without a ``duration`` is held too, and the carrier starts at 0 with
  that play; with a ``duration`` it is applied where it is written. ``set_frequency`` and
  ``reset_phase`` need the frame idle: a compiler refuses one while a play or record on the frame is
  still running.
* **A frequency change counts from where it is written.** Held to the next play, the carrier would
  have run at the old frequency meanwhile, so the compiler corrects its phase -- unless a
  ``reset_phase`` follows before that play, which restarts the carrier there with no history to
  correct. Give ``duration`` to have the change applied where it is written, taking that time.
  Where the delay to the next play is known only at run time -- a swept wait, a run-time branch --
  the compiler refuses a held change: give it a ``duration``, or put a ``reset_phase`` before the
  play.
* **In a run-time branch.** A ``set_phase`` or ``set_frequency`` in a branch with no play after it in
  that branch is carried to the next play in a run-time variable, which a compiler may warn about.
  A ``shift_phase`` costs nothing there.
* **At the start.** A program starts with each frame at the channel map's frequency, an offset of 0
  and its carrier reset. Nothing is reset implicitly between shots, and nothing carries over
  between runs.

Barriers
~~~~~~~~

The ``barrier()`` function synchronizes multiple channels:

.. code-block:: python

    barrier(*channels)

Example:

.. code-block:: python

    # Ensure both channels reach this point before continuing
    barrier("drive", "readout")

    # After barrier, these start at the same time
    play("drive", pulse1)
    play("readout", pulse2)

Strict Blocks
~~~~~~~~~~~~~

``strict()`` opens a gapless block. The block's channels -- every channel an operation inside it
uses -- start together, as after a barrier on all of them, and each channel's operations then run
back to back. A consumer inserts no time inside the block, and refuses the program rather than add
a gap:

.. code-block:: python

    with strict():
        play("q1_readout_out", square_pulse(duration="2us", amplitude="50mV"))
        wait("q1_readout_in", duration="200ns")
        record("q1_readout_in", "iq", duration="1.6us", integration=full_integration())

Strict is about gaps, not rounding: durations inside the block are rounded as the program's
``durations`` setting says (see `Building Programs`_), so a strict block doesn't make them exact.
But rounding inside it must keep every coincidence: were it to separate two points that coincide
as written -- the end of a play on one channel and the start of a record on another, say -- the
compiler refuses the program rather than realign them.

Anything may go inside. A consumer refuses what it cannot keep gapless: a branch whose paths differ
in length as written (made equal with ``wait`` operations, the branch runs at that length, with no
residual on the skipped path); an operation that depends on a measured result before the target
delivers it (write a ``wait`` covering the latency before it); an operation shorter than the target's minimum that it can't merge into a neighbour; a
``barrier``, a ``reset_phase`` or ``dc_comp`` over several channels, or the start of a loop's pass or
its end, unless the channels have already reached the same point; and an operation that needs time the program doesn't give it, such
as a ``reset_phase`` without a ``duration`` that the target can't fold into a play. Strict blocks
nest, and an inner one adds nothing to the outer. A strict block is neither a loop nor a branch:
results stored inside it keep their axes.

Wait for Trigger
~~~~~~~~~~~~~~~~

The ``wait_for_trigger()`` function blocks a channel's own timeline until a digital trigger line
goes high:

.. code-block:: python

    wait_for_trigger(channel)

The channel must be a digital input line -- nothing in the model enforces this, it is a property
of the target's hardware configuration. This is **not** a barrier: it blocks only the channel it
is called on, and other channels continue independently. To make several channels wait on one
trigger, combine ``barrier()`` with a ``wait_for_trigger()`` on each:

.. code-block:: python

    barrier("ch1", "ch2")
    wait_for_trigger("ch1")
    wait_for_trigger("ch2")

Example:

.. code-block:: python

    from eq1_pulse.builder import *

    with build_sequence():
        # Tell external instrumentation to start, then block until it acknowledges.
        play("trig_out", trigger_pulse(duration="100ns"))
        wait_for_trigger("trig_in")

        play("q0_drive", square_pulse(duration="25ns", amplitude="80mV"))

DC Compensation
~~~~~~~~~~~~~~~

The ``compensate_dc()`` function plays, on each channel it names, a square wave sized so the
channel's accumulated (integrated) output returns to a zero average since its last reset. This is
used to cancel out DC offset built up by asymmetric pulse sequences, which can otherwise saturate
AC-coupled readout or drive lines over many shots:

.. code-block:: python

    compensate_dc(*channels, duration, max_amp=None, rise_time=None, fall_time=None)

Parameters:

* ``channels`` - The channels to compensate, at least one. They start aligned and end aligned, as
  between two barriers on all of them; each is compensated from its own accumulator
* ``duration`` - Duration of the compensation pulses; ``"auto"``, for each channel the shortest
  duration on the target's grid within ``max_amp``, which it then needs; or ``"reset"`` to zero
  the accumulators *without* playing anything, taking no time and aligning nothing
* ``max_amp`` - Optional cap on each compensation pulse's amplitude. If the ideal amplitude would
  exceed it, only part of the accumulated area is compensated, leaving the rest for a later call
* ``rise_time`` / ``fall_time`` - Optional linear ramps at the start/end of each pulse

Accumulation follows the executed path: a play in a branch not taken counts nothing, a play in a
loop counts once per pass, and a compensation pulse never counts.

Example:

.. code-block:: python

    with build_sequence():
        with repeat(1000, var="shot"):
            compensate_dc("p1", "p2", duration="reset")
            play("p1", square_pulse(duration="200ns", amplitude="100mV"))
            play("p2", square_pulse(duration="300ns", amplitude="-40mV"))

            # Bring both gates' accumulated DC offset back to zero, capped at 150mV
            compensate_dc("p1", "p2", duration="200ns", max_amp="150mV")

        # Or let the compiler pick the shortest duration within the cap
        compensate_dc("p1", duration="auto", max_amp="150mV")

Pulse Shapes
------------

.. important::
    **Amplitude and Phase**: All pulse amplitudes in eq1_pulse are **complex numbers**. The magnitude represents
    the pulse strength, and the phase is encoded in the complex argument. You can specify phase in several ways:

    1. **Recommended**: Use ``Amplitude`` and ``Phase`` types with matrix multiplication:
       ``Amplitude(mV=50) @ Phase(deg=90)``
    2. Using string notation and the phase helper function: ``"50mV" @ phase("90deg")``
    3. Using channel-level phase operations: ``set_phase``, ``shift_phase`` (rotates all pulses on a channel)

    The ``Phase`` is converted to :math:`e^{i\phi}` when matrix-multiplied with ``Amplitude``.

Square Pulse
~~~~~~~~~~~~

A constant-amplitude rectangular pulse:

.. code-block:: python

    square_pulse(*, duration, amplitude, rise_time=None, fall_time=None)

The ``rise_time`` and ``fall_time`` parameters define linear ramps at the beginning and end of the pulse,
enabling trapezoidal or ramp-shaped pulses. These times are included in the total pulse duration.

.. note::
    Phase is controlled through the **complex amplitude** parameter. Use ``Amplitude`` and ``Phase``
    types with the ``Phase``  to encode phase while preserving units.
    Alternatively, use channel-level phase operations (``set_phase``, ``shift_phase``).

Example:

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models import Amplitude, Phase

    # Basic square pulse with real amplitude
    pulse = square_pulse(duration="100ns", amplitude="50mV")

    # Pulse with 90-degree phase shift
    pulse = square_pulse(
        duration="100ns",
        amplitude=Amplitude(mV=50) @ Phase(deg=90)
    )

    # Ramp pulse with rise and fall times
    ramp = square_pulse(
        duration="100ns",
        amplitude="50mV",
        rise_time="10ns",
        fall_time="10ns"
    )

Sine Pulse
~~~~~~~~~~

A complex sinusoid, as an envelope over the frame's carrier:

.. code-block:: python

    sine_pulse(*, duration, amplitude, frequency, to_frequency=None)

``frequency`` is relative to the carrier: a sideband, which may be negative, at most half the
target's sample rate either way. The ``to_frequency`` parameter makes a chirp: the frequency sweeps
linearly from ``frequency`` to ``to_frequency`` over the pulse. The samples are
``A·exp(i·2π·((f₁ − f₀)/(2T)·t + f₀)·t)``, with ``A`` the amplitude, ``T`` the duration and the
phase 0 at the start; see :class:`~eq1_pulse.models.pulse_types.SinePulse`.

.. note::
    Phase is controlled through the **complex amplitude** parameter.
    Matrix-multiply ``Amplitude`` with the ``Phase`` to encode phase while preserving units.
    Alternatively, use channel-level phase operations (``set_phase``, ``shift_phase``).

Example:

.. code-block:: python

    from eq1_pulse.builder import *

    # Basic sine pulse at fixed frequency
    pulse = sine_pulse(
        duration="1us",
        amplitude="30mV",
        frequency="50MHz"
    )

    # Sine pulse with 45-degree phase shift
    pulse = sine_pulse(
        duration="1us",
        amplitude="30mV" @ phase("45deg"),
        frequency="50MHz"
    )

    # Chirp pulse with frequency sweep and 90-degree initial phase shift
    chirp = sine_pulse(
        duration="1us",
        amplitude="30mV" @ phase(deg=90),
        frequency="50MHz",
        to_frequency="100MHz"
    )

External Pulse
~~~~~~~~~~~~~~

Reference a pulse shape defined in an external library or function:

.. code-block:: python

    external_pulse(function, *, duration, amplitude, params=None)

The ``function`` parameter should be a fully qualified name (e.g., ``"my_lib.gaussian"``).
The function generates the pulse's envelope, which is played over the channel's carrier.

Example:

.. code-block:: python

    # Reference a Gaussian pulse from external library
    pulse = external_pulse(
        "pulse_lib.gaussian",
        duration="200ns",
        amplitude="50mV",
        params={"sigma": {"ns": 40}}
    )

    # Reference a DRAG pulse
    drag = external_pulse(
        "pulse_lib.drag",
        duration="200ns",
        amplitude="50mV",
        params={
            "sigma": {"ns": 40},
            "beta": 0.5
        }
    )

A function returns a normalised envelope, real or I/Q, from the ``params``, the duration and the
sample period a target asks for: every sample's magnitude is at most 1, and the ``amplitude``
scales it. A ``params`` value is passed as written: ``"40ns"`` is a string, ``{"ns": 40}`` a time.

Registering a function is optional. One registered with its parameters has them checked whenever
a program is validated; one registered with a sampler can be sampled, for a target that needs
samples, while a target that maps the name to an operation of its own needs none. A name not
registered is accepted, for the target to resolve:

.. code-block:: python

    import numpy as np
    from eq1_pulse.builder import external_pulse
    from eq1_pulse.pulse_functions import ParamSpec, register_pulse_function, sample, sample_count

    def gaussian(params, duration, period):  # SI units: seconds
        t = np.arange(sample_count(duration, period)) * period
        return np.exp(-0.5 * ((t - duration / 2) / params["sigma"]) ** 2)

    register_pulse_function(
        "pulse_lib.gaussian",
        params={"sigma": "time", "beta": ParamSpec("none", required=False)},
        sample=gaussian,
    )

    pulse = external_pulse("pulse_lib.gaussian", duration="200ns", amplitude="50mV", params={"sigma": {"ns": 40}})
    samples = sample(pulse, "1ns")  # 200 samples, in volts, peaking at 0.05

``sample()`` also samples a ``sine_pulse``, by its formula, and resamples an ``arbitrary_pulse``
(see `Arbitrary Sampled Pulse`_). A sample of the envelope whose magnitude rounds past 1 by at most
``1e-9`` is clipped to 1, and one further past it is refused. For the normalised envelope, as a
compiler applying the amplitude itself needs, sample a copy with an amplitude of 1 V:

.. code-block:: python

    from eq1_pulse.models.basic_types import Amplitude

    envelope = sample(pulse.model_copy(update={"amplitude": Amplitude("1V")}), "1ns")  # peak 1

Arbitrary Sampled Pulse
~~~~~~~~~~~~~~~~~~~~~~~~

Define a custom pulse using explicit sample points:

.. code-block:: python

    arbitrary_pulse(samples, *, duration, amplitude, interpolation=None, time_points=None)

Samples should be normalized (peak value of 1.0) and will be scaled by the amplitude.

A target resamples them onto its own sample period. Without ``time_points``, ``n`` samples sit at
``i * duration / n``, so ``n`` samples one period apart pass through unchanged; with them, at
``time_point * duration``, the time points increasing within 0 to 1. Between samples
``interpolation`` applies: ``"linear"`` (the default), ``"nearest"``, ``"previous"`` (each sample
held until the next) or ``"cubic"`` (a natural cubic spline); past the last sample its value is
held. ``eq1_pulse.pulse_functions.sample()`` resamples this way.

Example:

.. code-block:: python

    # Triangle pulse
    triangle = arbitrary_pulse(
        samples=[0.0, 0.5, 1.0, 0.5, 0.0],
        duration="100ns",
        amplitude="50mV"
    )

    # Complex IQ pulse
    iq_samples = [0.0+0.0j, 0.5+0.3j, 1.0+0.0j, 0.5-0.3j, 0.0+0.0j]
    iq_pulse = arbitrary_pulse(
        samples=iq_samples,
        duration="80ns",
        amplitude="75mV",
        interpolation="linear"
    )

    # Pulse with explicit time points
    custom = arbitrary_pulse(
        samples=[0.0, 1.0, 1.0, 0.0],
        duration="200ns",
        amplitude="60mV",
        time_points=[0.0, 0.2, 0.8, 1.0]  # Normalized time points
    )

Step Pulse
~~~~~~~~~~

Moves the channel to a new held level and leaves it there:

.. code-block:: python

    step_pulse(*, duration, amplitude, ramp_time=None)

``amplitude`` is the **absolute** level the channel holds afterwards, not a change from the level
it holds now. Unlike every other pulse, the level does **not** return afterwards: it persists past
the end of the pulse and becomes the channel's held level, which subsequent pulses on that channel
are relative to. A channel holds 0 until its first step.

Without ``ramp_time`` the level is reached instantaneously at the start. With it, the channel ramps
linearly from the level it holds now to ``amplitude`` over ``ramp_time``. The starting level is
never stated, so it may be swept or computed at run time. A ramp to zero is a step to amplitude 0
with a ``ramp_time``.

``duration`` is how long the step occupies the channel, ``ramp_time`` included, and not how long
the level lasts. It exists only so the next operation on the channel is correctly ordered after
this one.

Example:

.. code-block:: python

    from eq1_pulse.builder import *

    # Move the DC bias to a new operating point and leave it there.
    pulse = step_pulse(duration="1us", amplitude="150mV")

    # Ramp back to zero over 16 ns, from whatever level the channel holds.
    back_to_zero = step_pulse(duration="16ns", amplitude=0, ramp_time="16ns")

Digital Trigger Pulse
~~~~~~~~~~~~~~~~~~~~~

Sets a digital trigger line high for a duration, then returns it low:

.. code-block:: python

    trigger_pulse(*, duration)

Unlike the step pulse above, nothing persists past the pulse. It carries no amplitude: it is
played on a digital output channel, which the target's hardware configuration -- not this model --
identifies as digital. Pair it with ``wait_for_trigger()`` (see "Wait for Trigger" above) on the
receiving end.

Example:

.. code-block:: python

    from eq1_pulse.builder import *

    # Tell external instrumentation to start.
    pulse = trigger_pulse(duration="100ns")

Measurements
------------

Basic Measurement
~~~~~~~~~~~~~~~~~

``record()`` acquires from a channel for a duration and integrates what it receives into a variable:

.. code-block:: python

    record(
        channel,
        var,
        *,
        duration,
        integration,
        time_of_flight=None
    )

The result is the mean of the (demodulated) samples over the window, not their sum: a voltage, in the
variable's declared unit. A discrimination threshold is therefore a voltage too. ``time_of_flight``
is the delay from the start of the operation to the start of the acquisition window; left out, the
target uses the time of flight it is configured with. The channel moves on when ``duration`` has
passed, while the window stays open for up to its time of flight: records on one channel run back
to back with no gap, and whatever aligns the channel waits for the window to close (see below).

On one channel, a ``play()`` and a ``record()`` run one after the other, so the record starts when
the pulse ends. ``measure()`` plays a pulse and records its response together, as one operation:

.. code-block:: python

    measure(
        channel,
        pulse=None,
        *,
        result_var,
        integration,
        duration=None,
        amplitude=None,
        scale_amp=None,
        time_of_flight=None
    )

``channel`` plays and records, so it is ``inout``. Give a ``pulse`` (a pulse or a declared pulse's
name), or a ``duration`` and an ``amplitude`` for a square pulse. The window lasts as long as the
pulse and opens ``time_of_flight`` after the pulse starts. The ``integration`` parameter must be
created using ``full_integration()`` or ``demod_integration()``.

The channel continues at the end of the pulse, so measurements on it run back to back with no gap.
The window stays open after that, hidden, for up to its time of flight, as a ``record()``'s does,
and whatever aligns the channel waits for it to close: a ``barrier``, a frame change, a
``reset_phase``, ``compensate_dc`` or external block over it, and every control-flow boundary
(entering a loop or a conditional, and the end of each pass, branch or case). The next window on
the channel opens no earlier than it closes: each window opens at its own operation's start plus
that operation's time of flight, so with equal times of flight back-to-back windows meet, and a
difference in the times of flight is exactly the gap. Inside a ``strict`` block, write the wait
yourself: ``wait(channel, duration="stretch")`` waits exactly until the window closes. A window of
another length or offset is a ``play()`` on one channel and a ``record()`` on another, after a
``barrier()`` on both.

Channels run independently until something aligns them, so a measurement written after a pulse on
another channel would run during it. Put a ``barrier()`` on both channels before the measurement. In
a loop, the next pass's pulse waits for the measurement by itself: a loop aligns its channels (see
`Control Flow`_).

Example:

.. code-block:: python

    var_decl("result", "complex", unit="mV")

    # Full integration
    measure(
        "readout",
        result_var="result",
        duration="1us",
        amplitude="30mV",
        integration=full_integration(),
    )

    # Demodulation integration with phase
    measure(
        "readout",
        result_var="result",
        duration="1us",
        amplitude="30mV",
        integration=demod_integration(phase="0deg"),
    )

Discriminate
~~~~~~~~~~~~

Discriminates a measurement result to a binary outcome:

.. code-block:: python

    discriminate(
        target,
        source,
        threshold,
        rotation=0,
        compare=">=",
        project="real"
    )

Example:

.. code-block:: python

    var_decl("raw", "complex", unit="mV")
    var_decl("state", "bool")

    # Measure
    measure(
        "readout",
        result_var="raw",
        duration="1us",
        amplitude="30mV",
        integration=demod_integration(phase="0deg"),
    )

    # Discriminate
    discriminate(
        target="state",
        source="raw",
        threshold="0.5mV",
        rotation="0deg"
    )

``state`` is :obj:`True` when the projected value -- here the real part, after the rotation -- is
at least the threshold: ``compare`` defaults to ``>=``.

The ``rotation`` turns the record by :math:`+\theta` before it is projected: with ``project="real"``
the value compared is :math:`I\cos\theta - Q\sin\theta`, the direction Qblox's thresholding
rotation turns. A demodulation's ``phase`` turns the same way. The frame's own phase is the
reference and turns a record the other way: raising it by :math:`\theta` turns the record by
:math:`-\theta`.

The source may also be a linear combination of records: sums and differences of recorded
variables, each times or divided by a coefficient known before the run. A compiler folds the
combination into each record's integration weights. Build it with :func:`~eq1_pulse.builder.expr`:

.. code-block:: python

    var_decl("a", "complex", unit="mV")
    var_decl("b", "complex", unit="mV")
    var_decl("state", "bool")

    # ... record "a" and "b" ...

    # Differential readout
    discriminate("state", expr(var("a")) - var("b"), threshold="0.5mV")

Any other source is refused when the program is checked: a product of two records, a function of
one, or a coefficient that reads a variable.

Trace Acquisition
~~~~~~~~~~~~~~~~~

``record()`` integrates a whole acquisition window down to one value in a variable. ``trace()``
keeps the window's raw samples instead, and writes them straight into a result:

.. code-block:: python

    trace(channel, key, *, duration, time_of_flight=None, dtype="float", unit="V", mode=None, fold=())

There is no variable: no register holds a raw trace, so nothing in the program can read one. The
result ``key`` has the axes of the enclosing loops that aren't folded, then ``sample``. The target
sets the sample period, and so the number of samples. It reports the ``sample`` coordinates with the
result: the time of each sample, measured from the start of the trace, which includes the time of
flight and any offset at which the target opens its window.

* ``dtype`` is ``"float"`` for a channel with one input, or ``"complex"`` for one with two
  (I + jQ). A target refuses a channel that doesn't match.
* ``unit`` is a voltage, ``"V"`` or ``"mV"``; the consumer converts the hardware's units.
* ``mode`` and ``fold`` work as for ``store()`` (see `Storing Results`_): ``mode`` is ``"last"`` or
  ``"average"``, given exactly when ``fold`` names a loop.
* ``time_of_flight`` is the delay from the start of the trace to the opening of its window;
  :obj:`None` applies the channel's configured value.

``measure_trace()`` is ``measure()`` with a trace's result: it plays a pulse and traces its
response together, the samples timed from the start of the pulse. It takes ``key``, ``dtype``,
``unit``, ``mode`` and ``fold`` in place of ``result_var`` and ``integration``.

The main use is calibrating the time of flight: the delay between playing a readout pulse and its
signal arriving at the input. Trace with no time of flight, average over shots, and read the delay
to the signal's edge off the mean trace:

.. code-block:: python

    with build_program():
        with repeat(500, var="shot"):
            reset_phase("readout")
            measure_trace("readout", key="adc", duration="1us", amplitude="50mV",
                          time_of_flight="0ns", mode="average", fold=["shot"])
            wait("readout", duration="1us")  # let the resonator empty

Averaging raw samples needs the readout carrier at the same phase on every shot, or the shots cancel
out: ``reset_phase`` at the top of the shot restarts the readout carrier.

``mode="last"`` keeps one shot instead, to see the noise. A target with one scope memory can keep
only one trace key, and folds every loop around it.

Variables
---------

Declaring Variables
~~~~~~~~~~~~~~~~~~~

Use ``var_decl()`` to declare a variable before using it:

.. code-block:: python

    var_decl(name, dtype, *, shape=None, unit=None, axes=None)

Data types (``dtype``) can be:

* ``"bool"`` - boolean value
* ``"int"`` - integer
* ``"float"`` - floating point number
* ``"complex"`` - complex number

Example:

.. code-block:: python

    var_decl("result", "complex", unit="mV")
    var_decl("state", "bool")
    var_decl("amplitude", "float", unit="mV")
    var_decl("iq_data", "complex", unit="mV", shape=(100,), axes=("bin",))  # Array variable

An array variable that is stored needs ``axes``: one name for each of its dimensions, which become
the result's own axes after the loop axes (see `Storing Results`_).

A declaration holds from where it is written to the end of the sequence it is in, including the
nested sequences, branches and loop bodies inside it. One written in a nested body ends with that
body, and may shadow an outer declaration of the same name while it lasts.

Using Variables
~~~~~~~~~~~~~~~

Reference variables with ``var()``:

.. code-block:: python

    var(name)

Example:

.. code-block:: python

    # Use in conditional
    with if_("state"):
        play("qubit", pulse)

    # Use in pulse parameters
    play("qubit", square_pulse(duration="100ns", amplitude=var("amp")))

Assigning Values
~~~~~~~~~~~~~~~~

``record()``'s ``var`` and ``discriminate()``'s ``target`` each write a variable as a side effect of
doing something else. Use ``assign()`` to write one directly -- to
initialize it, or to store the result of a computation:

.. code-block:: python

    assign(target, value)

Example:

.. code-block:: python

    var_decl("count", "int")
    assign("count", 0)

    var_decl("doubled", "int")
    assign("doubled", expr(var("count")) * 2)

Late-bound values
-----------------

A variable's value is computed *inside* the program (e.g. by a loop or a discrimination). Two
further kinds of value are resolved *outside* it, at submission time, so the same serialized
program can be resubmitted as those values change without rebuilding the IR:

* A **parameter** (:func:`~eq1_pulse.builder.param_decl`) is supplied by the caller when the
  program is submitted -- a shot count, a sweep range endpoint. It is declared with
  ``param_decl()`` and referenced with the ordinary ``var()``, since a parameter shares the
  variable namespace and is otherwise an ordinary variable.
* An **external constant** (:func:`~eq1_pulse.builder.extern_decl`) is looked up by name in a
  calibration store when the program is submitted -- a qubit's drive frequency, a readout
  threshold. It is declared with ``extern_decl()`` and referenced with :func:`~eq1_pulse.builder.ext`,
  never with ``var()``. A name is a dotted path, e.g. ``"q0.f01"``, ``"q0[1].amp"``,
  ``"readout.threshold"`` or ``"qubits.0.f01"`` -- only the leading identifier is mandatory. A later
  segment may be a plain number. The exact meaning of the string is implementation-defined.

Both declarations accept an optional ``unit``, an optional ``default`` (used if no value is
supplied or resolved at submission time), and optional ``min=``/``max=``/``allowed=`` limits.
**eq1_pulse declares these but never enforces them** -- unit conversion and range checking are
the responsibility of whatever submits the program.

.. code-block:: python

    from eq1_pulse.builder import *

    with build_sequence():
        # Supplied at submission time, with a fallback.
        param_decl("n_shots", "int", default=1000, min=1, max=100_000)

        # Resolved from the calibration store at submission time.
        extern_decl("q0.f01", "float", unit="GHz")
        extern_decl("q0.pi_amp", "float", unit="mV")

        set_frequency("q0_drive", ext("q0.f01"))

        with repeat(var("n_shots"), var="shot"):
            play("q0_drive", square_pulse(duration="25ns", amplitude=ext("q0.pi_amp")))

See ``examples/calibrated_rabi.py`` for a full sequence built from both kinds of late-bound value.

Expressions
-----------

**Building computed values with expressions**

Expressions allow you to compute values dynamically within a sequence using Python operators.
Unlike plain values, expressions are recorded and executed at runtime, not evaluated by the
builder. They are particularly useful for:

* Combining variables and external constants (e.g., detuning relative to a calibrated frequency)
* Scaling amplitude or duration based on a parameter
* Encoding conditional logic in predicates

**Where the operators come from**

The operators are on the references to values, ``var()`` and ``ext()``, and on a ``sweep()``. A
declaration returns the same reference, so it can be kept and used as it is:

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models import Amplitude

    with build_sequence():
        scale = var_decl("scale", "float", unit="mV")
        detuning = param_decl("detuning", "float", unit="MHz")
        f01 = extern_decl("q0.f01", "float", unit="GHz")

        # Use expressions in operations
        play("drive", square_pulse(duration="25ns", amplitude=scale * Amplitude("80mV")))
        set_frequency("drive", f01 + detuning)

``var_decl()`` and ``param_decl()`` return what ``var()`` does, ``extern_decl()`` what ``ext()``
does, ``sweep_decl()`` what ``sweep()`` does, and ``pulse_decl()`` what ``pulse_ref()`` does.

``expr()`` wraps a value into an ``Expr``, which builds the expression tree. It is needed where
there is no reference yet, such as a literal on its own: ``expr("100MHz")``. A plain value is
otherwise read in authoring forms like ``"10us"`` and ``"80mV"``, and an operator on it would be
evaluated immediately by Python.

**Supported operators**

Arithmetic:

* ``+``, ``-``, ``*``, ``/``, ``%`` — standard arithmetic operations
* ``abs(expr)`` — absolute value via ``CallExpr(function="abs")``
* Reflected forms: ``2 * var("a")`` works as well as ``var("a") * 2``

Comparison:

* ``<``, ``<=``, ``>``, ``>=`` — produce predicates for use in conditionals; ``.lt()``, ``.le()``,
  ``.gt()`` and ``.ge()`` are the same comparisons by name
* ``.eq()``, ``.ne()`` — use these methods instead of ``==`` and ``!=``, which return
  boolean values (not expressions)

Logical:

* ``.and_()``, ``.or_()``, ``.not_()`` — logical operations; Python keywords ``and``, ``or``,
  ``not`` cannot be overloaded. Neither an expression nor a ``var()`` or ``ext()`` reference has a
  truth value, so ``a > 0 and b > 0``, ``0 < a < 1`` and ``not a`` raise a :obj:`TypeError`; write
  ``(a > 0).and_(b > 0)`` and ``a.not_()``

Functions:

* ``abs(expr)`` — the one function with its own operator sugar, via Python's own ``abs()``
* ``.real``, ``.imag`` and ``.conj()`` — the real part, the imaginary part and the complex
  conjugate of a complex expression, as ``real``, ``imag`` and ``conj`` calls:
  ``(expr(var("a")) - var("b")).real > 0``
* ``call_expr_(function, *operands)`` — every
  :data:`~eq1_pulse.models.expressions.ExpressionFunction`, including ``abs``, is reachable
  through this one free function. A free function rather than an ``Expr`` method: a function
  call has no operand that reads naturally as "self" the way ``+``/``-``/... prefer their left
  one, so ``call_expr_("min", a, b, c)`` treats its operands symmetrically instead of forcing one
  of them into a receiver position for no benefit. Not a free ``min()``/``max()``, to avoid
  shadowing the Python builtins wherever the builder is imported with ``import *``.

.. code-block:: python

    from eq1_pulse.builder import call_expr_, var

    fastest = call_expr_("min", var("a"), var("b"), 0)
    scaled = call_expr_("sqrt", var("power")) * 2

``CallExpr`` validates the argument count against *function*'s arity -- ``"min"``/``"max"`` need
at least 2, every other function exactly 1 -- and raises a validation error if it doesn't match.

``real``, ``imag`` and ``abs`` of a complex value are real; ``conj`` and ``exp`` of one are complex.

Example:

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models import Amplitude

    with build_sequence() as seq:
        var_decl("amplitude", "float", unit="mV")
        var_decl("state", "bool")

        # Arithmetic expression
        pulse = square_pulse(
            duration="25ns",
            amplitude=expr(var("amplitude")) * Amplitude("1mV")
        )
        play("drive", pulse)

        # Comparison expression in conditional
        with if_(expr(var("amplitude")) > 50):
            # amplitude > 50 mV
            play("readout", square_pulse(duration="1us", amplitude="30mV"))

**What expressions do and don't do**

Expressions are **recorded, never evaluated** by eq1_pulse:

* Only complex values are type-checked. When a program is checked, an expression's type follows
  the declarations of what it reads. An ordering comparison (``<``, ``<=``, ``>``, ``>=``), ``min``
  or ``max`` on a complex value is refused, and so is a complex condition: compare its ``.real``,
  its ``.imag`` or its ``abs()`` instead.
* Dimensions are checked leniently (below): ``ext("q0.f01") + var("v")``, a frequency plus a
  variable declared in ``mV``, is refused, but a bare number, or a value declared without a unit,
  combines with anything
* No simplification — ``x + 0`` serializes as a full binary expression, not as ``x``
* No evaluation — the result of ``expr(var("a")) + 1`` is never computed by the builder

Evaluating them is the job of the consumer that runs the program, eagerly, lazily or symbolically
as it chooses; the builder records what the user wrote. When a value may be known is stated per
field: the schema marks each field ``x-eq1-stage`` ``compile``, ``bind`` (before the run, from the
program's arguments and external constants) or ``run``.

**Authoring forms in expressions**

Like the rest of the builder, expressions read the same authoring forms for quantities. This
means you can write:

.. code-block:: python

    # String forms work in expressions
    set_frequency("drive", expr(var("f")) + expr("100MHz"))

    # Amplitude as a literal
    play("drive", square_pulse(
        duration="25ns",
        amplitude=expr(var("scale")) * Amplitude("80mV")
    ))

However, bare strings and identifiers like ``"10us"`` and ``"my_var"`` are not wire forms and
are rejected by models if they escape the builder. They survive as builder conveniences only.
Expressions route them through the same ``_coerce.py`` grammar the builder does, so ``expr("10us")``
works, but a deserialized expression will not contain a string — it contains the resolved quantity.

**Dimensions are checked, leniently.** An expression's dimension follows its quantity literals and
the units its symbols are declared with. Adding, subtracting or comparing a voltage and a time is
refused, and so are ``min`` and ``max`` across them; so is a time-valued expression where a voltage
belongs, or an ``assign`` to a variable declared in another dimension. A bare number has no
dimension and combines with anything, and ``*`` and ``/`` are not followed:

.. code-block:: python

    var_decl("v", "float", unit="mV")
    var_decl("t", "float", unit="ns")
    wait("q", duration=expr(var("t")) + "4ns")  # a time: accepted
    wait("q", duration=var("v"))  # refused: a duration is a time, v is a voltage

See :doc:`/examples/expression_examples` for worked examples of every operator and function, the
full wire-format reference, and ``examples/expression_ramsey.py``, a complete Ramsey experiment
using expressions.

What an expression looks like on the wire
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

On the wire, each expression node carries exactly one key naming what it is, and that key's value
holds the node's data. For the five operator nodes (``unary_op``, ``binary_op``, ``compare_op``,
``not_op``, ``logical_op``), the key names the node's arity/result kind, and the operator symbol
itself is nested inside under ``op`` -- the same nesting the "Wire format" section above
introduces for expression operator nodes:

.. code-block:: json

    {
      "binary_op": {
        "op": "*",
        "lhs": {
          "symbol": {
            "var": "scale"
          }
        },
        "rhs": {
          "value": {
            "mV": 80
          }
        }
      }
    }

This is the wire form of ``expr(var("scale")) * Amplitude("80mV")``: a binary multiplication of a
symbol and a voltage literal. ``LiteralExpr`` and ``SymbolExpr`` stay flat (``{"value": ...}``,
``{"symbol": ...}``); ``CallExpr`` nests the same way as the operator nodes but under
``function``/``name`` instead of an ``op`` field, e.g. ``{"function": {"name": "sqrt", "args": [...]}}``.
No discriminator field is needed -- the presence of ``binary_op``, ``compare_op``, ``logical_op``,
``not_op``, ``unary_op``, ``symbol``, ``value``, or ``function`` is itself the discriminator.

Sweeps
------

A **sweep** is a multi-valued parameter that is supplied at invocation time, not baked into the
compiled program. The same program IR runs with different sweep ranges without recompilation.

A sweep is a list, not an axis: items may repeat, need not be ordered, and no assumptions are made
about monotonicity. An interleaved calibration scan is ``[100, 0, 100, 50, 100, 25]``.

Declaring and Using Sweeps
~~~~~~~~~~~~~~~~~~~~~~~~~~~

A sweep is declared once at the top level of the program, then referenced in one or more ``for_``
loops:

.. code-block:: python

    with build_sequence() as seq:
        # Declare a sweep without a default (always supplied at invocation)
        sweep_decl("detuning", "float", unit="mV")
        var_decl("v", "float", unit="mV")

        # Reference it in a loop
        with for_("v", sweep("detuning")):
            play("qubit", square_pulse(duration="50ns", amplitude=var("v")))

You can also supply a default for convenience:

.. code-block:: python

    sweep_decl("delay", "float", unit="ns", default=LinSpace(start=0, stop=500, num=51))

Three Sweep Operations
~~~~~~~~~~~~~~~~~~~~~~~

Each declared sweep supports three operations:

1. **Reference**: Read the entire sweep with ``sweep(name)``. It is rank-1 (contains values from
   the sweep).

2. **Index**: Extract one item with ``sweep(name)[index]``. It is rank-0 (a scalar for each index).

3. **Length**: Get the sweep length with ``len_(sweep(name))``. It returns a scalar.

Example:

.. code-block:: python

    with for_("i", indices(len_(sweep("delay")))):
        # Index into the sweep to get one element
        play("qubit", square_pulse(
            duration=sweep("delay")[var("i")],
            amplitude="50mV"
        ))

Arithmetic on Sweeps
~~~~~~~~~~~~~~~~~~~~

Arithmetic over sweeps applies elementwise. All operands of an expression must be in lock-step
(the same sweep or members of the same lock-step group), and elementwise operations run on the host:

.. code-block:: python

    with for_("p1", sweep("vg") * ext("scale") + ext("offset")):
        play("gate", step_pulse(duration="100ns", amplitude=var("p1")))

In this example:

* ``sweep("vg")`` is rank-1 (many values)
* ``ext("scale")`` is rank-0 (one value, resolved at invocation)
* ``ext("offset")`` is rank-0
* The result is rank-1 (elementwise: ``[v*scale + offset for v in vg]``)
* The backend materializes this list; a consumer calling :func:`~eq1_pulse.utilities.affine_form`
  can check whether it is affine (can be stored as three numbers) first

Inline Transforms
~~~~~~~~~~~~~~~~~

A transform is an expression over one or more sweeps, computed before the loop. It has no name:

.. code-block:: python

    with for_(["p1", "p2"], [
        sweep("detuning") * ext("vg.m11") + ext("vg.o1"),
        sweep("detuning") * ext("vg.m21") + ext("vg.o2"),
    ], axis="p1_p2"):
        play("gate_1", step_pulse(duration="100ns", amplitude=var("p1")))
        play("gate_2", step_pulse(duration="100ns", amplitude=var("p2")))

This loop reads one sweep (``detuning``) and produces two derived sweeps (the two transforms).
Both transforms are computed once, and both run lock-step with the base sweep.

Lock-Step Rule
~~~~~~~~~~~~~~

Every sweep read in one expression must be the same sweep or a member of one ``SweepGroup``:

.. code-block:: python

    # OK: both from the same group
    with sweep_group():
        sweep_decl("a", "float")
        sweep_decl("b", "float")

    with for_("v", sweep("a") + sweep("b")):
        play("qubit", square_pulse(duration="50ns", amplitude=var("v")))

    # NOT OK: mixing independent sweeps
    sweep_decl("x", "float")
    sweep_decl("y", "float")
    with for_("v", sweep("x") + sweep("y")):  # ERROR: x and y are not lock-step
        ...

    # Workaround: declare them as a group
    with sweep_group():
        sweep_decl("x", "float")
        sweep_decl("y", "float")
    with for_("v", sweep("x") + sweep("y")):  # OK
        play("qubit", square_pulse(duration="50ns", amplitude=var("v")))

Sweeps and the Shape of Results
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A sweep declaration is a contract: it states a list the caller supplies, and only a ``for_``
consumes it. A declared sweep that no ``for_`` iterates is refused, naming it ("sweep(s) ['outer']
declared but never read"); a sweep may be iterated by several ``for_`` loops, each its own axis.
A program describes one run. Looping over runs, for example over a value the program doesn't
iterate, is the calling code's business, and so is the axis that loop gives the data.

The shape of a stored result comes from the loops around the store, not from the sweeps: each loop
the store doesn't fold is an axis of the result (see `Storing Results`_):

.. code-block:: python

    sweep_decl("amps", "float", unit="mV")
    var_decl("amp", "float", unit="mV")
    var_decl("iq", "complex", unit="mV")

    with repeat(100, var="shot"):
        with for_("amp", sweep("amps")):
            play("qubit", square_pulse(duration="50ns", amplitude=var("amp")))
            barrier("qubit", "readout")
            measure("readout", result_var="iq", duration="1us", amplitude="30mV",
                    integration=full_integration())
            store("iq", "iq", mode="average", fold=["shot"])  # shape: (len(amps),)

Affine Transforms and Materialisation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

When a sweep is transformed linearly (scale + offset), the backend can store it compactly as three
numbers instead of materializing the full array. To check whether an expression is affine:

.. code-block:: python

    from eq1_pulse.utilities.affine_form import affine_form

    expr_tree = sweep("vg") * ext("scale") + ext("offset")
    form = affine_form(expr_tree)

    if form is not None:
        # Affine: upload terms (one per sweep) and offset
        upload_affine(form)
    else:
        # Not affine: materialize the full array
        materialize(expr_tree)

This is optional — a generator calling neither function works fine, but the affine check is where
the difference between three numbers and ten thousand floats comes from.

Sweep Declaration Models and Program Invocation
-----------------------------------------------

The *Sweeps* section above shows how to declare and consume sweeps through the builder. This
section describes the model layer that sits underneath: the pydantic models that make up a sweep
declaration, their wire forms, and the payload a caller supplies when it invokes a stored program.

Models
~~~~~~

The model layer behind the builder lives in :mod:`eq1_pulse.models.sweeps`. Its central type is
:class:`~eq1_pulse.models.sweeps.SweepSpec`, the body of a sweep declaration: ``name`` and
``dtype`` plus the optional ``shape``, ``unit``, ``default`` and ``limits``.

Two operations carry that body:

* :class:`~eq1_pulse.models.sweeps.SweepDecl` -- the top-level form, a
  :class:`~eq1_pulse.models.sweeps.SweepSpec` plus the ``op_type`` discriminator
  ``"sweep_decl"``.
* :class:`~eq1_pulse.models.sweeps.SweepGroup` -- two or more
  :class:`~eq1_pulse.models.sweeps.SweepSpec` bodies advanced in lock-step, flattened onto one
  declaration. A group occupies exactly one level of nesting, and its members keep their own
  ``dtype``, ``unit`` and ``limits``.

The values a sweep takes are :data:`~eq1_pulse.models.sweeps.SweepValue`: a
:class:`~eq1_pulse.models.basic_types.LinSpace`, a :class:`~eq1_pulse.models.basic_types.Range`,
or a JSON array. :data:`~eq1_pulse.models.sweeps.SweepOp` is the discriminated union of the two
operations, selected by the sole key their wire object carries.

Wire Forms
~~~~~~~~~~

As with other operations, a sweep declaration serializes as a single-key object whose key names the
operation:

.. code-block:: json

    {"sweep_decl": {"name": "vg", "dtype": "float", "unit": "mV"}}

A compact default stays compact:

.. code-block:: json

    {"sweep_decl": {
      "name": "t_pi",
      "dtype": "float",
      "unit": "ns",
      "default": {"start": 0, "stop": 200, "num": 101}
    }}

An array default is the JSON array itself:

.. code-block:: json

    {"sweep_decl": {
      "name": "amp_seq",
      "dtype": "float",
      "unit": "mV",
      "default": [100, 0, 100, 50, 100, 25]
    }}

A group carries its members as a list of flat :class:`~eq1_pulse.models.sweeps.SweepSpec` bodies.
The ``sweep_group`` key appears once, on the container; the members are bare bodies, not wrapped in
``sweep_decl`` each:

.. code-block:: json

    {"sweep_group": {
      "sweeps": [
        {"name": "i_amp", "dtype": "float", "unit": "mV"},
        {"name": "drive_freq", "dtype": "float", "unit": "MHz"}
      ]
    }}

The :data:`~eq1_pulse.models.sweeps.SweepOp` union is selected by that sole key, so
``{"sweep_decl": {...}}`` and ``{"sweep_group": {...}}`` are the only two shapes a caller needs to
recognize. A flat object such as ``{"op_type": "sweep_decl", "name": "vg", "dtype": "float"}``
carries no sole key and is rejected.

Program Invocation
~~~~~~~~~~~~~~~~~~

A stored program is invoked by a :class:`~eq1_pulse.models.arguments.ProgramArguments` payload: a
scalar per declared parameter in ``parameters``, and a list of sweep levels in ``sweeps``,
outermost first.

.. code-block:: json

    {
      "parameters": {"n_shots": 1000},
      "sweeps": [
        {"detuning": {"mV": {"start": -20, "stop": 20, "num": 81}}},
        {
          "i_amp": {"mV": {"start": -1, "stop": 1, "num": 20}},
          "drive_freq": {"MHz": {"start": 4900, "stop": 5100, "num": 20}}
        },
        {"vg": {"start": -400, "stop": 400, "num": 20001}}
      ]
    }

Each element of ``sweeps`` is a *level*. A level with one entry supplies a single sweep; a level
with several supplies a :class:`~eq1_pulse.models.sweeps.SweepGroup`. The nesting the caller
believes in is therefore visible in the shape of the arguments.

A supplied sweep value is either a bare :data:`~eq1_pulse.models.sweeps.SweepValue`, taken to be in
the declared unit, or a :class:`~eq1_pulse.models.arguments.QualifiedSweepValue` that states its
unit explicitly:

.. code-block:: json

    {"vg": {"mV": {"start": 0, "stop": 100, "num": 11}}}

Matching a payload against a particular program is the job of
:func:`~eq1_pulse.utilities.check_arguments.check_arguments`. It is advisory -- nothing calls it
automatically -- and it returns a list of
:class:`~eq1_pulse.utilities.check_arguments.Finding` objects rather than raising on the first
problem. The checks, in order, are name coverage, unit agreement, nesting agreement, group
agreement, dtypes, sweep values (none empty, none negative where it is used as a duration), and
shape and limits. Units are compared as strings and never converted: supplying ``"V"`` for a
``"mV"`` declaration is a finding, but a value that states no unit is accepted as being in the
declared one.

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models.arguments import ProgramArguments
    from eq1_pulse.utilities.check_arguments import check_arguments

    with build_program() as program:
        sweep_decl("detuning", "float", unit="mV")
        var_decl("v", "float", unit="mV")
        with for_("v", sweep("detuning")):
            play("qubit", square_pulse(duration="50ns", amplitude=var("v")))

    arguments = ProgramArguments.model_validate({
        "sweeps": [{"detuning": {"mV": {"start": -20, "stop": 20, "num": 81}}}]
    })

    findings = check_arguments(program.body, arguments)
    # [] when the payload fits; one Finding per problem otherwise.

Control Flow
------------

Every loop aligns the channels its body uses: each pass starts with all of them together, as after a
``barrier()``, and what follows the loop on any of them starts when the last of them is done. Within a
pass they run independently, as anywhere. Channels the loop doesn't use aren't held up, so two loops
in a row on different channels run side by side. Channels that should loop independently of each other
need a loop each.

Repetition (repeat)
~~~~~~~~~~~~~~~~~~~

Execute a block a fixed number of times:

.. code-block:: python

    with repeat(count, var="shot"):
        # operations

Example:

.. code-block:: python

    with build_sequence() as seq:
        with repeat(100, var="shot"):
            play("qubit", square_pulse(duration="50ns", amplitude="50mV"))
            wait("qubit", duration="50ns")

Iteration (``for_``)
~~~~~~~~~~~~~~~~~~~~

Loop over a sequence of values:

.. code-block:: python

    with for_(variable_name, values, *, axis=None, order="linear", unroll=False):
        # operations

Values can be:

* Python ``range()`` objects
* Lists of numbers
* ``LinSpace`` objects for linear sweeps
* A declared sweep, ``sweep("vg")``, or a transform of one (``sweep("vg") * ext("gain")``)
* ``indices(n)``, the positions ``0`` to ``n - 1``

The loop is one loop in the program, compiled to one loop on the target, and an axis of each result
stored inside it, named by ``axis`` or the loop variable, unless the store folds it.

Example:

.. code-block:: python

    from eq1_pulse.models.basic_types import LinSpace

    with build_program() as program:
        var_decl("freq", "float", unit="MHz")
        var_decl("result", "complex", unit="mV")

        # Frequency sweep: absolute frequencies, 5.0 to 5.2 GHz
        freqs = LinSpace(start=5000.0, stop=5200.0, num=101)
        with for_("freq", freqs):
            set_frequency("qubit", var("freq"))
            play("qubit", pulse)
            barrier("qubit", "readout")  # measure after the pulse
            measure(
                "readout",
                result_var="result",
                duration="1us",
                amplitude="30mV",
                integration=demod_integration(),
            )
            store("spectrum", "result")  # shape: (101,)
            # The next pass's pulse waits for the measurement: the loop aligns its channels

**Several variables in lock-step.** A list of variables and a list of iterables advance together,
like Python's ``zip()``. Such a loop has no single variable to name its axis, so ``axis`` is
required:

.. code-block:: python

    with for_(["vg", "amp"], [range(0, 100, 10), LinSpace(start=10, stop=100, num=10)], axis="point"):
        play("p1", step_pulse(duration="1us", amplitude=var("vg")))
        play("qubit", square_pulse(duration="100ns", amplitude=var("amp")))

**Order.** ``order="zigzag"`` visits the values from both ends, ``0, N-1, 1, N-2, ...``, so each pair
of passes averages to the middle of the range, and a bias-T or DC block droops less. The results are
stored in grid order either way:

.. code-block:: python

    with for_("vg", range(-400, 401, 8), order="zigzag"):
        play("p1", step_pulse(duration="1us", amplitude=var("vg")))

**Unrolled loops.** ``unroll=True`` has the compiler write one copy of the body per value, each
seeing its value as a constant: for bodies that need a constant, such as a repetition count or a
waveform computed per value. The values are then fixed when the program is compiled, and changing
them recompiles it:

.. code-block:: python

    var_decl("n", "int")
    with for_("n", [1, 2, 4, 8], unroll=True):
        with repeat(var("n"), var="k"):
            play("qubit", pulse)

**Python loops as one axis** (``unrolled``). A Python loop runs when the program is built, so it
writes its body once per value. ``unrolled()`` keeps those copies together as one ``unrolled``
operation, an axis with the values as its coordinates, so a key stored in every copy gets that axis.
Use it when the body differs per value in ways one loop body can't express, such as channel names:

.. code-block:: python

    var_decl("iq", "complex", unit="mV")
    for q in unrolled("qubit", ["q1", "q2"]):
        play(f"{q}_drive", pulse)
        barrier(f"{q}_drive", f"{q}_readout")
        measure(f"{q}_readout", result_var="iq", duration="1us", amplitude="30mV",
                integration=full_integration())
        store("iq", "iq")  # shape: (2,), its axis "qubit"

The copies run one after another, as a loop's passes do: ``q2`` starts when ``q1`` is measured,
though the two share no channel. For qubits measured side by side, use a plain Python loop, and
``unrolled()`` only around the stores, which use no channel:

.. code-block:: python

    for q in ["q1", "q2"]:
        var_decl(f"iq_{q}", "complex", unit="mV")
        measure(f"{q}_readout", result_var=f"iq_{q}", duration="1us", amplitude="30mV",
                integration=full_integration())
    for q in unrolled("qubit", ["q1", "q2"]):
        store("iq", f"iq_{q}")  # shape: (2,), its axis "qubit"

A key stored in exactly one copy has no such axis, and one stored in some copies but not all is
refused.

Conditionals (``if_``, ``elif_``, ``else_``)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Run a block when a condition holds. An ``elif_`` or ``else_`` block directly after an ``if_``
block gives the other paths:

.. code-block:: python

    with if_(condition):
        # operations if the condition holds
    with elif_(other_condition):
        # operations if it doesn't, but the other one does
    with else_():
        # operations otherwise

A condition is a boolean variable or external constant, or an expression built with
:func:`~eq1_pulse.builder.expr`: a comparison, or ``and_``/``or_``/``not_`` over conditions.
Equality is spelled ``expr(a).eq(b)`` and ``expr(a).ne(b)``: ``==`` and ``!=`` compare the Python
objects, so ``if_(expr(var("n")) == 0)`` is refused rather than read as a condition that is never
true.

On the wire an ``else`` is a field of the ``if``, and an ``elif`` is an ``if`` standing alone in
the ``else`` of the one before:

.. code-block:: text

    {"if": {"cond": {"var": "state"}, "body": [...],
            "else": [{"if": {"cond": {"var": "other"}, "body": [...], "else": [...]}}]}}

Only the path taken takes time: a skipped body is not padded to the length of the other. Where a
target can't skip outright, a compiler may leave a residual on the skipped path, a few
nanoseconds per skipped instruction, and reports it. A branch on a measured result waits until the target delivers the result: a
compiler delays it by that latency and reports the delay. In a ``strict()`` block neither is
allowed, so write the waits yourself. A frame change inside a body happens only on the path it is
written on.

Example, active reset:

.. code-block:: python

    var_decl("raw", "complex", unit="mV")
    var_decl("state", "bool")

    measure(
        "readout",
        result_var="raw",
        duration="1us",
        amplitude="30mV",
        integration=demod_integration(),
    )

    discriminate(
        target="state",
        source="raw",
        threshold="0.5mV"
    )

    with if_("state"):
        # Qubit was in |1>, flip it back
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
    with else_():
        # Qubit was in |0>, wait as long
        wait("qubit", duration="100ns")

Switch (``switch_``, ``case_``, ``default_``)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Run the case whose integer literals match a value. Inside a ``switch_`` block write ``case_``
blocks, then at most one ``default_`` block, and nothing else:

.. code-block:: python

    var_decl("outcome", "int")
    # ... measure two qubits and compute outcome, 0 to 3 ...
    with switch_("outcome"):
        with case_(1):
            play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))
        with case_(2, 3):
            play("q2_drive", square_pulse(duration="20ns", amplitude="100mV"))
        with default_():
            wait("q1_drive", duration="20ns")

The value is an integer: a literal, a variable, a parameter or an external constant, or an
arithmetic expression. A condition is refused (use ``if_``), and so is a value declared ``bool``,
``float`` or ``complex``. A case matches one or more integer literals, and each literal belongs to
one case. There is no fall-through: one body runs, or none when no case matches and there is no
``default``.

On the wire:

.. code-block:: text

    {"switch": {"value": {"var": "outcome"},
                "cases": [{"match": [1], "body": [...]}, {"match": [2, 3], "body": [...]}],
                "default": [...]}}

A ``switch`` is timed as the ``if``/``elif`` chain it stands for: only the path taken takes time.
For stored results it is a conditional with one branch per case and one for the ``default``, which
is the empty path when there is none: under a buffered axis a key stored in every case is still
missing on that path, so give the switch a ``default`` that stores it too. A switch whose value is
fixed before the run (literals, parameters and external constants) is checked one case at a time,
as a fixed ``if`` is.

While Loops (``while_``)
~~~~~~~~~~~~~~~~~~~~~~~~

Run a block while a condition holds, checked before each pass:

.. code-block:: python

    with while_(condition, axis="attempt", max_passes=3):
        # operations

``while_(True, ...)`` runs until a :func:`~eq1_pulse.builder.break_` leaves it. A ``while`` loop
has no counter, so its axis name is required. In 1.0 every store inside a ``while`` folds it: its
number of passes is known only at run time.

``max_passes`` is a hard stop: the loop ends after that many passes, as if its condition had
failed. It takes a literal, a parameter or an external constant. It gives a compiler a bound, for
unrolling, padding and worst-case timing, and stops a program waiting forever on a condition that
never fails. Without it the loop is unbounded, which is allowed: a compiler refuses the loop only
where its target needs a bound.

Example, repeat until success, at most three attempts:

.. code-block:: python

    var_decl("raw", "complex", unit="mV")
    var_decl("ok", "bool")

    with while_(True, axis="attempt", max_passes=3):
        play("q1_drive", square_pulse(duration="40ns", amplitude="80mV"))
        barrier("q1_drive", "q1_readout")
        measure("q1_readout", result_var="raw", duration="1us", amplitude="30mV",
                integration=demod_integration())
        assign("ok", expr(var("raw")).real > 0.2)
        with if_("ok"):
            break_()

Leaving a Loop (``break_``, ``continue_``)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``break_()`` leaves the innermost enclosing ``for_``, ``repeat`` or ``while_`` loop;
``continue_()`` goes on to its next pass. Both are refused outside a loop, and directly inside an
:func:`~eq1_pulse.builder.unrolled` loop, which is a Python loop: use Python's own ``break`` and
``continue`` there. On the wire they are the bare tags ``"break"`` and ``"continue"``.

A pass cut short stores nothing, so every store inside a loop that a ``break_`` or ``continue_``
acts on must fold that loop. A ``break_`` in an inner loop doesn't affect the outer one.

Storing Results
---------------

The ``store()`` function saves a variable's value as a result:

.. code-block:: python

    store(key, source, *, mode=None, fold=())

Every loop enclosing the store is an axis of the result, outermost first, unless it is listed in
``fold`` by its axis name. With nothing folded, each pass fills its own slot, chosen by the loop
coordinates, and there is no ``mode``. When ``fold`` names a loop, ``mode`` must say how the folded
loops are folded:

* ``"last"`` - the last value
* ``"average"`` - the mean
* ``"count"`` - the number of true values

A ``mode`` without a ``fold``, or a ``fold`` without a ``mode``, is refused. A
:func:`~eq1_pulse.builder.trace` writes its result directly, with the same ``mode`` and ``fold``
rules (see `Trace Acquisition`_). A loop whose length is known only at run time must be folded, and so must a ``while`` loop and a loop a ``break_`` or ``continue_`` may
leave early. A folded mean is over the passes that actually stored, not over the nominal count.

One key may be stored on mutually exclusive paths, the branches of an ``if_``/``else_`` or the
cases of a ``switch_``: under a loop that is an axis, a key must be stored on every path, since a pass that doesn't store it would leave its slot unfilled.
Every store of one key has the same mode, folds, loops and source: a source of the same type and
shape. A ``bool`` stored on one path and a ``float`` on the other is refused.

A condition that reads only parameters, external constants and literals is decided before the
run, when the arguments are bound, so its two branches never meet in one run. Each is checked as if
it were the only one: the stores of one key may differ between the branches, and a key stored on
one branch alone is fine under any loop. That key is then missing from the results of a run that
takes the other branch.

.. code-block:: python

    param_decl("averaged", "bool")

    with repeat(1000, var="shot"):
        ...
        with if_(var("averaged")):
            store("p", "s", mode="average", fold=["shot"])
        with else_():
            store("p", "s")  # every shot

Example:

.. code-block:: python

    var_decl("result", "complex", unit="mV")

    with for_("amp", range(0, 100, 5)):
        play("qubit", square_pulse(duration="100ns", amplitude=var("amp")))
        barrier("qubit", "readout")
        measure(
            "readout",
            result_var="result",
            duration="1us",
            amplitude="30mV",
            integration=full_integration(),
        )
        store("rabi_data", "result")  # one value per amplitude: the loop is an axis

Advanced Patterns
-----------------

Nested Subsequences
~~~~~~~~~~~~~~~~~~~

Group operations into a nested sequence with ``sub_sequence()``; declarations made inside it end
with it:

.. code-block:: python

    with build_program() as program:
        with sub_sequence():
            play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
        wait("qubit", duration="100ns")
        with sub_sequence():
            play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

To reuse a block, write it once as a function decorated with ``@nested_sequence``: each call adds
it as a nested sequence (see `Creating Reusable Building Blocks`_).

Multi-Channel Synchronization
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Coordinate operations across channels:

.. code-block:: python

    with build_program() as program:
        var_decl("result1", "complex", unit="mV")
        var_decl("result2", "complex", unit="mV")

        # Prepare both qubits
        play("qubit1", prep_pulse)
        play("qubit2", prep_pulse)

        # Ensure both are ready before entangling
        barrier("qubit1", "qubit2")

        # Two-qubit gate (simultaneous pulses)
        play("qubit1", entangling_pulse_q1)
        play("qubit2", entangling_pulse_q2)

        # Synchronize before measurement
        barrier("qubit1", "qubit2")

        # Simultaneous readout
        measure(
            "qubit1",
            result_var="result1",
            duration="1us",
            amplitude="30mV",
            integration=demod_integration(),
        )
        measure(
            "qubit2",
            result_var="result2",
            duration="1us",
            amplitude="30mV",
            integration=demod_integration(),
        )

Complete Example
----------------

Here's a complete Rabi oscillation experiment:

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models.basic_types import LinSpace

    # Build an amplitude Rabi program
    with build_program() as rabi:
        # Declare variables
        var_decl("amp", "float", unit="mV")
        var_decl("raw", "complex", unit="mV")
        var_decl("state", "bool")

        # Sweep amplitude from 0 to 100 mV
        amplitude_sweep = LinSpace(start=0.0, stop=100.0, num=50)

        with repeat(1000, var="shot"):
            with for_("amp", amplitude_sweep):
                # Apply variable-amplitude pulse
                play("qubit", square_pulse(duration="100ns", amplitude=var("amp")))

                # Measure, after the pulse: the channels run independently until aligned
                barrier("qubit", "readout")
                measure(
                    "readout",
                    result_var="raw",
                    duration="1us",
                    amplitude="30mV",
                    integration=demod_integration(),
                )

                # Discriminate
                discriminate(
                    target="state",
                    source="raw",
                    threshold="0.5mV"
                )

                # The excited-state population at each amplitude: the mean over the shots.
                # "shot" is folded; "amp" stays an axis, so the result has shape (50,)
                store("population", "state", mode="average", fold=["shot"])

                # Wait for qubit to relax, from the end of the measurement
                barrier("qubit", "readout")
                wait("qubit", duration="10us")

    # Store it: the program's JSON document
    print(rabi.model_dump_json(indent=2))

This sweeps the drive amplitude, 1000 shots at each value, and stores the excited-state population
at each amplitude.

JSON Output
~~~~~~~~~~~

The program's JSON document, with short objects kept on one line:

.. code-block:: json

    {
      "eq1_pulse": "1.0",
      "channels": {"qubit": {"direction": "out"}, "readout": {"direction": "inout"}},
      "body": [
        {"var_decl": {"dtype": "float", "unit": "mV", "name": "amp"}},
        {"var_decl": {"dtype": "complex", "unit": "mV", "name": "raw"}},
        {"var_decl": {"dtype": "bool", "name": "state"}},
        {
          "repeat": {
            "count": 1000,
            "var": "shot",
            "body": [
              {
                "for": {
                  "var": "amp",
                  "items": {"start": 0.0, "stop": 100.0, "num": 50},
                  "body": [
                    {
                      "play": {
                        "channel": "qubit",
                        "pulse": {
                          "pulse_type": "square",
                          "duration": {"ns": 100},
                          "amplitude": {"var": "amp"}
                        }
                      }
                    },
                    {"barrier": {"channels": ["qubit", "readout"]}},
                    {
                      "measure": {
                        "channel": "readout",
                        "pulse": {"pulse_type": "square", "duration": {"us": 1}, "amplitude": {"mV": 30}},
                        "var": "raw",
                        "integration": {"integration_type": "demod"}
                      }
                    },
                    {"discriminate": {"target": "state", "source": "raw", "threshold": {"mV": 0.5}}},
                    {
                      "store": {"key": "population", "source": "state", "mode": "average", "fold": ["shot"]}
                    },
                    {"barrier": {"channels": ["qubit", "readout"]}},
                    {"wait": {"channels": ["qubit"], "duration": {"us": 10}}}
                  ]
                }
              }
            ]
          }
        }
      ]
    }

The JSON structure shows:

1. **The root object**: the format version, and the channels the program uses with the direction
   each needs (``readout`` is measured on, which plays and records, so it is ``inout``)
2. **Variable declarations**: the amplitude, the raw measurement and the discriminated state
3. **The shot loop**, ``repeat`` with its counter ``shot``, around **the amplitude loop**, ``for``
   over 50 values from 0 to 100 mV
4. **The loop body**:

   - **Play operation**: the variable-amplitude square pulse on the qubit channel
   - **Barrier**: the readout waits for the pulse; the channels run independently until aligned
   - **Measurement**: ``measure`` plays the readout pulse and records its response on the readout channel
   - **Discrimination**: a threshold comparison classifying the qubit's state
   - **Data storage**: the state averaged over the folded ``shot`` loop
   - **Barrier and wait**: the qubit relaxing from the end of the measurement

This JSON can be passed to a compiler for control hardware, or used for simulation and analysis.

Pulse Sequence Visualization
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The diagram below shows how the JSON structure translates into a concrete pulse sequence timeline:

.. plot::
   :align: center
   :caption: Pulse sequence timing diagram showing three iterations.

   from pulse_sequence_diagram import create_pulse_sequence_diagram
   create_pulse_sequence_diagram()

The visualization shows three iterations of the 50-iteration loop, displaying the temporal structure:

- **Drive pulses** (purple): Applied on the qubit channel with increasing amplitude (25 mV, 50 mV, 75 mV shown). Pulse duration is 100 ns.
- **Readout pulses** (orange): Applied on the readout channel immediately after each drive pulse. Fixed at 30 mV amplitude and 1 μs duration.
- **Wait periods** (gray dashed): 10 μs relaxation time on both channels to allow the qubit to return to ground state before the next iteration.

Each iteration follows the same temporal pattern: drive → readout → wait. The amplitude sweep from 0 to 100 mV across all 50 iterations enables calibration of the π pulse amplitude for this qubit.

Creating Reusable Building Blocks
----------------------------------

For complex pulse programs, you'll often want to create reusable, modular building blocks that encapsulate common operations. The builder provides the ``@nested_sequence`` decorator for this purpose.

The ``@nested_sequence`` Decorator
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Use ``@nested_sequence`` to create reusable operation blocks in sequence contexts. Functions decorated with ``@nested_sequence`` automatically create a :func:`sub_sequence` when called.

**Basic Usage:**

.. code-block:: python

    from eq1_pulse.builder import *

    @nested_sequence
    def hadamard_gate(qubit: str):
        """Apply a Hadamard gate."""
        play(qubit, square_pulse(duration="20ns", amplitude="100mV"))
        shift_phase(qubit, "90deg")
        play(qubit, square_pulse(duration="20ns", amplitude="100mV"))
        shift_phase(qubit, "-90deg")

    @nested_sequence
    def x_gate(qubit: str):
        """Apply an X gate."""
        play(qubit, square_pulse(duration="20ns", amplitude="150mV"))

    @nested_sequence
    def readout_sequence(readout_ch: str, result_var: str):
        """Perform readout measurement: the readout pulse and its record, together."""
        measure(readout_ch, result_var=result_var, duration="1us", amplitude="50mV",
                integration=full_integration())

    # Use the building blocks in a sequence
    with build_sequence() as seq:
        var_decl("readout", "complex", unit="mV")

        hadamard_gate("qubit0")
        x_gate("qubit0")
        hadamard_gate("qubit0")

        barrier("qubit0", "readout0")  # the readout waits for the gates
        readout_sequence("readout0", "readout")

**Key Points:**

- The decorated function is called normally with its parameters
- It automatically creates a ``sub_sequence`` in the current context
- The function returns :obj:`None` (operations are added to the context)
- Can only be used in sequence contexts (raises error otherwise)
- Decorated functions can call other ``@nested_sequence`` decorated functions

**Visual Explanation:**

The diagram below illustrates how ``@nested_sequence`` eliminates manual context management:

.. plot::
   :align: center
   :caption: @nested_sequence decorator usage comparison.

   from nested_sequence_diagram import create_nested_sequence_diagram
   create_nested_sequence_diagram()

Without the decorator, you must manually create ``sub_sequence()`` contexts. With ``@nested_sequence``, simply calling the function automatically creates the sub-sequence, making code cleaner and more reusable.

**Composing Building Blocks:**

You can compose building blocks together:

.. code-block:: python

    @nested_sequence
    def bell_state_prep(qubit1: str, qubit2: str):
        """Prepare a Bell state between two qubits."""
        hadamard_gate(qubit1)  # Call another decorated function
        # Simplified CNOT implementation
        play(qubit1, square_pulse(duration="30ns", amplitude="120mV"))
        play(qubit2, square_pulse(duration="30ns", amplitude="120mV"))

    with build_sequence() as seq:
        bell_state_prep("qubit0", "qubit1")
        # Multiple readouts
        var_decl("result0", "complex", unit="mV")
        var_decl("result1", "complex", unit="mV")
        barrier("qubit0", "qubit1", "readout0", "readout1")
        readout_sequence("readout0", "result0")
        readout_sequence("readout1", "result1")

.. note::

    A ``@nested_schedule`` decorator also exists for the unused, experimental schedule builder
    (:mod:`eq1_pulse.builder.experimental`), together with a side-by-side comparison against
    ``@nested_sequence`` -- see :doc:`/experimental/schedule`.

Best Practices
~~~~~~~~~~~~~~

1. **Descriptive names**: Use clear function names that describe the operation:

   .. code-block:: python

       @nested_sequence
       def pi_pulse(qubit: str):  # Good
           """Apply a π pulse."""
           ...

       @nested_sequence
       def do_stuff(ch: str):  # Avoid
           ...

2. **Add docstrings**: PulseProgram what your building blocks do:

   .. code-block:: python

       @nested_sequence
       def ramsey_sequence(qubit: str, delay: str):
           """Ramsey sequence with variable delay.

           Applies π/2 - delay - π/2 sequence for T2* measurement.

           :param qubit: Target qubit channel
           :param delay: Free evolution time between π/2 pulses
           """
           ...

3. **Use type hints**: Help users understand parameter types:

   .. code-block:: python

       @nested_sequence
       def readout_sequence(
           readout_ch: str,
           result_var: str
       ) -> None:
           ...

4. **Parameterize building blocks**: Make them flexible and reusable:

   .. code-block:: python

       @nested_sequence
       def variable_amplitude_pulse(
           channel: str,
           duration: str,
           amplitude: str,
           shape: str = "square"
       ):
           """Pulse with configurable parameters."""
           if shape == "square":
               play(channel, square_pulse(duration=duration, amplitude=amplitude))
           elif shape == "sine":
               play(channel, sine_pulse(
                   duration=duration,
                   amplitude=amplitude,
                   frequency="50MHz"
               ))

Complete Example
~~~~~~~~~~~~~~~~

Here's a complete example combining these building blocks for a multi-qubit experiment:

.. code-block:: python

    from eq1_pulse.builder import *

    # ========== Gate library (sequences) ==========

    @nested_sequence
    def x90_gate(qubit: str):
        """π/2 rotation around X axis."""
        play(qubit, square_pulse(duration="10ns", amplitude="100mV"))

    @nested_sequence
    def x_gate(qubit: str):
        """π rotation around X axis."""
        play(qubit, square_pulse(duration="20ns", amplitude="100mV"))

    @nested_sequence
    def y_gate(qubit: str):
        """π rotation around Y axis."""
        shift_phase(qubit, "90deg")
        play(qubit, square_pulse(duration="20ns", amplitude="100mV"))
        shift_phase(qubit, "-90deg")

    # ========== Readout ==========

    def dispersive_readout(qubit: str, readout: str, result: str):
        """Standard dispersive readout, after the qubit's gates."""
        barrier(qubit, readout)
        measure(readout, result_var=result, duration="2us", amplitude="40mV",
                integration=full_integration())

    # ========== Use in sequence context ==========

    with build_sequence() as seq:
        var_decl("state", "complex", unit="mV")

        # Build up gates using sequence blocks
        x90_gate("q0")
        x_gate("q0")
        y_gate("q0")
        x90_gate("q0")

        # Readout
        dispersive_readout("q0", "readout0", "state")

This example demonstrates:

- Simple gate operations as ``@nested_sequence`` blocks
- Reusing plain building-block functions alongside decorated ones
- Composing a complete experiment from small, named pieces
