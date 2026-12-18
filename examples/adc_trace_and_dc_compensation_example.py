#!/usr/bin/env python3
"""Raw ADC trace acquisition and DC offset compensation.

This script demonstrates two debug/calibration operations that sit alongside ordinary
measurement:

- ``measure_trace()``: a readout pulse played and its raw response captured on the same channel,
  written straight into a result -- there is no variable, since nothing in the program can read a
  raw trace. The result's last axis is ``sample``, whose coordinates (the sample times, from the
  start of the pulse) the target reports. This is the tool used to calibrate ``time_of_flight``
  (the delay between playing a readout pulse and its signal arriving at the input), and more
  generally to look at the unprocessed readout signal. ``trace()`` captures an input on its own,
  for a window that isn't the pulse's.
- ``compensate_dc()``: plays a square wave sized to bring a channel's accumulated (integrated)
  output back to a zero average, to counter DC offset built up by asymmetric pulse sequences.

NOTE: These examples are for illustration purposes only and demonstrate the
builder API syntax. Real experimental sequences would require calibrated
parameters, proper channel configuration, and integration with hardware backends.
"""

import sys
from pathlib import Path

# Add src to path for development
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from eq1_pulse.builder import *


def example_raw_adc_trace_for_time_of_flight():
    """Example 1: Average raw traces over shots to calibrate time_of_flight.

    time_of_flight is the delay between playing a readout pulse and its signal arriving at the
    input. Trace with no time of flight, average over shots, and read the delay to the signal's
    edge off the mean trace: its sample coordinates give the time of each sample.
    """
    print("=" * 70)
    print("Example 1: Raw ADC Trace for time_of_flight Calibration")
    print("=" * 70)

    with build_program() as program:
        with repeat(500, var="shot"):
            # Averaging raw samples needs the readout carrier at the same phase on every shot, or
            # the shots cancel out: restart it at the top of each shot. Nothing is reset between
            # shots unless the program says so.
            reset_phase("readout")
            # The pulse and its trace together; the result "adc" has one axis, "sample": the shot
            # loop is folded into the mean.
            measure_trace(
                "readout",
                key="adc",
                duration="1us",
                amplitude="50mV",
                time_of_flight="0ns",
                mode="average",
                fold=["shot"],
            )
            wait("readout", duration="1us")  # let the resonator empty before the next shot

    print(program.model_dump_json(indent=2))
    print()
    print("Find the edge in 'adc' offline: its sample coordinate is the time of flight,")
    print("which you then pass as time_of_flight= to measure() and measure_trace().")
    print()
    return program


def example_single_shot_trace_with_time_of_flight():
    """Example 2: One raw shot, with the calibrated time_of_flight applied."""
    print("=" * 70)
    print("Example 2: A Single Raw Shot With time_of_flight")
    print("=" * 70)

    with build_program() as program:
        with repeat(100, var="shot"):
            # mode="last" keeps the last shot rather than the mean: the noise is still in it.
            measure_trace(
                "readout",
                key="adc_single",
                duration="1us",
                amplitude="50mV",
                time_of_flight="148ns",  # e.g. measured with Example 1
                mode="last",
                fold=["shot"],
            )
            wait("readout", duration="1us")

    print(program.model_dump_json(indent=2))
    print()
    return program


def example_dc_compensation():
    """Example 3: Cancel accumulated DC offset after an asymmetric drive pulse."""
    print("=" * 70)
    print("Example 3: DC Offset Compensation")
    print("=" * 70)

    with build_sequence() as seq:
        # An asymmetric pulse (e.g. always positive) accumulates a DC offset on the channel.
        play("qubit", square_pulse(duration="200ns", amplitude="100mV"))

        # Bring the accumulated offset back to zero, capping the compensation pulse amplitude.
        compensate_dc("qubit", duration="200ns", max_amp="150mV")

    print(f"Created sequence with {len(seq.items)} operations")
    print(seq.model_dump_json(indent=2))
    print()
    return seq


def example_dc_compensation_reset():
    """Example 4: Reset the accumulator without playing a compensation pulse."""
    print("=" * 70)
    print("Example 4: Reset DC Accumulator")
    print("=" * 70)

    with build_sequence() as seq:
        play("qubit", square_pulse(duration="200ns", amplitude="100mV"))
        # duration="reset" resets the accumulated value to zero without playing anything --
        # useful at the start of a new shot, so compensation doesn't carry over between shots.
        compensate_dc("qubit", duration="reset")

    print(f"Created sequence with {len(seq.items)} operations")
    print(seq.model_dump_json(indent=2))
    print()
    return seq


def main():
    """Run all ADC trace and DC compensation examples."""
    print()
    print("*" * 70)
    print("ADC TRACE AND DC COMPENSATION EXAMPLES")
    print("*" * 70)
    print()

    example_raw_adc_trace_for_time_of_flight()
    example_single_shot_trace_with_time_of_flight()
    example_dc_compensation()
    example_dc_compensation_reset()

    print("*" * 70)
    print("All examples completed!")
    print("*" * 70)


if __name__ == "__main__":
    main()
