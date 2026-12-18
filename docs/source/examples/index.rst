Examples and Tutorials
======================

This section provides practical examples of using the eq1_pulse library for common quantum computing experiments, with a focus on spin qubit applications.

.. toctree::
   :maxdepth: 2
   :caption: Examples:

   basic_usage
   builder_examples
   sub_sequence_examples
   external_block_examples
   expression_examples
   spin_qubit_rabi
   spin_qubit_t2star

Overview
--------

The examples are organized by complexity and application:

Basic Usage
~~~~~~~~~~~

Simple examples demonstrating core concepts:

* Creating programs and sequences
* Playing pulses
* Using control flow (loops, conditionals)
* Performing measurements

See :doc:`basic_usage` for quick reference snippets.

Builder Interface Examples
~~~~~~~~~~~~~~~~~~~~~~~~~~

Complete examples of builder patterns and features:

**Core Builder Examples** (:doc:`builder_examples`)
    Programs and sequences, control flow, measurements, and a complete program.

**Sub-Sequence Examples** (:doc:`sub_sequence_examples`)
    Modular composition with implicit timing using sub-sequences.

**External Block Examples** (:doc:`external_block_examples`)
    Reserving channels for opaque, externally defined operations.

**Expression Examples** (:doc:`expression_examples`)
    Computed values built from variables and external constants with ``expr()`` -- arithmetic,
    comparison, logical connectives, function calls, and the expression wire format.

.. note::

   Explicitly-timed schedules (``build_schedule()``) are an unused, experimental API pending
   removal -- see :doc:`/experimental/schedule`.

Spin Qubit Experiments
~~~~~~~~~~~~~~~~~~~~~~~

Complete experimental protocols for spin qubit characterization:

**Rabi Oscillations** (:doc:`spin_qubit_rabi`)
    Calibrate pulse parameters and measure qubit properties by sweeping amplitude, duration, or frequency.

**T2* Dephasing** (:doc:`spin_qubit_t2star`)
    Measure coherence times using Ramsey and echo sequences to characterize noise and optimize qubit performance.

Running the Examples
--------------------

All example scripts are located in the ``examples/`` directory of the repository:

.. code-block:: bash

    cd eq1_pulse
    python examples/builder_example.py
    python examples/sub_sequence_example.py
    python examples/external_block_example.py
    python examples/expression_ramsey.py
    python examples/spin_qubit_rabi.py
    python examples/spin_qubit_t2star.py

Each script will:

1. Build pulse programs using the builder interface
2. Print progress and descriptions
3. Output the programs' JSON documents
4. Display expected experimental results

Example Output
--------------

When you run an example, you'll see output like:

.. code-block:: text

    ======================================================================
    Example 1: Amplitude Rabi Oscillation
    ======================================================================
    Sweep drive amplitude to calibrate π pulse

    Created program with 4 operations
    {
      "eq1_pulse": "1.0",
      "channels": {
        ...
      },
      "body": [
        ...
      ]
    }


Understanding the JSON Output
------------------------------

The JSON output is the program's JSON document, its portable form. Key sections:

**Program Structure**:

.. code-block:: json

    {
      "eq1_pulse": "1.0",
      "channels": {"qubit": {"direction": "out"}, "readout": {"direction": "inout"}},
      "body": [ /* ... */ ]
    }

A program names the format version and the channels it uses, each with the direction it needs, and
holds an ordered list of operations.

**Control Flow**:

.. code-block:: json

    {
      "for": {
        "var": "amp",
        "items": {
          "start": 0,
          "stop": 100,
          "num": 50
        },
        "body": [ /*...*/ ]
      }
    }

Loops sweep over parameter ranges.

**Operations**:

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

Individual pulse operations with all parameters specified.

Modifying Examples
------------------

The examples are designed to be easily modified for your specific hardware:

Adjusting Parameters
~~~~~~~~~~~~~~~~~~~~

Edit pulse parameters to match your qubit:

.. code-block:: python

    # Change pulse duration
    play("qubit", square_pulse(
        duration="50ns",  # Was 100ns
        amplitude="80mV"
    ))

    # Adjust sweep range
    amplitude_sweep = LinSpace(
        start=0.0,
        stop=200.0,  # Was 100.0
        num=100      # More points
    )

Changing Channel Names
~~~~~~~~~~~~~~~~~~~~~~

Use channel names that match your hardware:

.. code-block:: python

    # Instead of generic "qubit"
    play("Q1_XY", pulse)
    barrier("Q1_XY", "Q1_RO")
    measure("Q1_RO", ...)

Adding Measurements
~~~~~~~~~~~~~~~~~~~

Extend sequences with additional measurements:

.. code-block:: python

    # Add intermediate measurement, and discriminate it to a bool
    measure("qubit", result_var="mid_result", ...)
    discriminate("mid_state", "mid_result", threshold="0.5mV")

    # Conditional on the discriminated result: a complex value is not a condition
    with if_("mid_state"):
        play("qubit", correction_pulse)

Next Steps
----------

After exploring the examples:

1. **Read the builder guide**: :doc:`/user_guide/builder_guide` for detailed API documentation
2. **Check the API reference**: :doc:`/autoapi/eq1_pulse/models/index` for complete model specifications
3. **Adapt for your hardware**: Modify examples to match your quantum processor
4. **Create custom sequences**: Build your own experiments using the patterns shown
