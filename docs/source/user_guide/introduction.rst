Introduction to eq1_pulse
==========================

Overview
--------

``eq1_pulse`` is a Python library that provides a uniform and portable intermediate representation for pulse-level quantum programs. It enables you to describe quantum operations at the pulse level with precise control over timing, amplitudes, phases, and frequencies.

The library is designed to:

* Provide a **hardware-agnostic** representation of pulse programs
* Represent a program as a **pulse program**: a versioned object naming the channels it uses and
  holding its operations, which run in order with implicit, earliest-possible-start timing
* State what a program means to a compiler: frames, durations on a target's timing grid, and the
  shape of every result (:doc:`format`)
* Enable **control flow** including loops, conditionals, and branching
* Offer a **builder interface** for intuitive pulse program construction
* Support **quantum measurements** with discrimination and conditional feedback
* Maintain **type safety** with Pydantic-based models

Key Features
------------

Hardware-Agnostic Design
~~~~~~~~~~~~~~~~~~~~~~~~

Programs written with ``eq1_pulse`` are portable across different quantum hardware platforms. The library focuses on the logical description of pulse operations rather than hardware-specific implementation details.

Pulse Programs and Sequences
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Pulse programs**
    A :class:`~eq1_pulse.models.PulseProgram` is what is stored and compiled: the format version,
    the configured channels the program uses, and its operations. Stored, it is a JSON document,
    ``{"eq1_pulse": "1.0", "channels": {...}, "body": [...]}``. Build one with ``build_program()``.

**Sequences**
    Ordered operations where timing is implicit. Each operation follows the previous one on the same
    channel. A program's body is a sequence; ``build_sequence()`` builds one without the program
    around it.

.. note::

    An explicitly-timed **schedule** model also exists (:mod:`eq1_pulse.builder.experimental`), but it is
    unused and scheduled for removal -- see :doc:`/experimental/schedule`.

Rich Type System
~~~~~~~~~~~~~~~~

Built on Pydantic models, the library provides:

* Type-safe construction and validation
* Automatic unit conversion (e.g., ``V`` ↔ ``mV``, ``s`` ↔ ``ns``)
* Arithmetic, logical and comparison operations (e.g., `+`, `*`, `==`, `>`)
* Dimension checks: adding a time to a voltage, or giving a voltage where a duration belongs, is
  refused
* JSON serialization/deserialization
* A committed JSON Schema and OpenAPI description (``schema/``), each field marked with the
  resource it names, its physical dimension and when its value may be known

Builder Interface
~~~~~~~~~~~~~~~~~

A Pythonic context manager-based API for constructing pulse programs:

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program() as program:
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))
        var_decl("result", "complex", unit="mV")
        measure("qubit", result_var="result", duration="1us", amplitude="30mV",
                integration=full_integration())
        store("result", "result")

Installation
------------

Using pip from GitHub:

.. code-block:: bash

    pip install eq1_pulse@git+https://github.com/equal1/eq1_pulse.git

For development installation:

.. code-block:: bash

    git clone https://github.com/equal1/eq1_pulse.git
    cd eq1_pulse
    pip install -e .

Quick Start
-----------

Here's a minimal pulse program:

.. code-block:: python

    from eq1_pulse.builder import *

    # Build a program; its channels are filled in from the operations
    with build_program() as program:
        # Play a square pulse on the 'drive' channel
        play("drive", square_pulse(duration="10us", amplitude="100mV"))

        # Wait for 5 microseconds
        wait("drive", duration="5us")

        # Play another pulse
        play("drive", square_pulse(duration="20us", amplitude="50mV" @ phase(deg=90)))

    # Store it: the program's JSON document
    print(program.model_dump_json(indent=2))

Core Concepts
-------------

Channels
~~~~~~~~

Operations name channels. A channel is a timeline: it plays or records one thing at a time. The
channels are configured outside the program, and a program declares the ones it uses, each with the
direction it needs (``out``, ``in`` or ``inout``); ``build_program()`` fills these in from the
operations. Examples:

* ``"qubit"`` - qubit control
* ``"drive"`` - drive/excitation
* ``"readout"`` - measurement/readout

Pulses
~~~~~~

Pulses are waveforms with defined shape, duration, amplitude, and optional frequency/phase:

