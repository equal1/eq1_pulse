Migrating from 0.x to 1.0
=========================

1.0 changes the builder API and the wire format. This page lists each change that breaks a 0.x
program or its JSON, and what to write instead. The :doc:`builder_guide` covers each feature in
full.

Programs
--------

A 1.0 program's JSON document has a root object: the format version, the channels the program uses,
and the body. In 0.x, a sequence's operations were written out as they were.

.. code-block:: text

    0.x:  [ {"play": ...}, {"repeat": ...} ]
    1.0:  {"eq1_pulse": "1.0", "channels": {"q1_drive": {"direction": "out"}}, "body": [ ... ]}

Build one with :func:`~eq1_pulse.builder.build_program`. It infers each channel's direction from
the operations that use it, and checks the whole program when the block closes:

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program() as program:
        play("q1_drive", square_pulse(duration="20ns", amplitude="100mV"))

    wire = program.model_dump(mode="json")

:func:`~eq1_pulse.builder.build_sequence` still builds a bare sequence, but only a
:class:`~eq1_pulse.models.PulseProgram` is checked as a whole program.

Loops
-----

Every loop is an axis of the results stored inside it, so every loop is named.

- ``repeat(n)`` becomes ``repeat(n, var="shot")``. The counter runs from 0 to ``n - 1``, and its
  name is the axis name unless ``axis=`` gives another. On the wire, ``"var"`` is required.
- A ``for_`` over several iterables in lock-step needs ``axis=``: it has several variables, and
  none of them names the axis.

Storing results
---------------

In 0.x, ``store`` with ``mode="average"`` averaged over everything around it, and the default mode,
``"last"``, kept the last value. In 1.0, every loop around a store is an axis of the result unless
the store *folds* it, and ``mode`` says how the folded passes combine. ``mode`` is given exactly
when ``fold`` names a loop.

.. code-block:: text

    0.x:  store("p1", "s", mode="average")      # averaged over every enclosing loop
    0.x:  store("p1", "s")                       # the last value

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program():
        sweep_decl("vg", "float", unit="mV")
        var_decl("v", "float", unit="mV")
        var_decl("s", "bool")
        with for_("v", sweep("vg")):
            with repeat(1000, var="shot"):
                record("q1_readout", "s", duration="1us", integration=full_integration())
                store("p1", "s", mode="average", fold=["shot"])   # one mean per gate voltage
                store("last", "s", mode="last", fold=["shot"])    # the last shot, per voltage
                store("shots", "s")                               # every shot: axes v, shot

To reproduce 0.x's ``average`` exactly, fold every enclosing loop. Usually you want to fold only
the shots. ``"count"`` works the same way.

A stored array variable needs named axes, which come after the loop axes:
``var_decl("iq", "complex", shape=(4,), axes=("qubit",))``.

Traces
------

A trace no longer goes through a variable and a ``store`` with ``mode="trace"``: that mode is gone.
It writes its result key directly, with its own axis, ``sample``.

.. code-block:: text

    0.x:  var_decl("raw", "complex", shape=(1000,))
          trace("ro", "raw", duration="1us", integration=full_integration())
          store("adc", "raw", mode="trace")

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program():
        with repeat(1000, var="shot"):
            trace("ro", "adc", duration="1us", time_of_flight="200ns", mode="average", fold=["shot"])

``dtype`` is ``"float"`` (the default, one input) or ``"complex"`` (two inputs, I + jQ), and
``unit`` is ``"V"`` (the default) or ``"mV"``. On the wire, ``trace`` takes ``"key"``, ``"dtype"``,
``"unit"``, ``"mode"`` and ``"fold"`` instead of ``"var"`` and ``"integration"``.

Measurements
------------

The builder's ``measure()`` no longer takes a pair of channels. In 0.x, ``measure(("drive",
"readout"), ...)`` played on the first channel and recorded on the second; it now raises
``TypeError``. Write the ``play`` and the ``record`` on their own channels, after a ``barrier`` on
both, so that they start together:

.. code-block:: text

    0.x:  measure(("drive", "readout"), result_var="s", duration="1us", amplitude="50mV",
                  integration=full_integration())

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program():
        var_decl("s", "complex", unit="mV")
        barrier("drive", "readout")
        play("drive", square_pulse(duration="1us", amplitude="50mV"))
        record("readout", "s", duration="1us", integration=full_integration())

With one channel, 0.x's ``measure()`` wrote a ``play`` followed by a ``record``. Operations on one
channel run one after another, so the record began only after the pulse had ended. 1.0's
``measure()`` writes one ``measure`` operation, which plays the pulse and records the response
together. It also takes any pulse in place of ``duration`` and ``amplitude``, and a
``time_of_flight``. A stored 0.x program with the ``play`` and the ``record`` still validates and
keeps its meaning.

0.x described ``time_of_flight`` only as a delay before an acquisition starts. 1.0 says how it
affects timing. An acquisition's window opens one time of flight after the operation starts and
lasts its duration. The channel moves on when the duration has passed, and the window stays open
behind it. Anything that aligns the channel, such as a ``barrier`` or the end of a loop pass, waits
for the window to close; a ``play`` or ``wait`` on the channel doesn't. A 0.x program that played on
a channel straight after a ``record`` on it, expecting the record to hold the channel until its
window closed, needs ``wait(channel, duration="stretch")`` in between: it waits exactly until the
window closes.

