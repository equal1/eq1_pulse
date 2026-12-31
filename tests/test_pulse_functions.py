"""The pulse-function registry: parameter checks on documents, and sampling."""

from collections.abc import Iterator
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from eq1_pulse.builder import (
    arbitrary_pulse,
    build_program,
    external_pulse,
    phase,
    play,
    sine_pulse,
    square_pulse,
    step_pulse,
    trigger_pulse,
)
from eq1_pulse.models import ExternalPulse, ExternalRef, PulseProgram, SquarePulse
from eq1_pulse.models.basic_types import Amplitude, Time
from eq1_pulse.pulse_functions import (
    ParamSpec,
    clip_to_unit,
    get_pulse_function,
    register_pulse_function,
    sample,
    sample_count,
    unregister_pulse_function,
)

NAMES = ("lab.gauss", "lab.native", "lab.iq", "lab.wild", "lab.bad")


def _gauss(params: Any, duration: float, period: float) -> Any:
    t = np.arange(sample_count(duration, period)) * period
    return np.exp(-0.5 * ((t - duration / 2) / params["sigma"]) ** 2)


@pytest.fixture(autouse=True)
def _registry() -> Iterator[None]:
    register_pulse_function(
        "lab.gauss", params={"sigma": "time", "beta": ParamSpec("none", required=False)}, sample=_gauss
    )
    register_pulse_function("lab.native")
    yield
    for name in NAMES:
        unregister_pulse_function(name)


def _document(params: dict[str, Any] | None, function: str = "lab.gauss") -> PulseProgram:
    with build_program() as doc:
        play("q1_drive", external_pulse(function, duration="20ns", amplitude="100mV", params=params))
    return doc


class TestRegistry:
    def test_registered_function(self) -> None:
        function = get_pulse_function("lab.gauss")
        assert function is not None
        assert function.params == {"sigma": ParamSpec("time"), "beta": ParamSpec("none", required=False)}
        assert function.sampler is _gauss
        assert not function.iq

    def test_a_second_registration_is_refused(self) -> None:
        with pytest.raises(ValueError, match="already registered"):
            register_pulse_function("lab.native")

    def test_replace(self) -> None:
        register_pulse_function("lab.native", iq=True, replace=True)
        function = get_pulse_function("lab.native")
        assert function is not None and function.iq

    def test_unknown_name(self) -> None:
        assert get_pulse_function("lab.nothing") is None


