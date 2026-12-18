"""Run eq1_pulse's CI locally: the CI tasks, in conda envs built the way CI builds them.

Uses only the standard library, so conda's base Python (or any Python >= 3.11) runs it on Linux, macOS and
Windows before an eq1_pulse environment exists. The supported versions come from ``[tool.eq1_pulse.ci]`` in
``pyproject.toml``, through :mod:`python_versions`.

.. code-block:: bash

    python ci/run.py                            # every task, on every supported Python version
    python ci/run.py --python 3.13              # every task, on one version
    python ci/run.py typecheck test             # some tasks (or: --tasks typecheck,test)
    python ci/run.py env --fresh                # rebuild the envs from scratch
    python ci/run.py --env eq1_pulse-dev lint   # in an existing env instead of the CI ones
    python ci/run.py -q                         # output to the logs only, one line per step

The tasks, in the order they run:

==========  ===================================================================  ===============
Task        What it runs                                                         Python versions
==========  ===================================================================  ===============
env         creates or reuses the conda env ``eq1_pulse-ci-pyXY`` and installs   each
            ``eq1_pulse[dev]`` into it
audit       ``ci/audit_requires_python.py``                                      each
build       ``uv build --wheel``                                                 once
lint        ``ruff check`` and ``ruff format --check``                           once
typecheck   ``mypy`` and ``pyright``, each targeting the env's version           each
test        ``pytest``, with JUnit XML                                           each
docs        ``sphinx-build -M html``                                             once
==========  ===================================================================  ===============

"once" means on one version per run: ``default-python`` when it is selected, else the first selected one.

The env is built from ``setup/conda_envs/conda_env.yaml``, its ``python`` dependency replaced by ``python=X.Y``
through :func:`python_versions.render_env_file` (the setup scripts use the file as it is). A stamp in the env records
a fingerprint of the rendered file and of the dependencies in ``pyproject.toml``; the env is rebuilt from scratch
when either changes or when a file its conda packages installed is missing (a CI cache entry whose save was cut short),
otherwise reused, and ``eq1_pulse[dev]`` is installed into it on every run. Without the ``env`` task, the other tasks
don't run in an env that is missing or whose stamp doesn't match (``--env`` envs have no stamp, and only need to
exist).

Logs, JUnit XML, the wheel and the HTML docs go to ``.ci-local/<conda platform>/py3.XX/`` (git-ignored), and a
summary table to ``.ci-local/<conda platform>/summary.md``. The exit code is 1 when a step fails on a required
version; experimental versions (and versions not in ``[tool.eq1_pulse.ci]``) are reported but don't change it.

CI (``.github/workflows/ci.yml``) runs the same tasks, one job per task and version, as ``--print-matrix`` lists them
(``docs`` has a job of its own). In each job the ``ci-env`` action restores the env from the runner's cache, at the
``path`` and under the ``fingerprint`` that ``--print-env`` prints, and runs the ``env`` task, which writes
``built=true`` to ``$GITHUB_OUTPUT`` when it builds the env, so the action saves it. Then the job runs
``python ci/run.py TASK --python X.Y --fail-experimental`` (experimental versions' jobs are ``continue-on-error``
instead).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from python_versions import (
    ENV_FILE,
    REPO_ROOT,
    TABLE,
    VERSION_RE,
    PythonVersions,
    load,
    render_env_file,
    version_tuple,
)

OUTPUT_ROOT = REPO_ROOT / ".ci-local"
ENV_BASE_NAME = "eq1_pulse-ci"
STAMP_NAME = ".eq1_pulse-ci-env"
"""The fingerprint file in the env's prefix; it goes when the env is removed."""

TASK_NAMES = ("env", "audit", "build", "lint", "typecheck", "test", "docs")
"""The CI tasks, in the order they run; each is one CI job, made of one or more steps."""
ONCE_TASKS = frozenset({"build", "lint", "docs"})
"""The tasks run on one version per run (``default-python`` if selected, else the first) instead of on each one."""
NOT_IN_CI_MATRIX = frozenset({"env", "docs"})
"""The tasks CI runs outside the jobs of ``--print-matrix``: the ``ci-env`` action runs ``env`` in every job, and
``docs`` has a job of its own, which runs on ``main``, ``docs-*`` branches and ``v*`` tags only, and publishes."""


