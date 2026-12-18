#!/usr/bin/env python3
"""T2* (dephasing time) measurement for spin qubits.

This script demonstrates how to implement T2* dephasing measurements
using the builder interface. T2* characterizes the inhomogeneous dephasing
time of a qubit, which includes both intrinsic decoherence and quasi-static
noise sources.

For spin qubits, T2* measurements are used to:
- Characterize charge noise and nuclear spin bath
- Optimize qubit operating points
- Assess qubit quality and identify noise sources
- Determine limits for gate operation fidelity

T2* is measured using a Ramsey experiment: π/2 - wait(τ) - π/2 - measure
The oscillating signal decays with characteristic time T2*.

Note:
    These examples are for illustration purposes only and may not represent
    realistic experimental parameters or physical hardware configurations.
"""

# ruff: noqa: SIM117 RUF100

import sys
from pathlib import Path

# Add src to path for development
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from eq1_pulse.builder import *
from eq1_pulse.models.basic_types import LinSpace

SHOTS = 1000  # shots averaged at each sweep point


def example_basic_t2star():
    """Example 1: Basic T2* (Ramsey) measurement.

    Standard Ramsey sequence to measure dephasing time.
    Applies π/2 - τ - π/2 sequence and sweeps the free evolution time τ.
    """
    print("=" * 70)
    print("Example 1: Basic T2* Ramsey Measurement")
    print("=" * 70)
    print("π/2 - wait(τ) - π/2 sequence to measure dephasing")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare tau variable with unit
        var_decl("tau", "float", unit="us")

        # Sweep free evolution time from 0 to 10 μs in 100 steps
        delay_sweep = LinSpace(start=0.0, stop=10.0, num=100)

        with repeat(SHOTS, var="shot"):
            with for_("tau", delay_sweep):
                # First π/2 pulse (superposition)
                play(
                    "qubit",
                    square_pulse(
                        duration="25ns",  # π/2 pulse duration
                        amplitude="80mV",  # Calibrated amplitude
                    ),
                )

                # Free evolution time (variable)
                wait("qubit", duration=var("tau"))  # tau in μs

                # Second π/2 pulse (projection)
                play(
                    "qubit",
                    square_pulse(
                        duration="25ns",
                        amplitude="80mV",
                    ),
                )

                # Measurement via sensor (complex variable with demod)
                barrier("qubit", "readout")  # measure after the pulse
                measure(
                    "readout",
                    result_var="raw_result",
                    duration="1us",
                    amplitude="50mV",
                    integration=demod_integration(),
                )
                discriminate(
                    target="qubit_state",
                    source="raw_result",
                    threshold="0.5mV",
                )

                # Store result
                store("ramsey", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait for qubit to relax
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="20us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Damped oscillation")
    print("T2*: Extract from exponential decay envelope")
    print("Detuning: Extract from oscillation frequency")
    print()
    return program


def example_t2star_with_detuning():
    """Example 2: T2* measurement with intentional detuning.

    Add a known detuning to create faster oscillations, making it
    easier to observe both the oscillation frequency and decay.
    """
    print("=" * 70)
    print("Example 2: T2* with Detuning")
    print("=" * 70)
    print("Add detuning to observe oscillations more clearly")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare tau variable with unit
        var_decl("tau", "float", unit="us")

        # Detuning from qubit resonance (in MHz)
        detuning = "5MHz"  # Creates oscillations at 5 MHz

        # Sweep delay time
        delay_sweep = LinSpace(start=0.0, stop=5.0, num=150)

        with repeat(SHOTS, var="shot"):
            with for_("tau", delay_sweep):
                # Apply detuning
                shift_frequency("qubit", detuning)

                # π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Free evolution
                wait("qubit", duration=var("tau"))  # tau in μs

                # π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Reset frequency
                shift_frequency("qubit", "-5MHz")

                # Measure via sensor (complex variable with demod)
                barrier("qubit", "readout")  # measure after the pulse
                measure(
                    "readout",
                    result_var="raw_result",
                    duration="1us",
                    amplitude="50mV",
                    integration=demod_integration(),
                )
                discriminate(
                    target="qubit_state",
                    source="raw_result",
                    threshold="0.5mV",
                )

                # Store
                store("ramsey_detuned", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="20us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Oscillating signal with exponential decay")
    print("Oscillation frequency = detuning frequency")
    print()
    return program