class TestProgramParams:
    def test_matching_params(self) -> None:
        _document({"sigma": {"ns": 5}, "beta": 0.5})

    def test_an_optional_param_may_be_left_out(self) -> None:
        _document({"sigma": {"ns": 5}})

    def test_a_reference_is_not_checked(self) -> None:
        PulseProgram.model_validate(
            {
                "eq1_pulse": "1.0",
                "channels": {"q1_drive": {"direction": "out"}},
                "body": [
                    {"param_decl": {"dtype": "float", "unit": "ns", "name": "w"}},
                    {
                        "play": {
                            "channel": "q1_drive",
                            "pulse": {
                                "pulse_type": "external",
                                "function": "lab.gauss",
                                "duration": {"ns": 20},
                                "amplitude": {"mV": 100},
                                "params": {"sigma": {"var": "w"}},
                            },
                        }
                    },
                ],
            }
        )

    @pytest.mark.parametrize(
        ("params", "message"),
        [
            ({"sigma": {"mV": 5}}, "'sigma' is a voltage, not a time"),
            ({"sigma": "5ns"}, "'sigma' is a str, not a time"),
            ({"sigma": {"ns": 5}, "gamma": 1}, "unknown parameter 'gamma'"),
            ({}, "'sigma' is required"),
            (None, "'sigma' is required"),
        ],
    )
    def test_mismatched_params_are_refused(self, params: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            _document(params)

    def test_validation_refuses_them_too(self) -> None:
        wire = _document({"sigma": {"ns": 5}}).model_dump(mode="json")
        wire["body"][0]["play"]["pulse"]["params"] = {"sigma": {"mV": 5}}
        with pytest.raises(ValidationError, match="not a time"):
            PulseProgram.model_validate(wire)

    def test_a_function_without_params_is_not_checked(self) -> None:
        _document({"anything": "goes"}, function="lab.native")

    def test_an_unregistered_function_is_accepted(self) -> None:
        _document({"anything": "goes"}, function="lab.unknown")


class TestSampleExternal:
    def test_scaled_by_the_amplitude(self) -> None:
        samples = sample(
            external_pulse("lab.gauss", duration="20ns", amplitude="100mV", params={"sigma": {"ns": 5}}), "1ns"
        )
        assert samples.shape == (20,)
        assert samples.dtype == np.float64
        assert samples.max() == pytest.approx(0.1)

    def test_sample_period_as_seconds_or_time(self) -> None:
        pulse = external_pulse("lab.gauss", duration="20ns", amplitude="100mV", params={"sigma": {"ns": 5}})
        assert np.array_equal(sample(pulse, 1e-9), sample(pulse, {"ns": 1}))  # type: ignore[arg-type]

    def test_a_complex_amplitude_gives_complex_samples(self) -> None:
        amplitude = "100mV" @ phase("90deg")
        pulse = external_pulse("lab.gauss", duration="20ns", amplitude=amplitude, params={"sigma": {"ns": 5}})
        samples = sample(pulse, "1ns")
        assert np.iscomplexobj(samples)
        assert samples[np.argmax(np.abs(samples))] == pytest.approx(0.1j)

    def test_iq_function(self) -> None:
        register_pulse_function("lab.iq", sample=lambda p, d, dt: np.full(sample_count(d, dt), 1j), iq=True)
        samples = sample(external_pulse("lab.iq", duration="4ns", amplitude="10mV"), "1ns")
        assert np.allclose(samples, 0.01j)

    def test_a_real_function_returning_complex_is_refused(self) -> None:
        register_pulse_function("lab.iq", sample=lambda p, d, dt: np.full(sample_count(d, dt), 1j))
        with pytest.raises(ValueError, match="registered real"):
            sample(external_pulse("lab.iq", duration="4ns", amplitude="10mV"), "1ns")

    def test_a_magnitude_beyond_one_is_refused(self) -> None:
        register_pulse_function("lab.wild", sample=lambda p, d, dt: np.full(sample_count(d, dt), 1.5))
        with pytest.raises(ValueError, match="beyond 1"):
            sample(external_pulse("lab.wild", duration="4ns", amplitude="10mV"), "1ns")

    @pytest.mark.parametrize("bad", [np.nan, np.inf])
    def test_a_sample_that_is_not_finite_is_refused(self, bad: float) -> None:
        register_pulse_function("lab.wild", sample=lambda p, d, dt: np.array([0.5, bad, 2.0, 0.0]))
        with pytest.raises(ValueError, match="not a finite number"):
            sample(external_pulse("lab.wild", duration="4ns", amplitude="10mV"), "1ns")

    def test_a_magnitude_just_past_one_is_clipped(self) -> None:
        register_pulse_function(
            "lab.wild", sample=lambda p, d, dt: np.array([1 + 5e-10, -(1 + 5e-10), 0.5, (1 + 5e-10) * 1j]), iq=True
        )
        samples = sample(external_pulse("lab.wild", duration="4ns", amplitude="1V"), "1ns")
        assert samples.tolist() == [1, -1, 0.5, 1j]

    def test_a_magnitude_past_the_tolerance_is_refused(self) -> None:
        register_pulse_function("lab.wild", sample=lambda p, d, dt: np.full(sample_count(d, dt), 1 + 1e-8))
        with pytest.raises(ValueError, match="beyond 1"):
            sample(external_pulse("lab.wild", duration="4ns", amplitude="10mV"), "1ns")

    def test_the_wrong_number_of_samples_is_refused(self) -> None:
        register_pulse_function("lab.bad", sample=lambda p, d, dt: np.zeros(3))
        with pytest.raises(ValueError, match="one sample per period"):
            sample(external_pulse("lab.bad", duration="4ns", amplitude="10mV"), "1ns")

    def test_without_a_sampler(self) -> None:
        with pytest.raises(ValueError, match="without a sampler"):
            sample(external_pulse("lab.native", duration="4ns", amplitude="10mV"), "1ns")

    def test_unregistered(self) -> None:
        with pytest.raises(ValueError, match="not a registered"):
            sample(external_pulse("lab.unknown", duration="4ns", amplitude="10mV"), "1ns")

    def test_an_unbound_value_is_refused(self) -> None:
        pulse = ExternalPulse(
            "lab.gauss", duration={"ns": 20}, amplitude={"mV": 100}, params={"sigma": ExternalRef("cal.sigma")}
        )
        with pytest.raises(ValueError, match="bind the program"):
            sample(pulse, "1ns")


class TestSampleSine:
    @staticmethod
    def _reference(amp: complex, duration: float, period: float, f0: float, f1: float) -> Any:
        t = np.arange(sample_count(duration, period)) * period
        return amp * np.exp(1j * 2 * np.pi * ((f1 - f0) / duration * t / 2 + f0) * t)

    def test_constant_frequency(self) -> None:
        samples = sample(sine_pulse(duration="20ns", amplitude="100mV", frequency="50MHz"), "1ns")
        assert np.allclose(samples, self._reference(0.1, 20e-9, 1e-9, 50e6, 50e6))
        assert samples[0] == pytest.approx(0.1)

    def test_chirp(self) -> None:
        pulse = sine_pulse(duration="40ns", amplitude="100mV", frequency="-50MHz", to_frequency="100MHz")
        assert np.allclose(sample(pulse, "1ns"), self._reference(0.1, 40e-9, 1e-9, -50e6, 100e6))

    @pytest.mark.parametrize("ns", [15, 60, 120, 240, 252])
    def test_sample_count_is_rounded(self, ns: int) -> None:
        # Truncating duration * rate, as int() does, loses a sample for these durations.
        assert sample(sine_pulse(duration={"ns": ns}, amplitude="1mV", frequency="10MHz"), "1ns").shape == (ns,)

    def test_beyond_half_the_sample_rate_is_refused(self) -> None:
        with pytest.raises(ValueError, match="half the sample rate"):
            sample(sine_pulse(duration="20ns", amplitude="1mV", frequency="600MHz"), "1ns")


class TestSampleArbitrary:
    def test_one_sample_per_period_passes_through(self) -> None:
        samples = sample(arbitrary_pulse([0, 0.5, 1, -0.5], duration="4ns", amplitude="100mV"), "1ns")
        assert np.allclose(samples, [0, 0.05, 0.1, -0.05])

    def test_linear_by_default_holding_the_last_value(self) -> None:
        samples = sample(arbitrary_pulse([0.0, 1.0], duration="4ns", amplitude="1V"), "1ns")
        assert np.allclose(samples, [0, 0.5, 1, 1])

    def test_time_points_are_normalised(self) -> None:
        pulse = arbitrary_pulse([0.0, 1.0, 0.0], duration="4ns", amplitude="1V", time_points=[0, 0.25, 1])
        assert np.allclose(sample(pulse, "1ns"), [0, 1, 2 / 3, 1 / 3])

    def test_previous_and_nearest(self) -> None:
        held = arbitrary_pulse([0, 1j, 0], duration="4ns", amplitude="1V", interpolation="previous")
        assert np.allclose(sample(held, "1ns"), [0, 0, 1j, 0])
        nearest = arbitrary_pulse([0.0, 1.0], duration="4ns", amplitude="1V", interpolation="nearest")
        assert np.allclose(sample(nearest, "1ns"), [0, 0, 1, 1])  # a tie goes to the earlier sample

    def test_cubic_follows_a_smooth_shape(self) -> None:
        x = np.linspace(0, 1, 9)
        pulse = arbitrary_pulse(
            list(np.sin(np.pi * x)), duration="80ns", amplitude="1V", interpolation="cubic", time_points=list(x)
        )
        assert np.allclose(sample(pulse, "1ns"), np.sin(np.pi * np.arange(80) / 80), atol=1e-3)

    def test_complex_samples_interpolate_both_parts(self) -> None:
        samples = sample(arbitrary_pulse([0, 0.6 + 0.6j], duration="4ns", amplitude="1V"), "1ns")
        assert np.allclose(samples, [0, 0.3 + 0.3j, 0.6 + 0.6j, 0.6 + 0.6j])

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"interpolation": "sinc"}, "not one sample\\(\\) knows"),
            ({"time_points": [0, 0.5]}, "3 samples but 2 time points"),
            ({"time_points": [0, 0.5, 1.5]}, "within 0 to 1"),
            ({"time_points": [0, 0.5, 0.5]}, "increase strictly"),
        ],
    )
    def test_refused(self, kwargs: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            sample(arbitrary_pulse([0.0, 1.0, 0.0], duration="4ns", amplitude="1V", **kwargs), "1ns")

    def test_samples_beyond_one_are_refused(self) -> None:
        with pytest.raises(ValueError, match="beyond 1"):
            sample(arbitrary_pulse([0.0, 2.0], duration="4ns", amplitude="1V"), "1ns")


class TestSampleSquare:
    def test_without_ramps_it_is_constant(self) -> None:
        samples = sample(square_pulse(duration="4ns", amplitude="100mV"), "1ns")
        assert samples.dtype == np.float64
        assert np.allclose(samples, [0.1] * 4)

    def test_ramps_are_sampled_in_the_middle_of_each_interval(self) -> None:
        pulse = square_pulse(duration="8ns", amplitude="1V", rise_time="4ns", fall_time="2ns")
        assert np.allclose(sample(pulse, "1ns"), [1 / 8, 3 / 8, 5 / 8, 7 / 8, 1, 1, 3 / 4, 1 / 4])

    @pytest.mark.parametrize("period", ["1ns", "500ps", "250ps"])
    def test_the_area_does_not_depend_on_the_sample_rate(self, period: str) -> None:
        pulse = square_pulse(duration="20ns", amplitude="100mV", rise_time="3ns", fall_time="8ns")
        area = sample(pulse, period).sum() * Time(period).s  # type: ignore[arg-type]
        assert area == pytest.approx(0.1 * (20e-9 - 1.5e-9 - 4e-9), rel=1e-12)

    def test_a_ramp_off_the_sample_grid_is_read_at_the_same_points(self) -> None:
        pulse = square_pulse(duration="5ns", amplitude="1V", rise_time="2500ps")
        assert np.allclose(sample(pulse, "1ns"), [0.2, 0.6, 1, 1, 1])

    def test_a_pulse_rounded_up_to_a_whole_sample_plays_it_in_full(self) -> None:
        # The last sample is read exactly at the pulse's end, and has the value just before it.
        assert np.allclose(sample(square_pulse(duration="2500ps", amplitude="1V"), "1ns"), [1, 1, 1])

    def test_a_fall_in_a_pulse_rounded_up_to_a_whole_sample_ends_at_zero(self) -> None:
        pulse = square_pulse(duration="2500ps", amplitude="1V", fall_time="2ns")
        assert np.allclose(sample(pulse, "1ns"), [1, 0.5, 0], atol=1e-12)

    def test_a_ramp_of_no_time_is_no_ramp(self) -> None:
        assert np.allclose(sample(square_pulse(duration="2ns", amplitude="1V", rise_time="0ns"), "1ns"), [1, 1])

    def test_an_unbound_ramp_is_refused(self) -> None:
        pulse = SquarePulse(duration={"ns": 20}, amplitude={"mV": 1}, rise_time=ExternalRef("cal.rise"))
        with pytest.raises(ValueError, match=r"rise_time is .* bind the program"):
            sample(pulse, "1ns")


class TestSampleStep:
    def test_without_a_ramp_the_level_is_reached_at_the_start(self) -> None:
        assert np.allclose(sample(step_pulse(duration="3ns", amplitude="-50mV"), "1ns"), [-0.05] * 3)

    def test_the_ramp_is_sampled_as_a_squares(self) -> None:
        pulse = step_pulse(duration="6ns", amplitude="1V", ramp_time="4ns")
        assert np.allclose(sample(pulse, "1ns"), [1 / 8, 3 / 8, 5 / 8, 7 / 8, 1, 1])


def test_a_trigger_is_refused() -> None:
    with pytest.raises(TypeError, match="a pulse with an amplitude, not DigitalTriggerPulse"):
        sample(trigger_pulse(duration="20ns"), "1ns")  # type: ignore[arg-type]


def test_sample_count_rounds_a_tie_away_from_zero() -> None:
    assert sample_count(2.5e-9, 1e-9) == 3
    assert sample_count(15e-9, 1e-9) == 15  # int() of the product gives 14
    assert sample(sine_pulse(duration="2500ps", amplitude="1mV", frequency="10MHz"), "1ns").shape == (3,)


class TestClipToUnit:
    def test_samples_within_one_are_unchanged(self) -> None:
        samples = np.array([0.5, -1.0, 1.0])
        assert clip_to_unit(samples) is samples

    def test_a_complex_sample_keeps_its_phase(self) -> None:
        clipped = clip_to_unit(np.array([(1 + 1e-10) * np.exp(0.3j)]))
        assert abs(clipped[0]) <= 1
        assert np.angle(clipped[0]) == pytest.approx(0.3)

    def test_a_full_scale_complex_sinusoid_stays_within_one(self) -> None:
        t = np.arange(200_000) * 1e-9
        samples = np.exp(2j * np.pi * 10e6 * t)
        assert np.max(np.abs(clip_to_unit(samples))) <= 1


def test_a_unit_amplitude_copy_gives_the_normalised_envelope() -> None:
    pulse = sine_pulse(duration="200ns", amplitude="80mV", frequency="10MHz")
    envelope = sample(pulse.model_copy(update={"amplitude": Amplitude("1V")}), "1ns")
    assert np.max(np.abs(envelope)) <= 1
    assert np.allclose(envelope * 0.08, sample(pulse, "1ns"))
