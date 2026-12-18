.. eq1lab documentation master file, created by
   sphinx-quickstart on Tue Aug  6 14:36:35 2024.
   You can adapt this file completely to your liking, but it should at least
   contain the root `toctree` directive.

eq1_pulse: Pulse-Level Quantum Programming
===========================================

``eq1_pulse`` is a Python library for creating hardware-agnostic pulse-level quantum programs. It provides a flexible intermediate representation for quantum operations with precise control over timing, amplitudes, phases, and frequencies.

.. toctree::
   :maxdepth: 2
   :caption: User Guide

   user_guide/index

.. toctree::
   :maxdepth: 2
   :caption: Examples

   examples/index

.. toctree::
   :maxdepth: 1
   :caption: Experimental (unused, pending removal)

   experimental/schedule

.. toctree::
   :maxdepth: 3
   :caption: API Reference

   autoapi/eq1_pulse/models/index.rst

   autoapi/eq1_pulse/utilities/index.rst

Quick Links
-----------

* :doc:`user_guide/introduction` - Get started with eq1_pulse
* :doc:`user_guide/builder_guide` - Learn the builder interface
* :doc:`user_guide/format` - What a 1.0 program means, for compilers and other consumers
* :doc:`user_guide/migration` - Moving a 0.x program to 1.0
* :doc:`examples/basic_usage` - Simple examples to try
* :doc:`examples/spin_qubit_rabi` - Rabi oscillation experiments
* :doc:`examples/spin_qubit_t2star` - Coherence time measurements

Key Features
------------

* **Hardware-agnostic** pulse program representation, stated precisely enough for an
  ahead-of-time compiler
* **Builder interface** for intuitive program construction
* **Versioned programs**: ``{"eq1_pulse": "1.0", "channels": {...}, "body": [...]}``, naming the
  channels each program uses
* **Type-safe** models with automatic validation, including physical dimensions
* **Control flow**: loops, ``if``/``elif``/``else``, ``switch``, ``while``, ``break`` and
  ``continue``, unrolled loops, and strict (gapless) blocks
* **Frames**: phase offsets, absolute frequencies and synchronised phase resets
* **Measurement** operations with discrimination, and raw traces
* **Results shaped by their loops**: every loop is an axis of what is stored inside it, unless the
  store folds it
* **Durations** rounded to a target's timing grid, or refused off it
* **Pulse functions**: externally defined envelopes, with their parameters checked and sampled
* **JSON serialization**, with a committed JSON Schema and OpenAPI description

Installation
------------

.. code-block:: bash

    pip install eq1_pulse@git+https://github.com/equal1/eq1_pulse.git

Quick Example
-------------

.. code-block:: python

    from eq1_pulse.builder import *

    with build_program() as program:
        # Play a pulse
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

        # Measure
        var_decl("result", "complex", unit="mV")
        measure("qubit", result_var="result", duration="1us", amplitude="30mV",
                integration=full_integration())

    # Store it: the program's JSON document
    print(program.model_dump_json(indent=2))


Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