def example_t2star_echo():
    """Example 3: Spin echo (Hahn echo) for T2 measurement.

    Spin echo refocuses low-frequency noise to measure the intrinsic
    T2 time (> T2*). Sequence: π/2 - τ/2 - π - τ/2 - π/2
    """
    print("=" * 70)
    print("Example 3: Spin Echo (T2 measurement)")
    print("=" * 70)
    print("π/2 - τ/2 - π - τ/2 - π/2 to refocus slow noise")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare tau variable with unit
        var_decl("tau", "float", unit="us")

        # Sweep total evolution time
        delay_sweep = LinSpace(start=0.0, stop=20.0, num=100)

        with repeat(SHOTS, var="shot"):
            with for_("tau", delay_sweep):
                # First π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Wait τ/2
                # Note: Would need tau/2 calculation in real implementation
                wait("qubit", duration=var("tau"))  # tau/2 in μs

                # π pulse (refocusing)
                play(
                    "qubit",
                    square_pulse(
                        duration="50ns",  # Twice the π/2 duration
                        amplitude="80mV",
                    ),
                )

                # Wait τ/2
                wait("qubit", duration=var("tau"))  # tau/2 in μs

                # Final π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Measure via sensor (complex variable with demod)
                barrier("qubit", "readout")  # measure after the pulse
                measure(
                    "readout",
                    result_var="raw_result",
                    duration="1us",
                    amplitude="50mV",
                    integration=demod_integration(),
                )
                discriminate(
                    target="qubit_state",
                    source="raw_result",
                    threshold="0.5mV",
                )

                # Store
                store("echo", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="30us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Slower decay than T2* (T2 > T2*)")
    print("T2: Intrinsic decoherence time without low-frequency noise")
    print()
    return program


def example_cpmg_sequence():
    """Example 4: CPMG (Carr-Purcell-Meiboom-Gill) for enhanced T2.

    Multiple π pulses to further suppress noise and measure T2.
    Sequence: π/2 - [τ/2 - π - τ/2]_n - π/2
    """
    print("=" * 70)
    print("Example 4: CPMG Sequence (Dynamical Decoupling)")
    print("=" * 70)
    print("Multiple refocusing pulses for noise suppression")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare tau variable with unit
        var_decl("tau", "float", unit="us")

        # Number of refocusing pulses
        n_pulses = [1, 2, 4, 8, 16]
        var_decl("n", "int")

        # Sweep evolution time
        delay_sweep = LinSpace(start=0.0, stop=50.0, num=50)

        with repeat(SHOTS, var="shot"):
            with for_("n", n_pulses):
                with for_("tau", delay_sweep):
                    # Initial π/2 pulse
                    play(
                        "qubit",
                        square_pulse(duration="25ns", amplitude="80mV"),
                    )

                    # Apply n refocusing pulses
                    # Note: In real implementation, would repeat based on n
                    with repeat(16, var="pulse"):  # Max number
                        # Wait τ/(2n)
                        wait("qubit", duration="100ns")  # Simplified

                        # π pulse
                        play(
                            "qubit",
                            square_pulse(duration="50ns", amplitude="80mV"),
                        )

                        # Wait τ/(2n)
                        wait("qubit", duration="100ns")

                    # Final π/2 pulse
                    play(
                        "qubit",
                        square_pulse(duration="25ns", amplitude="80mV"),
                    )

                    # Measure via sensor (complex variable with demod)
                    barrier("qubit", "readout")  # measure after the pulse
                    measure(
                        "readout",
                        result_var="raw_result",
                        duration="1us",
                        amplitude="50mV",
                        integration=demod_integration(),
                    )
                    discriminate(
                        target="qubit_state",
                        source="raw_result",
                        threshold="0.5mV",
                    )

                    # Store
                    store("cpmg", "qubit_state", mode="average", fold=["shot"])  # population per point

                    # Wait
                    barrier("qubit", "readout")  # relax after the measurement
                    wait("qubit", duration="50us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Extended coherence time with more pulses")
    print("Useful for identifying noise spectrum")
    print()
    return program