Conditionals
------------

``if_``'s argument is renamed from ``var`` to ``cond``, and on the wire ``{"if": {"var": ...}}``
becomes ``{"if": {"cond": ...}}``. A call that passes the condition positionally is unchanged.
``elif_`` and ``else_`` are new.

Discrimination
--------------

``discriminate`` no longer accepts ``project="phase"``, which compared the result's angle with a
threshold in volts. ``"real"``, ``"imag"`` and ``"abs"`` remain. To separate results by their
angle, turn the boundary between them upright with ``rotation`` and compare the ``"real"`` part.

DC compensation
---------------

``duration=None`` meant "reset", and is replaced by ``"reset"``. ``compensate_dc`` takes one or more
channels, and the wire field ``"channel"`` becomes the list ``"channels"``.

.. code-block:: text

    0.x:  compensate_dc("g1", duration=None)
          {"dc_comp": {"channel": "g1", "duration": null}}

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program():
        compensate_dc("g1", duration="reset")
        play("g1", square_pulse(duration="1us", amplitude="20mV"))
        compensate_dc("g1", "g2", duration="auto", max_amp="100mV")

The wire form is ``{"dc_comp": {"channels": ["g1"], "duration": "reset"}}``. ``"auto"`` needs
``max_amp``: the compiler picks the shortest duration whose compensating amplitude stays within it.

Frequencies, phases and sine pulses
-----------------------------------

0.x said only that these operations set or shift "the channel's" frequency or phase. 1.0 states
what they mean, and two meanings may differ from what a 0.x program assumed:

* **A sine pulse's frequency is relative to the carrier.** ``sine_pulse`` is a complex envelope,
  ``A·exp(i·2π·((f₁ − f₀)/(2T)·t + f₀)·t)``, played on top of the frame's carrier: its
  ``frequency`` and ``to_frequency`` are sidebands, at most half the target's sample rate either way.
  A 0.x program that gave a carrier frequency there (``"5GHz"``) needs the sideband instead, with
  the carrier set by ``set_frequency``.
* **``set_frequency`` takes an absolute frequency**, such as a qubit's; the compiler subtracts the
  local oscillator. A 0.x program that gave an intermediate frequency needs the absolute one.

The rest only states what targets already did: ``set_phase`` sets the offset over the running
carrier, ``shift_phase`` adds to it, frequency changes are continuous, and a frame change is held
until the next play or record. ``reset_phase`` is new: it resets the frames of the channels it
names, every declared channel when it names none, carrier and offset both to 0.

Durations
---------

Nothing to migrate in a program. A program may now say ``"durations": "exact"`` to have a
compiler refuse a duration off its target's grid instead of rounding it, and a duration may be
written in ``ps``.

In Python, ``Time.ns`` now rounds a tie away from zero, as a compiler rounds a duration onto its
grid: ``Duration(us=0.0025).ns`` is 3, where 0.x gave 2 (half to even). The new ``Time.ps`` rounds
the same way.

The published schema
--------------------

The JSON Schema and OpenAPI files are committed under ``schema/``, replacing the untracked
``output/``, and are regenerated with ``python -m eq1_pulse.schema``. Fields carry ``x-eq1-*``
marks (resource, dimension, stage) for code generators and compilers.

Wire changes at a glance
------------------------

=============================  ==========================================================
0.x                            1.0
=============================  ==========================================================
a list of operations           ``{"eq1_pulse": "1.0", "channels": {...}, "body": [...]}``
``repeat`` without ``var``     ``"var"`` required
``store`` ``"mode"``           given exactly when ``"fold"`` names an enclosing loop
store mode ``"trace"``         removed: ``trace`` writes ``"key"`` directly
``trace`` ``"var"``            ``"key"``, ``"dtype"``, ``"unit"``, ``"mode"``, ``"fold"``
``trace`` ``"integration"``    removed
``if`` ``"var"``               ``"cond"``, with an optional ``"else"``
``dc_comp`` ``"channel"``      ``"channels"``, a list
a channel as ``{"ext": ...}``  removed: a channel is always a name
``dc_comp`` ``null`` duration  ``"reset"``
``sine`` ``"frequency"``       relative to the carrier: a sideband, not a carrier frequency
``set_frequency``              an absolute frequency, not one relative to the oscillator
``discriminate`` ``"phase"``   removed: ``"real"``, ``"imag"`` or ``"abs"`` after a ``"rotation"``
=============================  ==========================================================

New in 1.0, nothing to migrate: ``elif``; ``while``, ``break`` and ``continue``; ``switch``;
strict blocks; unrolled loops, as ``for_(..., unroll=True)`` or the builder's ``unrolled()``;
``for_(..., order="zigzag")``; ramps on ``step_pulse``; the ``measure`` and ``measure_trace``
operations; a ``time_of_flight`` on the builder's ``record()`` (the wire form had it already);
``wait(..., duration="stretch")``; ``real``, ``imag`` and ``conj``; ``discriminate`` over a linear
combination of records; ``reset_phase``; a ``duration`` on ``set_frequency`` and
``shift_frequency``; ``"durations"``; the ``ps`` unit; dimension checks on expressions; the
pulse-function registry (``eq1_pulse.pulse_functions``).