@dataclass(frozen=True)
class Step:
    """One row of the summary: commands run in sequence into one log, stopping at the first failure."""

    task: str
    name: str
    commands: tuple[tuple[str, ...], ...]
    in_env: bool = True
    """Run the commands through ``conda run`` in the env; :obj:`False` runs them as they are."""
    env_vars: Mapping[str, str] = field(default_factory=dict)
    """Environment variables to set for the commands."""
    cwd: Path = REPO_ROOT
    clean: tuple[Path, ...] = ()
    """Paths removed before the step runs, e.g. its output directory."""
    on_success: Callable[[], None] | None = None
    note: str = ""
    """Shown in the summary; a step without commands passes with this note."""

    @property
    def label(self) -> str:
        """``task`` or ``task: name``, for the summary."""
        return self.task if self.name == self.task else f"{self.task}: {self.name}"

    @property
    def log_name(self) -> str:
        """The log file name, unique within a version's output directory."""
        return re.sub(r"[^A-Za-z0-9.]+", "-", self.label).strip("-") + ".log"


Status = Literal["passed", "failed", "skipped"]


@dataclass(frozen=True)
class Result:
    """The outcome of a step on one Python version."""

    version: str
    label: str
    status: Status
    seconds: float = 0.0
    log: Path | None = None
    note: str = ""
    experimental: bool = False

    @property
    def blocks(self) -> bool:
        """Whether this result makes the run fail."""
        return self.status == "failed" and not self.experimental


# --- conda ---------------------------------------------------------------------------------------------------------


class Conda:
    """The conda executable, and the envs it knows."""

    def __init__(self, exe: str) -> None:
        """:param exe: the conda executable"""
        self.exe = exe
        self._info: dict[str, Any] | None = None

    @classmethod
    def find(cls, prefix: Path | None = None) -> Conda:
        """Find conda: the one whose base Python runs this script, else ``$CONDA_EXE``, else ``conda`` on the ``PATH``.

        The first is the conda of ``conda run -n base python ci/run.py``. It comes before ``$CONDA_EXE`` because that
        can name another installation: a CI runner's service environment carried the ``$CONDA_EXE`` of a conda
        shared by every runner on the machine, not the runner's own.

        :param prefix: the running Python's prefix (default: ``sys.prefix``)
        :raises SystemExit: when there is no conda
        """
        prefix = Path(sys.prefix) if prefix is None else prefix
        own = prefix / ("Scripts/conda.exe" if os.name == "nt" else "bin/conda")
        if (prefix / "condabin").is_dir() and own.is_file():  # only a conda installation's base has condabin/
            return cls(str(own))
        exe = os.environ.get("CONDA_EXE") or shutil.which("conda")
        if not exe:
            raise SystemExit("ci/run.py needs conda: install Miniconda, or run it from a shell where conda works")
        return cls(exe)

    def _json(self, *args: str) -> Any:
        completed = subprocess.run([self.exe, *args, "--json"], check=True, capture_output=True, text=True)
        return json.loads(completed.stdout)

    def info(self) -> dict[str, Any]:
        """``conda info --json``, read once."""
        if self._info is None:
            self._info = dict(self._json("info"))
        return self._info

    def platform(self) -> str:
        """The conda platform (subdir) envs are built for, e.g. ``linux-64``; follows ``$CONDA_SUBDIR``."""
        return str(self.info()["platform"])

    def envs_dirs(self) -> list[Path]:
        """Where ``-n NAME`` looks for envs, in order; ``conda create -n`` puts new ones in the first (writable) one."""
        return [Path(directory) for directory in self.info()["envs_dirs"]]

    def env_dir(self, name: str) -> Path | None:
        """The directory ``-n name`` resolves to: the first envs dir holding a ``name`` directory, or :obj:`None`.

        Not ``conda env list``, which also lists envs that other conda installations registered in
        ``~/.conda/environments.txt``: ``-n`` never resolves to those.
        """
        return next((d / name for d in self.envs_dirs() if (d / name).is_dir()), None)

    def env_location(self, name: str) -> Path:
        """Where the env called ``name`` is, or would be: :meth:`env_dir`, else where ``conda env create -n`` puts it.

        That is the first envs dir that is, or can be made, a writable directory, as conda picks it.

        :raises SystemExit: when no envs dir is writable
        """
        if directory := self.env_dir(name):
            return directory
        for envs_dir in self.envs_dirs():
            existing = next(path for path in (envs_dir, *envs_dir.parents) if path.exists())
            if existing.is_dir() and os.access(existing, os.W_OK):
                return envs_dir / name
        raise SystemExit(f"ci/run.py: none of conda's envs dirs is writable: {[str(d) for d in self.envs_dirs()]}")

    def env_prefix(self, name: str) -> Path | None:
        """The prefix of the env called ``name``, or :obj:`None` when :meth:`env_dir` is missing or not a conda env."""
        directory = self.env_dir(name)
        return directory if directory and (directory / "conda-meta").is_dir() else None

    def env_python_version(self, name: str) -> str:
        """The ``X.Y`` version of the Python in the env called ``name``."""
        completed = subprocess.run(
            self.run_argv(name, ("python", "-c", "import sys; print('%d.%d' % sys.version_info[:2])")),
            check=True,
            capture_output=True,
            text=True,
        )
        return completed.stdout.strip().splitlines()[-1]

    def run_argv(self, env_name: str, argv: Sequence[str]) -> list[str]:
        """The command line that runs ``argv`` in the env, with its output passed through."""
        return [self.exe, "run", "-n", env_name, "--no-capture-output", *argv]


