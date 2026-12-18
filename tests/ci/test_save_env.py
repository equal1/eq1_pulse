"""``save_env.sh`` of the ci-env action: the CI env reaches the runner's cache whole or not at all, cancelled or not."""

import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from python_versions import REPO_ROOT

SAVE_ENV = REPO_ROOT / ".github" / "actions" / "ci-env" / "save_env.sh"
KEY = "runner-1-eq1_pulse-ci-py313-fingerprint"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not all(shutil.which(tool) for tool in ("bash", "rsync", "setsid", "flock")),
    reason="the CI runners' tools: bash, rsync, setsid and flock",
)


def _wait_until(predicate: Callable[[], bool], *, timeout: float, what: str) -> None:
    """Poll ``predicate`` until it is true; the deadline only marks a hang."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(f"waited {timeout:g} s for {what}")
        time.sleep(0.05)


def _env(root: Path, files: dict[str, str]) -> Path:
    env = root / "envs" / "eq1_pulse-ci-py313"
    shutil.rmtree(env, ignore_errors=True)
    for name, text in files.items():
        (env / name).parent.mkdir(parents=True, exist_ok=True)
        (env / name).write_text(text, encoding="utf-8")
    return env


def _save(env: Path, base: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(SAVE_ENV), str(env), str(base), KEY], capture_output=True, text=True, timeout=60)


def _saved(base: Path) -> dict[str, str]:
    entry = base / KEY / "eq1_pulse-ci-py313"
    return {
        path.relative_to(entry).as_posix(): path.read_text(encoding="utf-8")
        for path in entry.rglob("*")
        if path.is_file()
    }


if sys.platform == "win32":  # no process groups; the tests are skipped there (pytestmark)

    def _kill_group(pid: int) -> None:
        raise NotImplementedError

else:

    def _kill_group(pid: int) -> None:
        """Kill the process group that ``pid`` leads, as cancelling a CI run kills a step's processes."""
        os.killpg(pid, signal.SIGKILL)


def test_the_env_is_saved_where_the_restore_step_looks_and_replaces_the_previous_entry(tmp_path: Path) -> None:
    base = tmp_path / "cache"
    assert _save(_env(tmp_path, {".eq1_pulse-ci-env": "fp", "lib/a.py": "a"}), base).returncode == 0
    assert _saved(base) == {".eq1_pulse-ci-env": "fp", "lib/a.py": "a"}  # <base>/<key>/<env dir name>/

    assert _save(_env(tmp_path, {".eq1_pulse-ci-env": "fp", "lib/b.py": "b"}), base).returncode == 0
    assert _saved(base) == {".eq1_pulse-ci-env": "fp", "lib/b.py": "b"}
    assert sorted(path.name for path in base.iterdir()) == [KEY, f"{KEY}.lock"]  # no temporary copies left


def test_a_failed_copy_leaves_the_entry_as_it_was(tmp_path: Path) -> None:
    base = tmp_path / "cache"
    _save(_env(tmp_path, {"lib/a.py": "a"}), base)
    result = _save(tmp_path / "envs" / "missing", base)
    assert result.returncode != 0
    assert "unchanged" in result.stderr
    assert _saved(base) == {"lib/a.py": "a"}


def test_killing_the_step_doesnt_stop_the_copy(tmp_path: Path) -> None:
    # What cancelling a CI run does to the step (a newer push cancels it): its processes are killed, and so is every
    # process carrying the job's RUNNER_TRACKING_ID. A slow rsync gives the test time to do it mid-copy.
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    started = tmp_path / "rsync-started"
    (fake_bin / "rsync").write_text(
        f'#!/usr/bin/env bash\necho "tracking=${{RUNNER_TRACKING_ID-unset}}" > "{started}"\nsleep 2\n'
        f'exec "{shutil.which("rsync")}" "$@"\n',
        encoding="utf-8",
    )
    (fake_bin / "rsync").chmod(0o755)
    base = tmp_path / "cache"
    env = _env(tmp_path, {".eq1_pulse-ci-env": "fp", "lib/a.py": "a"})
    step = subprocess.Popen(
        ["bash", str(SAVE_ENV), str(env), str(base), KEY],
        env={**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}", "RUNNER_TRACKING_ID": "job-42"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(started.exists, timeout=20, what="the copy to start")
        _kill_group(step.pid)  # the step's whole process group
        step.wait(timeout=10)
        assert not (base / KEY).exists()  # still copying

        _wait_until((base / KEY).exists, timeout=20, what="the copy to finish after the step was killed")
        assert _saved(base) == {".eq1_pulse-ci-env": "fp", "lib/a.py": "a"}
        assert started.read_text(encoding="utf-8").strip() == "tracking="  # out of the runner's orphan clean-up
    finally:
        if step.poll() is None:
            _kill_group(step.pid)