* **Square pulse** - constant amplitude, with optional linear rise/fall
* **Step pulse** - a level the channel holds afterwards, reached with an optional linear ramp
* **Sine pulse** - a complex envelope over the channel's carrier, optionally a chirp; its
  frequencies are sidebands relative to the carrier
* **Externally defined pulse** - a named function generating the envelope, such as a Gaussian or
  DRAG pulse, optionally registered with :mod:`eq1_pulse.pulse_functions`
* **Arbitrary pulse** - user-defined waveform samples with interpolation

Channels, Lines and Frames
~~~~~~~~~~~~~~~~~~~~~~~~~~

* A **channel** is a timeline: it plays or records one thing at a time. On Qblox it is a sequencer,
  on QUA an element.
* A **line** is the physical output or input a channel uses: a Qblox port, a QUA controller port.
  Several channels may use one line, and their plays are summed.
* A **frame** is frequency and phase state: a Qblox clock, a QUA oscillator. Each channel has one.
  Channels share a frame only where the channel map says so, and a frame operation acts on every
  channel sharing it.
* The **channel map**, which line and frame stand behind each channel name, is the target's
  configuration, not part of a program. A program's meaning is relative to the channel map it is
  compiled against, as it is relative to its calibration values.
* Channels are not assumed phase-coherent with each other: ``reset_phase()`` resets the frames of
  the channels it names, carrier and offset both to 0. A program starts with each frame at the frequency the
  channel map gives it, an offset of 0 and its carrier reset, and nothing carries over between runs.

Basic Types
~~~~~~~~~~~

The library provides precise types for physical quantities:

* ``Duration`` - time intervals (nonnegative)
* ``Time`` - absolute or relative time points
* ``Frequency`` - oscillation frequencies
* ``Amplitude`` - complex voltage amplitudes
* ``Voltage``, ``Magnitude`` - real voltages
* ``Angle`` / ``Phase`` - rotation angles/phase shifts
* ``Threshold`` - discrimination thresholds

Variables
~~~~~~~~~

Named variables store measurement results or sweep parameters:

.. code-block:: python

    var_decl("result", "complex", unit="mV")
    var_decl("amplitude", "float", unit="mV")

Control Flow
~~~~~~~~~~~~

**Repetition**
    Repeat operations a fixed number of times:

    .. code-block:: python

        with repeat(10, var="shot"):
            play("qubit", pulse)

**Iteration**
    Loop over a range or sequence of values; ``order="zigzag"`` visits them from both ends, and
    ``unroll=True`` makes each value a constant in its own copy of the body:

    .. code-block:: python

        var_decl("freq", "float", unit="MHz")
        with for_("freq", range(5100, 5200, 10)):  # an absolute frequency, 5.10 to 5.19 GHz
            set_frequency("qubit", var("freq"))
            play("qubit", pulse)

    A Python loop marked as one axis, for bodies that differ per value:

    .. code-block:: python

        for q in unrolled("qubit_index", ["q1", "q2"]):
            play(q, pulse)

**Loops with a condition**
    Repeat while a condition holds, at most ``max_passes`` times; ``break_()`` and ``continue_()``
    leave a loop or go on to its next pass:

    .. code-block:: python

        with while_(var("state"), axis="attempt", max_passes=5):
            play("qubit", correction_pulse)
            barrier("qubit", "readout")
            measure("readout", result_var="iq", duration="1us", amplitude="30mV",
                    integration=full_integration())
            discriminate("state", "iq", threshold="0.5mV")

**Conditionals**
    Execute operations based on measurement outcomes:

    .. code-block:: python

        with if_("state"):
            play("qubit", correction_pulse)
        with else_():
            wait("qubit", duration="20ns")

    ``elif_()`` adds a further condition. Or pick one of several paths by an integer outcome:

    .. code-block:: python

        with switch_("outcome"):
            with case_(1):
                play("q1", correction_pulse)
            with case_(2, 3):
                play("q2", correction_pulse)

**Strict blocks**
    Operations that must run back to back, with no gap a compiler might insert:

    .. code-block:: python

        with strict():
            play("drive", pulse)
            play("readout", readout_pulse)

Next Steps
----------

* :doc:`builder_guide` - Detailed guide to the builder interface
* :doc:`format` - What a 1.0 program means, for compilers and other consumers
* :doc:`migration` - Moving a 0.x program to 1.0
* :doc:`/examples/index` - Example programs and tutorials
* :doc:`/autoapi/eq1_pulse/models/index` - API reference
