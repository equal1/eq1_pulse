"""Execute every script in ``examples/`` to keep the reference material working.

The examples are the only executable documentation in the repository: the snippets in
``docs/`` and in docstrings are inert text. Running them here catches API drift that
would otherwise only surface when a user copies an example.
"""

import contextlib
import runpy
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import eq1_pulse.builder as builder
import eq1_pulse.builder.core as builder_core
from eq1_pulse.builder._state import _get_state
from eq1_pulse.models import OpSequence

from .alignment_check import unaligned

EXAMPLES_DIR = Path(__file__).parent.parent / "examples"
# rglob, not glob: examples/experimental/ holds the unused, experimental schedule examples.
EXAMPLE_SCRIPTS = sorted(EXAMPLES_DIR.rglob("*.py"))


@pytest.mark.parametrize("script", EXAMPLE_SCRIPTS, ids=lambda p: p.stem)
def test_example_runs(script: Path, capsys: pytest.CaptureFixture[str]):
    """Test that the example script runs to completion without raising."""
    sys.path.insert(0, str(script.parent))
    try:
        runpy.run_path(str(script), run_name="__main__")
    finally:
        sys.path.remove(str(script.parent))
    capsys.readouterr()  # examples print a lot; keep the test output readable


@pytest.mark.parametrize("script", sorted(EXAMPLES_DIR.glob("*.py")), ids=lambda p: p.stem)
def test_example_measures_after_aligning(
    script: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    """Every program an example builds measures after the pulses it measures, and plays after it.

    Channels run independently until something aligns them, so a measurement written after a pulse
    on another channel needs a ``barrier`` (see :mod:`tests.alignment_check`).
    """
    built: list[OpSequence] = []
    build_sequence = builder_core.build_sequence

    @contextlib.contextmanager
    def recording() -> Iterator[OpSequence]:
        top = not _get_state().context_stack
        with build_sequence() as seq:
            yield seq
        if top:
            built.append(seq)

    monkeypatch.setattr(builder_core, "build_sequence", recording)
    monkeypatch.setattr(builder, "build_sequence", recording)
    sys.path.insert(0, str(script.parent))
    try:
        runpy.run_path(str(script), run_name="__main__")
    finally:
        sys.path.remove(str(script.parent))
    capsys.readouterr()
    assert built, f"{script.name} built no program"
    assert [problem for seq in built for problem in unaligned(seq)] == []


def test_examples_directory_is_not_empty():
    """Test that the parametrization above actually found scripts to run."""
    assert EXAMPLE_SCRIPTS, f"no example scripts found in {EXAMPLES_DIR}"