def example_t2star_vs_magnetic_field():
    """Example 5: T2* as a function of magnetic field.

    The magnet is set outside the program, between runs: a program describes one run, and looping
    over runs is the caller's job. Each run is a Ramsey measurement at one field, with the qubit's
    Larmor frequency at that field given as a parameter. Running it once per field maps out the
    dephasing landscape and finds the best operating points.
    """
    print("=" * 70)
    print("Example 5: T2* vs Magnetic Field")
    print("=" * 70)
    print("One run per field value, to find the optimal operating point (sweet spot)")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # The Larmor frequency at the field the caller has set, bound for each run
        param_decl("f_larmor", "float", unit="GHz")
        var_decl("tau", "float", unit="us")

        # Delay sweep
        delay_sweep = LinSpace(start=0.0, stop=10.0, num=80)

        # Drive at the Larmor frequency for this run's field
        set_frequency("qubit", var("f_larmor"))

        with repeat(SHOTS, var="shot"):
            with for_("tau", delay_sweep):
                # Ramsey sequence
                # π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Free evolution
                wait("qubit", duration=var("tau"))  # tau in μs

                # π/2 pulse
                play(
                    "qubit",
                    square_pulse(duration="25ns", amplitude="80mV"),
                )

                # Measure via sensor (complex variable with demod)
                barrier("qubit", "readout")  # measure after the pulse
                measure(
                    "readout",
                    result_var="raw_result",
                    duration="1us",
                    amplitude="50mV",
                    integration=demod_integration(),
                )
                discriminate(
                    target="qubit_state",
                    source="raw_result",
                    threshold="0.5mV",
                )

                # Store
                store("ramsey", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="20us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Run it once per field B, binding f_larmor to about 28 MHz/mT x B (g = 2)")
    print("Expected result: T2* at each field; sweet spots where it peaks")
    print()
    return program


def example_phase_tomography():
    """Example 6: Phase tomography to extract full qubit state.

    Measure in different bases by varying the phase of the final π/2 pulse.
    This gives more information than just Z-basis measurement.
    """
    print("=" * 70)
    print("Example 6: Phase Tomography During Ramsey")
    print("=" * 70)
    print("Measure qubit state in different bases")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare variables with units
        var_decl("tau", "float", unit="us")
        var_decl("phi", "float", unit="deg")

        # Delay sweep
        delay_sweep = LinSpace(start=0.0, stop=5.0, num=50)

        # Phase sweep for tomography
        phase_sweep = LinSpace(start=0.0, stop=360.0, num=8)

        with repeat(SHOTS, var="shot"):
            with for_("tau", delay_sweep):
                with for_("phi", phase_sweep):
                    # First π/2 pulse
                    play(
                        "qubit",
                        square_pulse(duration="25ns", amplitude="80mV"),
                    )

                    # Free evolution
                    wait("qubit", duration=var("tau"))  # tau in μs

                    # Set phase for second pulse
                    set_phase("qubit", var("phi"))  # phi in degrees

                    # Second π/2 pulse with phase
                    play(
                        "qubit",
                        square_pulse(duration="25ns", amplitude="80mV"),
                    )

                    # Reset phase
                    set_phase("qubit", "0deg")

                    # Measure via sensor (complex variable with demod)
                    barrier("qubit", "readout")  # measure after the pulse
                    measure(
                        "readout",
                        result_var="raw_result",
                        duration="1us",
                        amplitude="50mV",
                        integration=demod_integration(),
                    )
                    discriminate(
                        target="qubit_state",
                        source="raw_result",
                        threshold="0.5mV",
                    )

                    # Store
                    store("tomography", "qubit_state", mode="average", fold=["shot"])  # population per point

                    # Wait
                    barrier("qubit", "readout")  # relax after the measurement
                    wait("qubit", duration="20us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Complete qubit state evolution on Bloch sphere")
    print("Extract both amplitude and phase of coherences")
    print()
    return program


def main():
    """Run all T2* measurement examples."""
    print()
    print("*" * 70)
    print("T2* DEPHASING MEASUREMENTS FOR SPIN QUBITS")
    print("*" * 70)
    print()
    print("These examples demonstrate coherence time characterization")
    print("experiments using the builder interface.")
    print()

    example_basic_t2star()
    example_t2star_with_detuning()
    example_t2star_echo()
    example_cpmg_sequence()
    example_t2star_vs_magnetic_field()
    example_phase_tomography()

    print("*" * 70)
    print("All T2* measurement examples completed!")
    print("*" * 70)
    print()
    print("Key insights:")
    print("- T2* measures dephasing from all noise sources")
    print("- T2 (from echo) > T2* (pure dephasing without low-freq noise)")
    print("- CPMG extends T2 by suppressing more noise")
    print("- Sweet spots minimize dephasing")
    print()
    print("Next steps:")
    print("- Fit decay curves to extract T2* and T2")
    print("- Identify noise sources from field dependence")
    print("- Optimize qubit operating point")
    print("- Implement dynamical decoupling for longer coherence")
    print()


if __name__ == "__main__":
    main()
