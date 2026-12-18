"""The local CI runner, ``ci/run.py``: planning, the env task, running and reporting, with a fake conda."""

import json
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import run
from python_versions import ENV_FILE, REPO_ROOT, PythonVersions, load, render_env_file
from ruamel.yaml import YAML
from run import (
    STAMP_NAME,
    TASK_NAMES,
    Conda,
    ProcessExecutor,
    Result,
    Step,
    env_fingerprint,
    env_name,
    env_steps,
    markdown_table,
    parse_args,
    plan,
    text_table,
)

VERSIONS = PythonVersions(("3.12", "3.13"), (), "3.12", {})


class FakeConda(Conda):
    """A conda with one envs dir, ``root``, resolving envs as conda does; :meth:`add` makes an env there."""

    def __init__(self, root: Path) -> None:
        super().__init__("conda")
        self.root = root
        self.versions: dict[str, str] = {}  # env name -> Python version

    def info(self) -> dict[str, Any]:
        return {"platform": "linux-64", "envs_dirs": [str(self.root)]}

    def env_python_version(self, name: str) -> str:
        return self.versions[name]

    def add(self, name: str, version: str, *, stamp: str | None = None) -> Path:
        self.versions[name] = version
        prefix = self.root / name
        (prefix / "conda-meta").mkdir(parents=True, exist_ok=True)
        if stamp is not None:
            (prefix / STAMP_NAME).write_text(stamp, encoding="utf-8")
        return prefix


class RecordingExecutor:
    """Records the steps it is asked to run, and fails the ones listed in ``fail``."""

    def __init__(self, conda: FakeConda | None = None, fail: set[tuple[str, str]] | None = None) -> None:
        self.conda = conda
        self.fail = fail or set()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, step: Step, env: str, log: Path) -> int:
        self.calls.append((env, step.label))
        log.write_text(f"{step.commands}\n", encoding="utf-8")
        if (env, step.label) in self.fail:
            return 3
        if step.label == "env: conda env" and self.conda is not None:  # "create" the env
            self.conda.add(env, env.removeprefix("eq1_pulse-ci-py").replace("3", "3.", 1))
        return 0