# --- the envs ------------------------------------------------------------------------------------------------------


def env_name(version: str, subdir: str | None = None) -> str:
    """The CI env for a Python version, e.g. ``eq1_pulse-ci-py313``.

    :param version: the ``X.Y`` Python version
    :param subdir: the conda platform it is built for when not the native one (``$CONDA_SUBDIR``), appended to the name
    """
    name = f"{ENV_BASE_NAME}-py{version.replace('.', '')}"
    return f"{name}-{subdir}" if subdir else name


def env_fingerprint(env_file_text: str, pyproject_text: str, subdir: str | None = None) -> str:
    """A fingerprint of what an env is built from: the rendered env file, and the dependencies in ``pyproject.toml``.

    Changes to the rest of ``pyproject.toml`` (tool settings) leave it unchanged.

    :param env_file_text: the rendered env file
    :param pyproject_text: the text of ``pyproject.toml``
    :param subdir: the conda platform, when not the native one
    :return: a hex digest
    """
    pyproject = tomllib.loads(pyproject_text)
    project = pyproject.get("project", {})
    inputs = {
        "env-file": env_file_text,
        "subdir": subdir or "",
        "build-system": pyproject.get("build-system", {}),
        "requires-python": project.get("requires-python"),
        "dependencies": project.get("dependencies", []),
        "optional-dependencies": project.get("optional-dependencies", {}),
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def read_stamp(prefix: Path) -> str | None:
    """The fingerprint the env at ``prefix`` was built from, or :obj:`None` without a stamp."""
    try:
        return (prefix / STAMP_NAME).read_text(encoding="utf-8").strip()
    except OSError:
        return None


_PYTHON_PACKAGE_METADATA = re.compile(r"site-packages/[^/]+\.(dist|egg)-info/")


def missing_env_file(prefix: Path) -> Path | None:
    """The first file a conda package installed in the env at ``prefix`` that is gone, or :obj:`None`.

    Each package lists its files in ``conda-meta/<package>.json``. A CI cache entry whose save was cut short restores
    an env that lacks some of them (the Python standard library, say) but can still carry a current stamp, which is
    copied first. Python packages (those with a ``dist-info``) are left out, because ``uv pip install`` may replace
    them and their lists then go stale, and so are compiled ``.pyc`` files, which Python writes again.
    """
    for record in sorted((prefix / "conda-meta").glob("*.json")):
        try:
            files: list[str] = json.loads(record.read_text(encoding="utf-8")).get("files", [])
        except (OSError, ValueError):
            return record
        if any(_PYTHON_PACKAGE_METADATA.search(file) for file in files):
            continue
        for file in files:
            if not file.endswith(".pyc") and not os.path.lexists(prefix / file):
                return prefix / file
    return None


def github_output(**outputs: str) -> None:
    """Append ``key=value`` lines to ``$GITHUB_OUTPUT``, the outputs of the running CI step; nothing outside CI."""
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as f:
            f.writelines(f"{key}={value}\n" for key, value in outputs.items())


def env_inputs(version: str, subdir: str | None) -> tuple[str, str]:
    """The rendered ``conda_env.yaml`` for a version, and the fingerprint of an env built from it.

    :param version: the ``X.Y`` Python version
    :param subdir: the conda platform, when not the native one
    :return: the env file's text and the fingerprint (see :func:`env_fingerprint`)
    """
    rendered = render_env_file(ENV_FILE.read_text(encoding="utf-8"), version)
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return rendered, env_fingerprint(rendered, pyproject, subdir)


def env_steps(conda: Conda, name: str, version: str, out_dir: Path, *, fresh: bool, subdir: str | None) -> list[Step]:
    """The steps of the ``env`` task: (re)build the conda env when needed, then install ``eq1_pulse[dev]``.

    Writes the rendered env file to ``out_dir``.
    """
    rendered, fingerprint = env_inputs(version, subdir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env_file = out_dir / ENV_FILE.name
    env_file.write_text(rendered, encoding="utf-8")

    prefix = conda.env_prefix(name)
    stamp = read_stamp(prefix) if prefix else None
    up_to_date = prefix is not None and stamp == fingerprint and not fresh
    missing = missing_env_file(prefix) if prefix and up_to_date else None
    if prefix and up_to_date and missing is None:
        build = Step("env", "conda env", (), note=f"reused {prefix}")
    else:

        def finish() -> None:
            new_prefix = conda.env_prefix(name)
            if new_prefix is None:
                raise RuntimeError(f"conda created {name}, but it isn't in {[str(d) for d in conda.envs_dirs()]}")
            if subdir:  # conda inside the env keeps to the subdir it was built for
                config = [conda.exe, "config", "--file", str(new_prefix / ".condarc"), "--set", "subdir", subdir]
                subprocess.run(config, check=True)
            (new_prefix / STAMP_NAME).write_text(fingerprint + "\n", encoding="utf-8")
            github_output(built="true")  # so CI's ci-env action saves the env to its cache

        # A directory where the env should be that isn't one, or an env missing files (both restored from a broken CI
        # cache entry), is deleted by the step: `conda env create` fails on the first, and conda can't be trusted to
        # remove the second.
        not_an_env = conda.env_dir(name) if prefix is None else None
        broken = not_an_env or (prefix if missing else None)
        remove = [(conda.exe, "env", "remove", "-n", name, "--yes")] if prefix and not missing else []
        if fresh:
            why = "--fresh"
        elif prefix is None:
            why = f"{not_an_env} was not a conda env" if not_an_env else "new"
        elif missing:
            why = f"incomplete: {missing.relative_to(prefix).as_posix()} is missing"
        else:
            why = "inputs changed" if stamp else "no stamp"
        build = Step(
            "env",
            "conda env",
            (*remove, (conda.exe, "env", "create", "-n", name, "-f", str(env_file))),
            in_env=False,
            clean=(broken,) if broken else (),
            on_success=finish,
            note=f"built ({why})",
        )
    # Editable, like `install_eq1_pulse.sh dev`, but without its --force-reinstall, which would download every
    # dependency again in each run of a reused env. uv finds the env through $CONDA_PREFIX, set by conda run.
    install = Step("env", "install eq1_pulse[dev]", (("uv", "pip", "install", "--editable", ".[dev]"),))
    return [build, install]


# --- the other tasks -----------------------------------------------------------------------------------------------


def task_steps(task: str, version: str, out_dir: Path) -> list[Step]:
    """The steps of a task other than ``env``.

    :param task: the task name
    :param version: the ``X.Y`` version of the env's Python
    :param out_dir: the directory for this version's logs and outputs
    """
    match task:
        case "audit":
            return [Step("audit", "audit", (("python", "ci/audit_requires_python.py"),))]
        case "build":
            dist = out_dir / "dist"
            return [Step("build", "build", (("uv", "build", "--wheel", "--out-dir", str(dist)),), clean=(dist,))]
        case "lint":
            return [
                Step("lint", "ruff check", (("ruff", "check", "."),)),
                Step("lint", "ruff format", (("ruff", "format", "--check", "."),)),
            ]
        case "typecheck":
            return [
                Step("typecheck", "mypy", (("mypy", "--python-version", version, "src", "tests"),)),
                Step("typecheck", "pyright", (("pyright", "--pythonversion", version, "src", "tests"),)),
            ]
        case "test":
            junit = out_dir / "junit.xml"
            return [
                Step(
                    "test",
                    "test",
                    (("pytest", f"--junitxml={junit}"),),
                    # One coverage data file per version, instead of each run overwriting ./.coverage
                    env_vars={"COVERAGE_FILE": str(out_dir / ".coverage")},
                    clean=(junit,),
                )
            ]
        case "docs":
            # From docs/, as `make html` runs it (docs/Makefile: SOURCEDIR=source)
            html = out_dir / "docs"
            return [
                Step("docs", "docs", (("sphinx-build", "-M", "html", "source", str(html)),), cwd=REPO_ROOT / "docs")
            ]
    raise ValueError(f"unknown task {task!r}")


# --- running -------------------------------------------------------------------------------------------------------

Executor = Callable[[Step, str, Path], int]
"""Runs a step's commands in the named env, writing their output to the log; returns the first nonzero exit code,
else 0."""


class ProcessExecutor:
    """Runs the commands as subprocesses, teeing their output to the log and (unless quiet) to the console."""

    def __init__(self, conda: Conda, *, quiet: bool) -> None:
        """Set up the executor.

        :param conda: runs the commands in the env
        :param quiet: write the output to the log only
        """
        self.conda = conda
        self.quiet = quiet
        self.github_groups = os.environ.get("GITHUB_ACTIONS") == "true" and not quiet

    def _echo(self, data: bytes) -> None:
        if not self.quiet:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def __call__(self, step: Step, env_name: str, log: Path) -> int:
        """Run the step; see :data:`Executor`."""
        env = dict(os.environ, PYTHONUNBUFFERED="1", **step.env_vars)
        if step.in_env:
            env.pop("VIRTUAL_ENV", None)  # uv would install into it; the step runs in the conda env
        if self.github_groups:
            print(f"::group::{step.label}", flush=True)
        try:
            with log.open("wb") as log_file:
                for command in step.commands:
                    argv = self.conda.run_argv(env_name, command) if step.in_env else list(command)
                    header = f"+ {shlex.join(command)}{f'  (in {env_name})' if step.in_env else ''}\n".encode()
                    log_file.write(header)
                    self._echo(header)
                    with subprocess.Popen(
                        argv,
                        cwd=step.cwd,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                    ) as process:
                        assert process.stdout is not None
                        # os.read returns what is there, so progress output without a newline shows up at once
                        while chunk := os.read(process.stdout.fileno(), 1 << 16):
                            log_file.write(chunk)
                            log_file.flush()
                            self._echo(chunk)
                    if process.returncode != 0:
                        return process.returncode
            return 0
        finally:
            if self.github_groups:
                print("::endgroup::", flush=True)


def _print_start(version: str, step: Step, log: Path) -> None:
    print(f"[ci/run.py] py{version} {step.label}: running, log in {_relative(log)}", flush=True)


def _print_result(result: Result) -> None:
    suffix = f" ({result.note})" if result.note else ""
    print(f"[ci/run.py] py{result.version} {result.label}: {result.status}{suffix}", flush=True)


@dataclass
class Target:
    """One Python version to run the tasks on, in one env."""

    version: str
    env_name: str
    out_dir: Path
    experimental: bool
    tasks: list[str]
    build_env: bool
    """Whether to build the env (the ``env`` task) rather than expect it to exist."""
    check_stamp: bool
    """Without the ``env`` task, whether the env's stamp must match the current inputs; :obj:`False` for an
    existing env given with ``--env``, which has none."""

    def steps(self, task: str) -> list[Step]:
        """The steps of a task other than ``env`` on this target (:func:`task_steps`)."""
        return task_steps(task, self.version, self.out_dir)


def env_problem(conda: Conda, target: Target, subdir: str | None) -> str | None:
    """Why the tasks can't run in the target's env without the ``env`` task, or :obj:`None` when they can.

    An outdated env would run them against the old packages: a new dependency would fail loudly, but a changed
    version would pass silently.
    """
    prefix = conda.env_prefix(target.env_name)
    if prefix is None:
        return f"no env {target.env_name}"
    if target.check_stamp and read_stamp(prefix) != env_inputs(target.version, subdir)[1]:
        return f"{target.env_name} is outdated"
    return None


def run_target(target: Target, conda: Conda, execute: Executor, *, fresh: bool, subdir: str | None) -> list[Result]:
    """Run the tasks on one version. A failing ``env`` task, or a missing or outdated env, skips the rest."""
    results: list[Result] = []

    def record(result: Result) -> None:
        results.append(result)
        _print_result(result)

    def skip_rest(tasks: Sequence[str], note: str) -> None:
        for task in tasks:
            for step in target.steps(task):
                record(Result(target.version, step.label, "skipped", note=note, experimental=target.experimental))

    other_tasks = [task for task in target.tasks if task != "env"]
    if target.build_env:
        for step in env_steps(conda, target.env_name, target.version, target.out_dir, fresh=fresh, subdir=subdir):
            result = run_step(step, target, execute)
            record(result)
            if result.status == "failed":
                skip_rest(other_tasks, "the env task failed")
                return results
    elif problem := env_problem(conda, target, subdir):
        note = f"{problem}: run the env task"
        record(Result(target.version, "env", "failed", note=note, experimental=target.experimental))
        skip_rest(other_tasks, problem)
        return results

    for task in other_tasks:
        for step in target.steps(task):
            record(run_step(step, target, execute))
    return results


def run_step(step: Step, target: Target, execute: Executor) -> Result:
    """Run one step, after removing its :attr:`Step.clean` paths, and time it."""
    if not step.commands:
        return Result(target.version, step.label, "passed", note=step.note, experimental=target.experimental)
    target.out_dir.mkdir(parents=True, exist_ok=True)
    for path in step.clean:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    log = target.out_dir / step.log_name
    _print_start(target.version, step, log)
    start = time.monotonic()
    code = execute(step, target.env_name, log)
    note = step.note if code == 0 else f"exit code {code}"
    if code == 0 and step.on_success:
        try:
            step.on_success()
        except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
            code, note = 1, f"after the commands: {error}"
    status: Status = "passed" if code == 0 else "failed"
    return Result(
        target.version, step.label, status, time.monotonic() - start, log, note, experimental=target.experimental
    )


# --- reporting -----------------------------------------------------------------------------------------------------

_HEADER = ("Python", "Step", "Result", "Time", "Log", "Note")


def _rows(results: Sequence[Result]) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    for r in results:
        python = f"{r.version} (experimental)" if r.experimental else r.version
        status = r.status.upper() if r.blocks else r.status
        seconds = f"{r.seconds:.0f} s" if r.log else ""
        log = _relative(r.log) if r.log else ""
        rows.append((python, r.label, status, seconds, log, r.note))
    return rows


def _relative(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def text_table(results: Sequence[Result]) -> str:
    """The results as an aligned plain-text table."""
    rows = [_HEADER, *_rows(results)]
    widths = [max(len(row[i]) for row in rows) for i in range(len(_HEADER))]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip() for row in rows]
    lines.insert(1, "  ".join("-" * width for width in widths))
    return "\n".join(lines)


def markdown_table(results: Sequence[Result]) -> str:
    """The results as a Markdown table, e.g. for ``$GITHUB_STEP_SUMMARY``."""
    lines = ["| " + " | ".join(_HEADER) + " |", "|" + "---|" * len(_HEADER)]
    lines += ["| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |" for row in _rows(results)]
    return "\n".join(lines) + "\n"


# --- the command line ----------------------------------------------------------------------------------------------


def _split(values: Sequence[str]) -> list[str]:
    return [item for value in values for item in value.split(",") if item]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the command line; ``tasks`` comes back in the order they run, ``python`` as a list (or :obj:`None`)."""
    parser = argparse.ArgumentParser(
        prog="python ci/run.py",
        description="Run eq1_pulse's CI tasks in conda envs built as CI builds them. See the module docstring.",
    )
    parser.add_argument(
        "tasks", nargs="*", metavar="TASK", help=f"tasks to run (default: all): {', '.join(TASK_NAMES)}"
    )
    parser.add_argument("--tasks", dest="task_list", action="append", default=[], metavar="T,T", help="same as TASK")
    parser.add_argument(
        "--python", action="append", metavar="X.Y[,X.Y]", help=f"Python versions (default: all in {TABLE})"
    )
    parser.add_argument("--env", metavar="NAME", help="run in this existing conda env (one version, no env task)")
    parser.add_argument(
        "--fresh", action="store_true", help="rebuild the envs even when their inputs are unchanged (env task)"
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="write the output to the logs only")
    ci = parser.add_argument_group("for CI")
    ci.add_argument(
        "--fail-experimental",
        action="store_true",
        help="exit with 1 on failures on experimental versions too (their CI jobs are continue-on-error instead)",
    )
    printers = ci.add_mutually_exclusive_group()
    printers.add_argument(
        "--print-env",
        action="store_true",
        help="print the CI env's name=..., path=... and fingerprint=... for one version (default-python), for "
        "$GITHUB_OUTPUT and a cache key, and exit",
    )
    printers.add_argument(
        "--print-matrix",
        action="store_true",
        help="print CI's task jobs as a tasks=... line for $GITHUB_OUTPUT: a JSON list of {task, python, "
        "experimental}, for a matrix include; and exit",
    )
    args = parser.parse_args(argv)

    requested = _split([*args.tasks, *args.task_list])
    unknown = sorted(set(requested) - set(TASK_NAMES))
    if unknown:
        parser.error(f"unknown task(s) {', '.join(unknown)}; choose from {', '.join(TASK_NAMES)}")
    args.tasks = [name for name in TASK_NAMES if not requested or name in requested]
    args.python = _split(args.python) if args.python else None
    for version in args.python or []:
        if not VERSION_RE.fullmatch(version):
            parser.error(f"--python takes versions like 3.13, got {version!r}")
    if args.env:
        if "env" in requested:
            parser.error("--env runs in an existing env; the env task builds the eq1_pulse-ci envs")
        args.tasks = [name for name in args.tasks if name != "env"]
        if args.python and len(args.python) != 1:
            parser.error("--env runs in one env, so on one version")
    if args.fresh and "env" not in args.tasks:
        parser.error("--fresh rebuilds the envs, so it needs the env task")
    if args.print_env and (requested or args.env or (args.python and len(args.python) != 1)):
        parser.error("--print-env takes one --python version at most, and no tasks or --env")
    if args.print_matrix and (requested or args.env or args.python):
        parser.error(f"--print-matrix lists every task on every version in {TABLE}: no tasks, --python or --env")
    return args


def select_versions(requested: Sequence[str] | None, configured: PythonVersions) -> list[str]:
    """The versions to run on, oldest first: ``requested``, or all configured ones."""
    versions = list(dict.fromkeys(requested)) if requested else list(configured.all)
    return sorted(versions, key=version_tuple)


def tasks_by_version(tasks: Sequence[str], versions: Sequence[str], configured: PythonVersions) -> dict[str, list[str]]:
    """The tasks to run on each version: the ``once`` tasks on the primary version only.

    The primary version is ``default-python`` when selected, else the first selected one.
    """
    primary = configured.default if configured.default in versions else versions[0]
    return {version: [task for task in tasks if task not in ONCE_TASKS or version == primary] for version in versions}


def plan(
    tasks: Sequence[str],
    versions: Sequence[str],
    configured: PythonVersions,
    *,
    platform: str,
    subdir: str | None,
    env: str | None = None,
) -> list[Target]:
    """One :class:`Target` per version, with the tasks of :func:`tasks_by_version`."""
    return [
        Target(
            version,
            env or env_name(version, subdir),
            out_dir=OUTPUT_ROOT / platform / (env or f"py{version}"),
            experimental=version not in configured.required,
            tasks=version_tasks,
            build_env="env" in tasks,
            check_stamp=env is None,
        )
        for version, version_tasks in tasks_by_version(tasks, versions, configured).items()
    ]


def ci_matrix(configured: PythonVersions) -> list[dict[str, Any]]:
    """CI's task jobs, task by task: the tasks a run on every configured version runs, except :data:`NOT_IN_CI_MATRIX`.

    :return: one ``{"task", "python", "experimental"}`` entry per job
    """
    tasks = [task for task in TASK_NAMES if task not in NOT_IN_CI_MATRIX]
    by_version = tasks_by_version(tasks, select_versions(None, configured), configured)
    return [
        {"task": task, "python": version, "experimental": version not in configured.required}
        for task in tasks
        for version, version_tasks in by_version.items()
        if task in version_tasks
    ]


def run(argv: Sequence[str] | None = None, *, conda: Conda | None = None, execute: Executor | None = None) -> int:
    """Run the CI tasks from the command line ``argv``; return the exit code."""
    args = parse_args(argv)
    configured = load()
    subdir = os.environ.get("CONDA_SUBDIR") or None
    if args.print_matrix:
        print(f"tasks={json.dumps(ci_matrix(configured))}")
        return 0
    conda = conda or Conda.find()
    if args.print_env:
        version = args.python[0] if args.python else configured.default
        name = env_name(version, subdir)
        print(f"name={name}\npath={conda.env_location(name)}\nfingerprint={env_inputs(version, subdir)[1]}")
        return 0
    platform = conda.platform()

    if args.env:
        if conda.env_prefix(args.env) is None:
            raise SystemExit(f"ci/run.py: no conda env {args.env}")
        version = conda.env_python_version(args.env)
        if args.python and args.python != [version]:
            raise SystemExit(f"ci/run.py: {args.env} has Python {version}, not {args.python[0]}")
        versions = [version]
    else:
        versions = select_versions(args.python, configured)
    for version in versions:
        if version not in configured.all:
            print(f"[ci/run.py] note: {version} is not in {TABLE}: it runs as an experimental version")

    targets = plan(args.tasks, versions, configured, platform=platform, subdir=subdir, env=args.env)
    print(f"[ci/run.py] {platform}, Python {', '.join(versions)}: {', '.join(args.tasks)}", flush=True)
    execute = execute or ProcessExecutor(conda, quiet=args.quiet)
    results = [
        result for target in targets for result in run_target(target, conda, execute, fresh=args.fresh, subdir=subdir)
    ]
    return report(results, OUTPUT_ROOT / platform, fail_experimental=args.fail_experimental)


def report(results: Sequence[Result], platform_dir: Path, *, fail_experimental: bool = False) -> int:
    """Print the summary, write it to ``summary.md`` (and ``$GITHUB_STEP_SUMMARY``); return the exit code.

    :param results: the results of every step
    :param platform_dir: where ``summary.md`` goes
    :param fail_experimental: return 1 on failures on experimental versions too
    """
    print("\n" + text_table(results), flush=True)
    platform_dir.mkdir(parents=True, exist_ok=True)
    markdown = markdown_table(results)
    (platform_dir / "summary.md").write_text(markdown, encoding="utf-8")
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write(markdown)
    failed = [r for r in results if r.blocks]
    if failed:
        print(f"\n{len(failed)} step(s) failed: {', '.join(f'py{r.version} {r.label}' for r in failed)}")
        return 1
    experimental_failures = sum(r.status == "failed" for r in results)
    if experimental_failures:
        prefix = "" if fail_experimental else "OK, but "
        print(f"\n{prefix}{experimental_failures} step(s) failed on experimental versions")
    return 1 if experimental_failures and fail_experimental else 0


def main() -> int:
    """The entry point."""
    try:
        return run()
    except KeyboardInterrupt:
        print("\n[ci/run.py] interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
