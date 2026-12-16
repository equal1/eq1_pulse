Basic Usage Examples
====================

.. note::

   These examples are provided for **illustration purposes only** and may not represent realistic experimental parameters or physical hardware configurations. They demonstrate the API usage patterns rather than actual quantum device specifications.

This page demonstrates basic usage of the eq1_pulse builder interface with simple, focused examples.

Creating a Simple Sequence
---------------------------

The most basic pulse sequence applies operations sequentially:

.. code-block:: python

    from eq1_pulse.builder import *

    # Create a sequence context
    with build_sequence() as seq:
        # Play a square pulse on the drive channel
        play("drive", square_pulse(duration="10us", amplitude="100mV"))

        # Play a sine pulse on readout
        play("readout", sine_pulse(
            duration="5us",
            amplitude="50mV",
            frequency="5GHz"
        ))

    # The sequence is now built and available in 'seq'
    print(seq.model_dump_json(indent=2))

Pulse Sequence Diagram
~~~~~~~~~~~~~~~~~~~~~~~

.. plot::
   :align: center
   :caption: Pulse sequence showing square pulse on drive channel and sine pulse on readout channel.

   from basic_usage_diagram import create_basic_usage_diagram
   create_basic_usage_diagram()

JSON Output
~~~~~~~~~~~

.. code-block:: json

    [
      {
        "play": {
          "channel": "drive",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 10
            },
            "amplitude": {
              "mV": 100
            }
          }
        }
      },
      {
        "play": {
          "channel": "readout",
          "pulse": {
            "pulse_type": "sine",
            "duration": {
              "us": 5
            },
            "amplitude": {
              "mV": 50
            },
            "frequency": {
              "GHz": 5
            }
          }
        }
      }
    ]

Synchronizing Channels with Barriers
-------------------------------------

Use ``barrier()`` to synchronize multiple channels:

.. code-block:: python

    with build_sequence() as seq:
        # First set of pulses (can execute in parallel)
        play("drive", square_pulse(duration="10us", amplitude="100mV"))
        play("readout", square_pulse(duration="5us", amplitude="50mV"))

        # Wait for both channels to complete
        barrier("drive", "readout")

        # After barrier, these start at the same time
        play("drive", square_pulse(duration="20us", amplitude="80mV"))
        play("readout", square_pulse(duration="20us", amplitude="40mV"))

Pulse Sequence Diagram
~~~~~~~~~~~~~~~~~~~~~~~

.. plot::
   :align: center
   :caption: Barrier synchronization between drive and readout channels.

   from barrier_diagram import create_barrier_diagram
   create_barrier_diagram()

JSON Output
~~~~~~~~~~~

.. code-block:: json

    [
      {
        "play": {
          "channel": "drive",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 10
            },
            "amplitude": {
              "mV": 100
            }
          }
        }
      },
      {
        "play": {
          "channel": "readout",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 5
            },
            "amplitude": {
              "mV": 50
            }
          }
        }
      },
      {
        "barrier": {
          "channels": [
            "drive",
            "readout"
          ]
        }
      },
      {
        "play": {
          "channel": "drive",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 20
            },
            "amplitude": {
              "mV": 80
            }
          }
        }
      },
      {
        "play": {
          "channel": "readout",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 20
            },
            "amplitude": {
              "mV": 40
            }
          }
        }
      }
    ]


Using Repetition
----------------

Repeat a block of operations a fixed number of times:

.. code-block:: python

    with build_sequence() as seq:
        # Repeat 10 times
        with repeat(10, var="shot"):
            play("qubit", square_pulse(duration="50ns", amplitude="100mV"))
            wait("qubit", duration="50ns")

This creates 10 identical pulse-wait cycles.

JSON Output
~~~~~~~~~~~

.. code-block:: json

    [
      {
        "repeat": {
          "count": 10,
          "body": [
            {
              "play": {
                "channel": "qubit",
                "pulse": {
                  "pulse_type": "square",
                  "duration": {
                    "ns": 50
                  },
                  "amplitude": {
                    "mV": 100
                  }
                }
              }
            },
            {
              "wait": {
                "channels": [
                  "qubit"
                ],
                "duration": {
                  "ns": 50
                }
              }
            }
          ]
        }
      }
    ]

Iterating with ``for_`` Loops
------------------------------

Loop over a range of values:

.. code-block:: python

    with build_sequence() as seq:
        # Declare loop variable
        var_decl("freq", "float", unit="MHz")

        # Iterate from 4000 to 6000 MHz in steps of 100
        with for_("freq", range(4000, 6000, 100)):
            # Set frequency to loop variable
            set_frequency("qubit", var("freq"))

            # Play pulse
            play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

            # Wait between iterations
            wait("qubit", duration="100ns")

Linear Sweep with LinSpace
~~~~~~~~~~~~~~~~~~~~~~~~~~~