@pytest.fixture(autouse=True)
def _no_github_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building an env writes to ``$GITHUB_OUTPUT``: not to the one of the CI step running these tests."""
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)


@pytest.fixture
def output_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / ".ci-local"
    monkeypatch.setattr(run, "OUTPUT_ROOT", root)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("CONDA_SUBDIR", raising=False)
    return root


def _fingerprint(version: str) -> str:
    rendered = render_env_file(ENV_FILE.read_text(encoding="utf-8"), version)
    return env_fingerprint(rendered, (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


# --- the env file and the env names --------------------------------------------------------------------------------


def test_env_names_carry_the_version_and_a_foreign_platform() -> None:
    assert env_name("3.13") == "eq1_pulse-ci-py313"
    assert env_name("3.12", "linux-64") == "eq1_pulse-ci-py312-linux-64"


def test_the_fingerprint_follows_the_dependencies_but_not_the_tool_settings() -> None:
    pyproject = '[project]\ndependencies = ["numpy"]\n\n[tool.ruff]\nline-length = 120\n'
    base = env_fingerprint("python=3.13", pyproject)
    assert env_fingerprint("python=3.13", pyproject.replace("120", "100")) == base
    assert env_fingerprint("python=3.13", pyproject.replace('"numpy"', '"numpy<2"')) != base
    assert env_fingerprint("python=3.12", pyproject) != base
    assert env_fingerprint("python=3.13", pyproject, "linux-64") != base


# --- the env task --------------------------------------------------------------------------------------------------


def test_a_new_env_is_created_then_stamped(tmp_path: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    build, install = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert [command[1:3] for command in build.commands] == [("env", "create")]
    assert not build.in_env
    assert build.note == "built (new)"
    rendered = (tmp_path / "out" / "conda_env.yaml").read_text(encoding="utf-8")
    assert rendered == render_env_file(ENV_FILE.read_text(encoding="utf-8"), "3.13")
    assert rendered.count("- python=3.13\n") == 1
    assert install.in_env
    assert install.commands == (("uv", "pip", "install", "--editable", ".[dev]"),)

    prefix = conda.add("eq1_pulse-ci-py313", "3.13")  # what `conda env create` does
    assert build.on_success is not None
    build.on_success()
    assert (prefix / STAMP_NAME).read_text(encoding="utf-8").strip() == _fingerprint("3.13")


def test_an_env_with_the_current_stamp_is_reused(tmp_path: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("eq1_pulse-ci-py313", "3.13", stamp=_fingerprint("3.13"))
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert build.commands == ()
    assert build.note.startswith("reused")


@pytest.mark.parametrize(("stamp", "why"), [("outdated", "inputs changed"), (None, "no stamp")])
def test_an_outdated_env_is_removed_and_created_again(tmp_path: Path, stamp: str | None, why: str) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("eq1_pulse-ci-py313", "3.13", stamp=stamp)
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert [command[1:3] for command in build.commands] == [("env", "remove"), ("env", "create")]
    assert build.note == f"built ({why})"


def _install_package(prefix: Path, package: str, files: dict[str, bool]) -> None:
    """Record a conda package in ``conda-meta``, with its files; those mapped to :obj:`True` are put in place."""
    (prefix / "conda-meta" / f"{package}.json").write_text(json.dumps({"files": list(files)}), encoding="utf-8")
    for file, present in files.items():
        if present:
            (prefix / file).parent.mkdir(parents=True, exist_ok=True)
            (prefix / file).touch()


def test_an_up_to_date_env_with_all_its_files_is_reused(tmp_path: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    prefix = conda.add("eq1_pulse-ci-py313", "3.13", stamp=_fingerprint("3.13"))
    _install_package(prefix, "python-3.13.5-h1", {"bin/python3.13": True, "lib/python3.13/urllib/parse.py": True})
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert build.commands == ()


def test_an_env_missing_a_file_of_its_packages_is_deleted_and_created_again(tmp_path: Path) -> None:
    # What a CI cache entry whose save was cancelled half-way restores: the stamp is there, part of the env isn't.
    conda = FakeConda(tmp_path / "envs")
    prefix = conda.add("eq1_pulse-ci-py313", "3.13", stamp=_fingerprint("3.13"))
    _install_package(prefix, "python-3.13.5-h1", {"bin/python3.13": True, "lib/python3.13/urllib/parse.py": False})
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert [command[1:3] for command in build.commands] == [("env", "create")]  # conda isn't trusted to remove it
    assert build.clean == (prefix,)
    assert build.note == "built (incomplete: lib/python3.13/urllib/parse.py is missing)"


def test_python_packages_and_compiled_files_dont_make_an_env_incomplete(tmp_path: Path) -> None:
    # uv may replace a Python package conda installed (and drop files its conda-meta still lists); .pyc files come back.
    conda = FakeConda(tmp_path / "envs")
    prefix = conda.add("eq1_pulse-ci-py313", "3.13", stamp=_fingerprint("3.13"))
    site = "lib/python3.13/site-packages"
    _install_package(
        prefix,
        "packaging-26.3-pyh1",
        {f"{site}/packaging/__init__.py": True, f"{site}/packaging-26.3.dist-info/direct_url.json": False},
    )
    _install_package(prefix, "python-3.13.5-h1", {"lib/python3.13/__pycache__/abc.cpython-313.pyc": False})
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert build.commands == ()


def test_fresh_rebuilds_an_up_to_date_env(tmp_path: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("eq1_pulse-ci-py313", "3.13", stamp=_fingerprint("3.13"))
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=True, subdir=None)
    assert [command[1:3] for command in build.commands] == [("env", "remove"), ("env", "create")]
    assert build.note == "built (--fresh)"


def test_a_directory_that_isnt_an_env_is_deleted_before_creating_the_env(tmp_path: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    leftover = tmp_path / "envs" / "eq1_pulse-ci-py313"  # e.g. restored from a broken CI cache entry
    leftover.mkdir(parents=True)
    build, _ = env_steps(conda, "eq1_pulse-ci-py313", "3.13", tmp_path / "out", fresh=False, subdir=None)
    assert [command[1:3] for command in build.commands] == [("env", "create")]  # conda can't remove a non-env
    assert build.clean == (leftover,)
    assert build.note == f"built ({leftover} was not a conda env)"


def test_envs_resolve_as_dash_n_does_through_envs_dirs(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"

    class TwoDirs(Conda):
        def info(self) -> dict[str, Any]:
            return {"platform": "linux-64", "envs_dirs": [str(first), str(second)]}

    conda = TwoDirs("conda")
    assert conda.env_prefix("x") is None
    (second / "x" / "conda-meta").mkdir(parents=True)
    assert conda.env_prefix("x") == second / "x"
    (first / "x").mkdir(parents=True)  # -n x now resolves here, and it isn't an env
    assert conda.env_dir("x") == first / "x"
    assert conda.env_prefix("x") is None


def test_a_new_env_goes_to_the_first_writable_envs_dir(tmp_path: Path) -> None:
    (tmp_path / "a-file").touch()
    unusable, first, second = tmp_path / "a-file" / "envs", tmp_path / "first" / "envs", tmp_path / "second"

    class ThreeDirs(Conda):
        def info(self) -> dict[str, Any]:
            return {"platform": "linux-64", "envs_dirs": [str(unusable), str(first), str(second)]}

    conda = ThreeDirs("conda")
    assert conda.env_location("x") == first / "x"  # first doesn't exist yet, but conda can make it
    (second / "x").mkdir(parents=True)
    assert conda.env_location("x") == second / "x"  # where -n x resolves


# --- the tasks -----------------------------------------------------------------------------------------------------


def test_lint_runs_ruff_check_and_ruff_format_check() -> None:
    steps = run.task_steps("lint", "3.12", Path("unused"))
    assert [step.commands for step in steps] == [(("ruff", "check", "."),), (("ruff", "format", "--check", "."),)]


def test_the_ruff_extra_pins_the_ruff_of_pre_commit() -> None:
    # The lint task runs the env's ruff: another version than pre-commit's could lint or format differently.
    with (REPO_ROOT / ".pre-commit-config.yaml").open(encoding="utf-8") as f:
        pre_commit: dict[str, Any] = YAML(typ="safe", pure=True).load(f)
    (rev,) = [repo["rev"] for repo in pre_commit["repos"] if repo["repo"].endswith("/ruff-pre-commit")]
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        pyproject = tomllib.load(f)
    assert pyproject["project"]["optional-dependencies"]["ruff"] == [f"ruff=={rev.removeprefix('v')}"]


def test_typecheck_targets_the_envs_version() -> None:
    mypy, pyright = run.task_steps("typecheck", "3.13", Path("unused"))
    assert mypy.commands == (("mypy", "--python-version", "3.13", "src", "tests"),)
    assert pyright.commands == (("pyright", "--pythonversion", "3.13", "src", "tests"),)


def test_test_writes_junit_xml_and_coverage_data_per_version(tmp_path: Path) -> None:
    (step,) = run.task_steps("test", "3.12", tmp_path)
    assert step.commands == (("pytest", f"--junitxml={tmp_path / 'junit.xml'}"),)
    assert step.env_vars == {"COVERAGE_FILE": str(tmp_path / ".coverage")}  # not ./.coverage, shared by the versions
    assert step.clean == (tmp_path / "junit.xml",)


def test_docs_builds_the_html_as_make_html_does(tmp_path: Path) -> None:
    (step,) = run.task_steps("docs", "3.12", tmp_path)
    assert step.commands == (("sphinx-build", "-M", "html", "source", str(tmp_path / "docs")),)
    assert (step.cwd / "source" / "conf.py").is_file()
    makefile = (step.cwd / "Makefile").read_text(encoding="utf-8")
    assert "SOURCEDIR     = source" in makefile  # what `make html` passes


def test_an_unknown_task_has_no_steps() -> None:
    with pytest.raises(ValueError, match="unknown task 'tests'"):
        run.task_steps("tests", "3.12", Path("unused"))


# --- the command line and the plan ---------------------------------------------------------------------------------


def test_all_tasks_run_by_default_in_their_order() -> None:
    assert parse_args([]).tasks == list(TASK_NAMES)


@pytest.mark.parametrize(
    "argv",
    [["test", "typecheck"], ["test,typecheck"], ["--tasks", "typecheck,test"], ["--tasks", "test", "typecheck"]],
)
def test_tasks_can_be_named_in_any_order_and_form(argv: list[str]) -> None:
    assert parse_args(argv).tasks == ["typecheck", "test"]


def test_python_versions_can_be_repeated_or_comma_separated() -> None:
    assert parse_args(["--python", "3.12,3.13", "--python", "3.14"]).python == ["3.12", "3.13", "3.14"]
    assert parse_args([]).python is None


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["tests"], "unknown task"),
        (["--python", "3.13.1"], "versions like 3.13"),
        (["--env", "eq1_pulse-dev", "env"], "existing env"),
        (["--env", "eq1_pulse-dev", "--python", "3.12,3.13"], "one version"),
        (["test", "--fresh"], "needs the env task"),
        (["--env", "eq1_pulse-dev", "--fresh"], "needs the env task"),
    ],
)
def test_bad_command_lines_are_rejected(argv: list[str], error: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        parse_args(argv)
    assert exit_info.value.code == 2
    assert error in capsys.readouterr().err


def test_env_leaves_out_the_env_task() -> None:
    assert parse_args(["--env", "eq1_pulse-dev"]).tasks == [t for t in TASK_NAMES if t != "env"]


def test_the_once_tasks_run_on_default_python_only(output_root: Path) -> None:
    targets = plan(list(TASK_NAMES), ["3.12", "3.13"], VERSIONS, platform="linux-64", subdir=None)
    assert [(t.version, t.env_name, t.tasks) for t in targets] == [
        ("3.12", "eq1_pulse-ci-py312", list(TASK_NAMES)),
        ("3.13", "eq1_pulse-ci-py313", ["env", "audit", "typecheck", "test"]),
    ]
    assert targets[1].out_dir == output_root / "linux-64" / "py3.13"
    assert all(t.build_env and not t.experimental for t in targets)


def test_without_default_python_the_once_tasks_run_on_the_first_version() -> None:
    (target,) = plan(["lint", "test"], ["3.13"], VERSIONS, platform="linux-64", subdir=None)
    assert target.tasks == ["lint", "test"]
    assert not target.build_env


def test_versions_outside_the_table_are_experimental() -> None:
    targets = plan(["test"], ["3.13", "3.14"], VERSIONS, platform="linux-64", subdir="linux-64")
    assert [(t.env_name, t.experimental) for t in targets] == [
        ("eq1_pulse-ci-py313-linux-64", False),
        ("eq1_pulse-ci-py314-linux-64", True),
    ]


# --- running -------------------------------------------------------------------------------------------------------


def test_a_full_run_passes_and_writes_the_summary(tmp_path: Path, output_root: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    configured = load()
    executor = RecordingExecutor(conda)
    assert run.run([], conda=conda, execute=executor) == 0

    default_env = env_name(configured.default)
    assert (default_env, "lint: ruff check") in executor.calls
    assert (default_env, "docs") in executor.calls
    for version in configured.all:
        assert (env_name(version), "env: conda env") in executor.calls
        assert (env_name(version), "typecheck: pyright") in executor.calls
        assert (conda.root / env_name(version) / STAMP_NAME).is_file()
    summary = (output_root / "linux-64" / "summary.md").read_text(encoding="utf-8")
    assert "| typecheck: mypy | passed |" in summary


def test_a_failing_env_skips_that_versions_other_tasks(tmp_path: Path, output_root: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    version = load().required[-1]
    executor = RecordingExecutor(conda, fail={(env_name(version), "env: conda env")})
    assert run.run(["--python", version, "env", "typecheck"], conda=conda, execute=executor) == 1
    assert executor.calls == [(env_name(version), "env: conda env")]
    summary = (output_root / "linux-64" / "summary.md").read_text(encoding="utf-8")
    assert "| env: conda env | FAILED |" in summary
    assert "| typecheck: mypy | skipped |" in summary


def test_an_env_that_conda_puts_elsewhere_fails_the_env_task(tmp_path: Path, output_root: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    version = load().default
    executor = RecordingExecutor()  # without the conda, the "create" doesn't add the env where -n looks
    assert run.run(["--python", version, "env", "audit"], conda=conda, execute=executor) == 1
    assert executor.calls == [(env_name(version), "env: conda env")]
    summary = (output_root / "linux-64" / "summary.md").read_text(encoding="utf-8")
    assert "| env: conda env | FAILED |" in summary
    assert f"after the commands: conda created {env_name(version)}, but it isn't in" in summary
    assert "| audit | skipped |" in summary


def test_a_missing_env_fails_the_run(tmp_path: Path, output_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conda = FakeConda(tmp_path / "envs")
    version = load().default
    executor = RecordingExecutor(conda)
    assert run.run(["--python", version, "audit"], conda=conda, execute=executor) == 1
    assert executor.calls == []
    assert f"no env {env_name(version)}: run the env task" in capsys.readouterr().out


@pytest.mark.parametrize("stamp", ["outdated", None])
def test_an_outdated_env_fails_the_run_without_the_env_task(
    tmp_path: Path, output_root: Path, capsys: pytest.CaptureFixture[str], stamp: str | None
) -> None:
    conda = FakeConda(tmp_path / "envs")
    version = load().default
    conda.add(env_name(version), version, stamp=stamp)
    executor = RecordingExecutor(conda)
    assert run.run(["--python", version, "audit"], conda=conda, execute=executor) == 1
    assert executor.calls == []
    assert f"{env_name(version)} is outdated: run the env task" in capsys.readouterr().out

    conda.add(env_name(version), version, stamp=_fingerprint(version))
    assert run.run(["--python", version, "audit"], conda=conda, execute=executor) == 0
    assert executor.calls == [(env_name(version), "audit")]


def test_failures_on_experimental_versions_dont_fail_the_run(
    tmp_path: Path, output_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("eq1_pulse-ci-py399", "3.99", stamp=_fingerprint("3.99"))
    executor = RecordingExecutor(conda, fail={("eq1_pulse-ci-py399", "test")})
    assert run.run(["--python", "3.99", "test"], conda=conda, execute=executor) == 0
    out = capsys.readouterr().out
    assert "3.99 is not in [tool.eq1_pulse.ci]" in out
    assert "OK, but 1 step(s) failed on experimental versions" in out


def test_an_existing_env_runs_on_its_own_version(tmp_path: Path, output_root: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("my-env", "3.13")
    executor = RecordingExecutor(conda)
    assert run.run(["--env", "my-env", "audit"], conda=conda, execute=executor) == 0
    assert executor.calls == [("my-env", "audit")]
    assert (output_root / "linux-64" / "my-env" / "audit.log").is_file()
    with pytest.raises(SystemExit, match=r"has Python 3\.13, not 3\.12"):
        run.run(["--env", "my-env", "--python", "3.12", "audit"], conda=conda, execute=executor)


def test_the_process_executor_tees_each_command_and_stops_at_the_first_failure(tmp_path: Path) -> None:
    log = tmp_path / "step.log"
    python = sys.executable
    step = Step(
        "demo",
        "demo",
        (
            (python, "-c", 'print("first")'),
            (python, "-c", 'import sys; print("second"); sys.exit(4)'),
            (python, "-c", 'print("never")'),
        ),
        in_env=False,
    )
    assert ProcessExecutor(Conda("conda"), quiet=True)(step, "unused", log) == 4
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("+ ") and 'print("first")' in lines[0]
    assert lines[1:4:2] == ["first", "second"]
    assert not any("never" in line for line in lines)  # not even echoed


def test_the_process_executor_passes_the_steps_env_vars_and_cwd(tmp_path: Path) -> None:
    python = sys.executable
    command = (python, "-c", 'import os; print(os.environ["CI_RUN_DEMO"], os.getcwd())')
    step = Step("demo", "demo", (command,), in_env=False, env_vars={"CI_RUN_DEMO": "set"}, cwd=tmp_path)
    assert ProcessExecutor(Conda("conda"), quiet=True)(step, "unused", tmp_path / "step.log") == 0
    output = (tmp_path / "step.log").read_text(encoding="utf-8").splitlines()[1]
    assert output == f"set {tmp_path.resolve()}"


# --- reporting -----------------------------------------------------------------------------------------------------


def test_the_tables_mark_blocking_failures_and_experimental_versions(tmp_path: Path) -> None:
    results = [
        Result("3.12", "typecheck: mypy", "passed", 12.4, REPO_ROOT / ".ci-local" / "x" / "mypy.log"),
        Result("3.12", "test", "failed", 3, None, "exit code 1"),
        Result("3.14", "test", "failed", experimental=True),
    ]
    text = text_table(results).splitlines()
    assert text[0].split() == ["Python", "Step", "Result", "Time", "Log", "Note"]
    assert text[2].split() == ["3.12", "typecheck:", "mypy", "passed", "12", "s", ".ci-local/x/mypy.log"]
    assert "FAILED" in text[3]
    assert "3.14 (experimental)" in text[4] and "failed" in text[4]
    assert markdown_table(results).splitlines()[3] == "| 3.12 | test | FAILED |  |  | exit code 1 |"


def test_conda_is_the_one_whose_base_python_runs_the_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "miniconda3"
    own = base / ("Scripts/conda.exe" if sys.platform == "win32" else "bin/conda")
    own.parent.mkdir(parents=True)
    own.touch()
    other = str(tmp_path / "other" / "conda")
    monkeypatch.setenv("CONDA_EXE", other)
    assert Conda.find(base).exe == other  # without condabin/ it isn't a conda installation's base
    (base / "condabin").mkdir()
    assert Conda.find(base).exe == str(own)
    assert Conda.find(base / "envs" / "eq1_pulse-dev").exe == other  # an env: no conda of its own


# --- for CI --------------------------------------------------------------------------------------------------------


def test_print_env_names_the_env_where_conda_puts_it_and_its_fingerprint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CONDA_SUBDIR", raising=False)
    conda = FakeConda(tmp_path / "envs")
    assert run.run(["--print-env", "--python", "3.13"], conda=conda) == 0
    assert capsys.readouterr().out.splitlines() == [
        "name=eq1_pulse-ci-py313",
        f"path={tmp_path / 'envs' / 'eq1_pulse-ci-py313'}",
        f"fingerprint={_fingerprint('3.13')}",
    ]
    default = load().default
    assert run.run(["--print-env"], conda=conda) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"name={env_name(default)}"


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["--print-env", "test"], "--print-env takes"),
        (["--print-env", "--python", "3.12,3.13"], "--print-env takes"),
        (["--print-matrix", "test"], "--print-matrix lists"),
        (["--print-matrix", "--python", "3.13"], "--print-matrix lists"),
        (["--print-matrix", "--print-env"], "not allowed with"),
    ],
)
def test_the_print_options_take_no_tasks(argv: list[str], error: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv)
    assert error in capsys.readouterr().err


def test_the_ci_matrix_runs_what_a_run_on_every_version_runs_task_by_task() -> None:
    configured = PythonVersions(("3.12", "3.13"), ("3.14",), "3.13", {})
    assert [(job["task"], job["python"], job["experimental"]) for job in run.ci_matrix(configured)] == [
        ("audit", "3.12", False),
        ("audit", "3.13", False),
        ("audit", "3.14", True),
        ("build", "3.13", False),  # the once tasks on default-python, not on the first version
        ("lint", "3.13", False),
        ("typecheck", "3.12", False),
        ("typecheck", "3.13", False),
        ("typecheck", "3.14", True),
        ("test", "3.12", False),
        ("test", "3.13", False),
        ("test", "3.14", True),
    ]  # no env (ci-env runs it in every job) and no docs (a job of its own)


def test_print_matrix_prints_the_ci_matrix_as_a_github_output_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert run.run(["--print-matrix"], conda=FakeConda(Path("unused"))) == 0
    lines = capsys.readouterr().out.splitlines()  # key=value lines, for $GITHUB_OUTPUT
    assert lines == [f"tasks={json.dumps(run.ci_matrix(load()))}"]


def test_building_an_env_tells_ci_to_save_it(
    tmp_path: Path, output_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    github_output = tmp_path / "github_output"
    github_output.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(github_output))
    conda = FakeConda(tmp_path / "envs")
    executor = RecordingExecutor(conda)
    assert run.run(["--python", "3.13", "env"], conda=conda, execute=executor) == 0  # new: built
    assert github_output.read_text(encoding="utf-8") == "built=true\n"
    github_output.write_text("", encoding="utf-8")
    assert run.run(["--python", "3.13", "env"], conda=conda, execute=executor) == 0  # current: reused
    assert github_output.read_text(encoding="utf-8") == ""


def test_fail_experimental_fails_the_run_on_experimental_failures(tmp_path: Path, output_root: Path) -> None:
    conda = FakeConda(tmp_path / "envs")
    conda.add("eq1_pulse-ci-py399", "3.99", stamp=_fingerprint("3.99"))  # current, so the test step runs and fails
    executor = RecordingExecutor(conda, fail={("eq1_pulse-ci-py399", "test")})
    assert run.run(["--python", "3.99", "test", "--fail-experimental"], conda=conda, execute=executor) == 1
    assert executor.calls == [("eq1_pulse-ci-py399", "test")]
