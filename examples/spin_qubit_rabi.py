#!/usr/bin/env python3
"""Rabi oscillation experiment for spin qubits.

This script demonstrates how to implement Rabi oscillation measurements
using the builder interface. Rabi oscillations characterize the coupling
strength between a qubit and a driving field by sweeping the drive amplitude
or duration while measuring the excited state population.

For spin qubits, Rabi oscillations are used to:
- Calibrate π and π/2 pulses
- Measure the Rabi frequency (proportional to drive amplitude)
- Characterize qubit-photon coupling strength
- Optimize pulse parameters for gate operations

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


def example_amplitude_rabi():
    """Example 1: Amplitude Rabi - sweep drive amplitude.

    This is the most common Rabi experiment where we sweep the amplitude
    of a fixed-duration pulse and measure the excited state population.
    The oscillation frequency is proportional to the drive amplitude.
    """
    print("=" * 70)
    print("Example 1: Amplitude Rabi Oscillation")
    print("=" * 70)
    print("Sweep drive amplitude to calibrate π pulse")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare amplitude variable with unit
        var_decl("amp", "float", unit="mV")

        # Sweep amplitude from 0 to 100 mV in 50 steps
        amplitude_sweep = LinSpace(start=0.0, stop=100.0, num=50)

        with repeat(SHOTS, var="shot"):
            with for_("amp", amplitude_sweep):
                # Apply drive pulse with variable amplitude
                # Note: amp variable represents mV, use variable reference
                play(
                    "qubit",
                    square_pulse(
                        duration="100ns",  # Fixed duration
                        amplitude=var("amp"),  # Variable amplitude in mV
                    ),
                )

                # Measure qubit state via sensor (complex variable with demod)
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

                # Store the result
                store("rabi_amp", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait for qubit to relax back to ground state
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="10us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Sinusoidal oscillation in excited state probability")
    print("π pulse amplitude: First minimum in oscillation")
    print()
    return program


def example_time_rabi():
    """Example 2: Time Rabi - sweep pulse duration.

    Here we sweep the duration of a fixed-amplitude pulse. This is useful
    when the amplitude is already set and we want to find the π pulse duration.
    """
    print("=" * 70)
    print("Example 2: Time Rabi Oscillation")
    print("=" * 70)
    print("Sweep pulse duration to calibrate π pulse timing")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare duration variable with unit
        var_decl("t_drive", "float", unit="ns")

        # Sweep duration from 0 to 200 ns in 100 steps
        duration_sweep = LinSpace(start=0.0, stop=200.0, num=100)

        with repeat(SHOTS, var="shot"):
            with for_("t_drive", duration_sweep):
                # Apply drive pulse with variable duration
                play(
                    "qubit",
                    square_pulse(
                        duration=var("t_drive"),  # Variable duration in ns
                        amplitude="80mV",  # Fixed amplitude
                    ),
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

                # Store result
                store("rabi_time", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Relaxation time
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="10us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Sinusoidal oscillation in time domain")
    print("π pulse duration: First zero crossing of oscillation")
    print()
    return program


def example_frequency_rabi():
    """Example 3: Frequency Rabi - sweep drive frequency.

    Sweep the frequency of the drive tone around the qubit resonance
    while keeping amplitude and duration fixed. This helps find the
    qubit transition frequency.
    """
    print("=" * 70)
    print("Example 3: Frequency Rabi (Qubit Spectroscopy)")
    print("=" * 70)
    print("Sweep drive frequency to find qubit resonance")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare frequency variable with unit
        var_decl("freq", "float", unit="GHz")

        # Sweep frequency around expected qubit frequency
        # For spin qubits in GaAs: typically 10-20 GHz
        # Values in GHz
        freq_sweep = LinSpace(start=14.0, stop=16.0, num=200)

        with repeat(SHOTS, var="shot"):
            with for_("freq", freq_sweep):
                # Set drive frequency
                set_frequency("qubit", var("freq"))  # freq in GHz

                # Apply π/2 pulse (or saturating pulse)
                play(
                    "qubit",
                    square_pulse(
                        duration="50ns",
                        amplitude="100mV",
                    ),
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
                store("spectroscopy", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="10us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Peak in excited state population at resonance")
    print("Qubit frequency: Center of resonance peak")
    print()
    return program


def example_2d_rabi():
    """Example 4: 2D Rabi - sweep both amplitude and duration.

    This creates a 2D map of Rabi oscillations by sweeping both
    amplitude and duration. Useful for complete pulse calibration.
    """
    print("=" * 70)
    print("Example 4: 2D Rabi Oscillation (Amplitude vs Duration)")
    print("=" * 70)
    print("Create 2D map for comprehensive pulse calibration")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare variables with units
        var_decl("amp", "float", unit="mV")
        var_decl("dur", "float", unit="ns")

        # Amplitude sweep
        amp_sweep = LinSpace(start=20.0, stop=100.0, num=20)
        # Duration sweep
        dur_sweep = LinSpace(start=10.0, stop=200.0, num=40)

        # Nested loops for 2D sweep
        with repeat(SHOTS, var="shot"):
            with for_("amp", amp_sweep):
                with for_("dur", dur_sweep):
                    # Drive pulse with both parameters varying
                    play(
                        "qubit",
                        square_pulse(
                            duration=var("dur"),  # Variable duration in ns
                            amplitude=var("amp"),  # Variable amplitude in mV
                        ),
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

                    # Store with 2D coordinates
                    store("rabi_2d", "qubit_state", mode="average", fold=["shot"])  # population per point

                    # Wait
                    barrier("qubit", "readout")  # relax after the measurement
                    wait("qubit", duration="10us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: 2D map showing Rabi chevron pattern")
    print("Use to identify optimal π and π/2 pulse parameters")
    print()
    return program


def example_rabi_with_detuning():
    """Example 5: Rabi oscillations with frequency detuning.

    Perform Rabi oscillations at different detunings from resonance.
    This characterizes how robust the qubit operations are to frequency errors.
    """
    print("=" * 70)
    print("Example 5: Rabi with Detuning")
    print("=" * 70)
    print("Characterize Rabi oscillations off-resonance")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare variables with units
        var_decl("detuning", "float", unit="MHz")
        var_decl("t_pulse", "float", unit="ns")

        # Detuning values (offset from qubit frequency) in MHz
        detuning_sweep = LinSpace(start=-50.0, stop=50.0, num=11)
        # Pulse duration sweep in ns
        duration_sweep = LinSpace(start=0.0, stop=200.0, num=50)

        with repeat(SHOTS, var="shot"):
            with for_("detuning", detuning_sweep):
                # Set frequency with detuning
                # Assumes base frequency is already set
                shift_frequency("qubit", var("detuning"))  # detuning in MHz

                with for_("t_pulse", duration_sweep):
                    # Drive pulse
                    play(
                        "qubit",
                        square_pulse(
                            duration=var("t_pulse"),  # Variable duration in ns
                            amplitude="80mV",
                        ),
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
                    store("rabi_detuned", "qubit_state", mode="average", fold=["shot"])  # population per point

                    # Wait
                    barrier("qubit", "readout")  # relax after the measurement
                    wait("qubit", duration="10us")

                # Reset frequency shift for next detuning
                shift_frequency("qubit", -expr(var("detuning")))  # Undo shift

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Rabi oscillations with detuning-dependent frequency")
    print("Effective Rabi frequency: sqrt(Omega^2 + Delta^2)")
    print()
    return program


def example_pulsed_rabi():
    """Example 6: Pulsed Rabi with shaped pulses.

    Use shaped (e.g., Gaussian) pulses instead of square pulses
    for better spectral properties and reduced leakage.
    """
    print("=" * 70)
    print("Example 6: Pulsed Rabi with Shaped Pulses")
    print("=" * 70)
    print("Use Gaussian pulses for cleaner spectral properties")
    print()

    with build_program() as program:
        var_decl("raw_result", "complex", unit="mV")
        var_decl("qubit_state", "bool")
        # Declare amplitude variable with unit
        var_decl("amp", "float", unit="mV")

        # Amplitude sweep for shaped pulses in mV
        amp_sweep = LinSpace(start=0.0, stop=100.0, num=50)

        with repeat(SHOTS, var="shot"):
            with for_("amp", amp_sweep):
                # Use external Gaussian pulse shape
                play(
                    "qubit",
                    external_pulse(
                        "pulses.gaussian",
                        duration="100ns",
                        amplitude=var("amp"),  # Variable amplitude in mV
                        params={"sigma": {"ns": 20}},  # Gaussian width
                    ),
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
                store("rabi_gaussian", "qubit_state", mode="average", fold=["shot"])  # population per point

                # Wait
                barrier("qubit", "readout")  # relax after the measurement
                wait("qubit", duration="10us")

    print(f"Created program with {len(program.body.items)} operations")
    print(program.model_dump_json(indent=2))
    print()
    print("Expected result: Smoother Rabi oscillations with less leakage")
    print("Gaussian pulses reduce off-resonant excitation")
    print()
    return program


def main():
    """Run all Rabi oscillation examples."""
    print()
    print("*" * 70)
    print("RABI OSCILLATION EXPERIMENTS FOR SPIN QUBITS")
    print("*" * 70)
    print()
    print("These examples demonstrate fundamental qubit characterization")
    print("experiments using the builder interface.")
    print()

    example_amplitude_rabi()
    example_time_rabi()
    example_frequency_rabi()
    example_2d_rabi()
    example_rabi_with_detuning()
    example_pulsed_rabi()

    print("*" * 70)
    print("All Rabi oscillation examples completed!")
    print("*" * 70)
    print()
    print("Next steps:")
    print("- Fit oscillations to extract Rabi frequency")
    print("- Calibrate π and π/2 pulse parameters")
    print("- Proceed to coherence measurements (T1, T2)")
    print()


if __name__ == "__main__":
    main()