For precise linear sweeps, use ``LinSpace``:

.. code-block:: python

    from eq1_pulse.models.basic_types import LinSpace

    with build_sequence() as seq:
        var_decl("amplitude", "float", unit="mV")

        # 50 evenly-spaced points from 0 to 100 mV
        amp_sweep = LinSpace(start=0.0, stop=100.0, num=50)

        with for_("amplitude", amp_sweep):
            play("qubit", square_pulse(
                duration="100ns",
                amplitude=var("amplitude")
            ))
            wait("qubit", duration="10us")

Basic Measurement
-----------------

Perform a measurement and store the result:

.. code-block:: python

    with build_sequence() as seq:
        # Declare variable to store result
        var_decl("result", "complex", unit="mV")

        # Apply excitation pulse
        play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

        # Measure the qubit
        measure(
            "qubit",
            result_var="result",
            duration="1us",
            amplitude="30mV",
            integration=demod_integration(),
        )

The measurement result is stored in the ``result`` variable.

JSON Output
~~~~~~~~~~~

.. code-block:: json

    [
      {
        "var_decl": {
          "dtype": "complex",
          "unit": "mV",
          "name": "result"
        }
      },
      {
        "play": {
          "channel": "qubit",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "ns": 100
            },
            "amplitude": {
              "mV": 50
            }
          }
        }
      },
      {
        "play": {
          "channel": "qubit",
          "pulse": {
            "pulse_type": "square",
            "duration": {
              "us": 1
            },
            "amplitude": {
              "mV": 30
            }
          }
        }
      },
      {
        "record": {
          "channel": "qubit",
          "var": "result",
          "duration": {
            "us": 1
          },
          "integration": {
            "integration_type": "demod"
          }
        }
      }
    ]


Measurement with Discrimination
--------------------------------

Measure and classify the result into a binary state:

.. code-block:: python

    with build_sequence() as seq:
        # Declare variables
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")

        # Apply π pulse
        play("qubit", square_pulse(duration="50ns", amplitude="100mV"))

        # Measure
        measure(
            "qubit",
            result_var="raw_result",
            duration="1us",
            amplitude="30mV",
            integration=demod_integration()
        )

        # Discriminate
        discriminate(
            target="qubit_state",
            source="raw_result",
            threshold="0.5mV"
        )

        # qubit_state is True if raw_result > threshold

Conditional Operations
----------------------

Execute operations based on a measurement outcome:

.. code-block:: python

    with build_sequence() as seq:
        var_decl("result", "complex", unit="mV")

        # Measure
        measure("qubit", result_var="result", duration="1us", amplitude="50mV",
                integration=demod_integration())

        # Apply correction if result indicates excited state
        with if_("result"):
            play("qubit", square_pulse(duration="50ns", amplitude="100mV"))

With else clause:

.. code-block:: python

    with build_sequence() as seq:
        var_decl("raw", "complex", unit="mV")
        var_decl("state", "bool")

        measure(
            "qubit",
            result_var="raw",
            duration="1us",
            amplitude="30mV",
            integration=demod_integration()
        )

        discriminate(
            target="state",
            source="raw",
            threshold="0.5mV"
        )

        with if_("state"):
            # State is |1>
            play("qubit", square_pulse(duration="50ns", amplitude="100mV"))
        with else_():
            # State is |0>
            play("qubit", square_pulse(duration="25ns", amplitude="50mV"))

Storing Results
---------------

Store measurement results to a named stream:

.. code-block:: python

    with build_sequence() as seq:
        var_decl("result", "complex", unit="mV")
        var_decl("i", "float", unit="mV")

        # Sweep and store
        sweep = LinSpace(start=0.0, stop=100.0, num=50)

        with for_("i", sweep):
            play("qubit", square_pulse(duration="100ns", amplitude=var("i")))
            measure("qubit", result_var="result", duration="1us", amplitude="30mV",
                    integration=demod_integration())

            # Store to a result: one value per sweep point
            store("sweep_data", "result")

Every loop enclosing a ``store`` is an axis of its result -- here ``i``, 50 values -- unless the
store lists it in ``fold``; nothing is folded implicitly. ``mode`` says how the folded loops are
folded:

* ``"last"`` (the default) - the last value
* ``"average"`` - the mean, as for averaging over shots: ``store("iq", "result", mode="average", fold=["shot"])``
* ``"count"`` - the number of true values
* ``"trace"`` - an array a ``trace`` writes, every bin kept, the folded loops averaged

A ``repeat`` loop is named by its counter, ``repeat(1000, var="shot")``, so that it can be folded or
kept as an axis of single-shot results.

Using Schedules
---------------

For explicit timing control, schedules provide reference-point positioning instead of
implicit sequential ordering. Schedules are an unused, experimental API pending removal —
see :mod:`eq1_pulse.builder.experimental`. New code should express timing with sequences.

.. code-block:: python

    from eq1_pulse.builder import experimental

    with experimental.build_schedule() as sched:
        # First operation (starts at default time)
        op1 = experimental.play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

        # Second operation starts 500ns after first one ends
        op2 = experimental.play(
            "qubit",
            square_pulse(duration="100ns", amplitude="30mV"),
            ref_op=op1,
            ref_pt="end",
            rel_time="500ns"
        )

        # Readout starts when second pulse starts
        experimental.play(
            "readout",
            square_pulse(duration="1us", amplitude="20mV"),
            ref_op=op2,
            ref_pt="start",
            ref_pt_new="start",
            rel_time="0ns"
        )

Schedule Diagram
~~~~~~~~~~~~~~~~

.. plot::
   :align: center
   :caption: Schedule showing ref_op timing relationships between operations.

   from experimental.schedule_refop_diagram import create_schedule_refop_diagram
   create_schedule_refop_diagram()

Working with Different Pulse Shapes
------------------------------------

Square Pulse
~~~~~~~~~~~~

Constant amplitude:

.. code-block:: python

    pulse = square_pulse(duration="100ns", amplitude="50mV")

    # Phase is carried by the complex amplitude, not a separate parameter:
    pulse = square_pulse(duration="100ns", amplitude=phase(deg=90) @ "50mV")

External Pulse
~~~~~~~~~~~~~~

For pulse shapes not defined internally (e.g., Gaussian envelopes or DRAG pulses), use ``external_pulse()`` to reference an external pulse generation function:

.. code-block:: python

    # Example: Reference an external Gaussian pulse function
    pulse = external_pulse(
        function="pulse_library.gaussian",
        duration="200ns",
        amplitude="50mV",
        params={
            "sigma": "40ns",      # Width parameter
            "frequency": "5.2GHz",
        },
    )

.. code-block:: python

    # Example: Reference an external DRAG pulse function
    pulse = external_pulse(
        function="pulse_library.drag_pulse",
        duration="200ns",
        amplitude="50mV",
        params={
            "sigma": "40ns",
            "beta": 0.5,          # DRAG parameter
            "frequency": "5.2GHz",
        },
    )

.. note::

   The ``external_pulse()`` function references external pulse generation code. The function names (e.g., ``"pulse_library.gaussian"``) are illustrative examples. Actual implementations depend on your target platform.

Setting Phase and Frequency
----------------------------

Absolute Settings
~~~~~~~~~~~~~~~~~

.. code-block:: python

    with build_sequence() as seq:
        # Set absolute frequency
        set_frequency("qubit", frequency="5.2GHz")

        # Set absolute phase
        set_phase("qubit", phase="90deg")

        play("qubit", pulse)

Relative Shifts
~~~~~~~~~~~~~~~

.. code-block:: python

    with build_sequence() as seq:
        # Shift frequency by offset
        shift_frequency("qubit", "100MHz")

        # Shift phase by offset
        shift_phase("qubit", "45deg")

        play("qubit", pulse)

Complete Example: Simple Experiment
------------------------------------

Here's a complete example combining multiple concepts:

.. code-block:: python

    from eq1_pulse.builder import *
    from eq1_pulse.models.basic_types import LinSpace

    # Build a frequency sweep experiment
    with build_sequence() as seq:
        # Declare variables
        var_decl("freq", "float", unit="GHz")
        var_decl("result", "complex", unit="mV")
        var_decl("state", "bool")

        # Frequency sweep from 5.0 to 5.5 GHz
        freq_sweep = LinSpace(start=5.0, stop=5.5, num=50)

        # Repeat experiment 100 times for averaging
        with repeat(100, var="shot"):
            with for_("freq", freq_sweep):
                # Set frequency
                set_frequency("qubit", var("freq"))

                # Apply excitation pulse
                play("qubit", square_pulse(duration="100ns", amplitude="50mV"))

                # Measure
                measure(
                    "qubit",
                    result_var="result",
                    duration="1us",
                    amplitude="30mV",
                    integration=demod_integration(),
                )

                # Discriminate
                discriminate(
                    target="state",
                    source="result",
                    threshold="0.5mV"
                )

                # Store result: averaged over shots, one value per frequency
                store("spectroscopy", "state", mode="average", fold=["shot"])

                # Wait for qubit to relax
                wait("qubit", duration="10us")

    # Export the sequence
    json_output = seq.model_dump_json(indent=2)
    print(json_output)

This creates a complete spectroscopy experiment that:

1. Sweeps frequency from 5.0 to 5.5 GHz
2. Applies an excitation pulse at each frequency
3. Measures and discriminates the result
4. Stores averaged results
5. Repeats 100 times for statistics

Next Steps
----------

* Try modifying these examples for your hardware
* Explore :doc:`spin_qubit_rabi` for more complex experiments
* Read the :doc:`/user_guide/builder_guide` for complete API documentation
