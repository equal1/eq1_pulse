"""``.github/workflows/ci.yml`` runs every task of ``ci/run.py``: the jobs of ``--print-matrix``, and the rest."""

import re
from pathlib import Path
from typing import Any

import pytest
from python_versions import REPO_ROOT
from ruamel.yaml import YAML
from run import NOT_IN_CI_MATRIX, TASK_NAMES

WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
ACTIONS = REPO_ROOT / ".github" / "actions"
CI_ENV = "./.github/actions/ci-env"
_RUN_TASK_RE = re.compile(r"(?:\$CI_RUN|ci/run\.py) ([a-z][a-z-]*)(?![\w-])")
"""A step that runs a task named in its command, e.g. ``$CI_RUN docs``, not the task job's ``$CI_RUN "$TASK"``."""


def _load(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        loaded: dict[str, Any] = YAML(typ="safe", pure=True).load(f)
        return loaded


@pytest.fixture(scope="module")
def jobs() -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = _load(WORKFLOW)["jobs"]
    return loaded


def _runs(steps: list[dict[str, Any]]) -> list[str]:
    return [step.get("run", "") for step in steps]


def _task_step(job: dict[str, Any]) -> dict[str, Any]:
    """The step of a matrix job that runs its task."""
    steps: list[dict[str, Any]] = job["steps"]
    (step,) = [step for step in steps if "$CI_RUN" in step.get("run", "")]
    return step


def test_the_matrix_job_outputs_the_jobs_of_print_matrix(jobs: dict[str, dict[str, Any]]) -> None:
    job = jobs["matrix"]
    (step,) = [step for step in job["steps"] if "$CI_RUN --print-matrix" in step.get("run", "")]
    assert 'tee -a "$GITHUB_OUTPUT"' in step["run"]
    assert job["outputs"]["tasks"] == f"${{{{ steps.{step['id']}.outputs.tasks }}}}"  # the tasks= line


def test_the_task_job_runs_the_jobs_of_print_matrix(jobs: dict[str, dict[str, Any]]) -> None:
    job = jobs["task"]
    assert job["strategy"]["matrix"] == {"include": "${{ fromJSON(needs.matrix.outputs.tasks) }}"}
    assert job["strategy"]["fail-fast"] is False
    step = _task_step(job)
    assert step["env"]["TASK"] == "${{ matrix.task }}"
    assert step["env"]["PYTHON_VERSION"] == "${{ matrix.python }}"
    assert "--fail-experimental" in step["run"]  # so an experimental failure shows, without blocking


def test_only_the_experimental_versions_are_continue_on_error(jobs: dict[str, dict[str, Any]]) -> None:
    assert jobs["task"]["continue-on-error"] == "${{ matrix.experimental }}"
    assert all("continue-on-error" not in job for name, job in jobs.items() if name != "task")


def test_the_tasks_outside_the_matrix_run_elsewhere(jobs: dict[str, dict[str, Any]]) -> None:
    steps = [step for job in jobs.values() for step in job.get("steps", [])]
    steps += [step for action in ACTIONS.glob("*/action.yml") for step in _load(action)["runs"]["steps"]]
    named = {task for run in _runs(steps) for task in _RUN_TASK_RE.findall(run)}
    assert named == set(NOT_IN_CI_MATRIX)  # env in ci-env, docs in a job of its own
    assert set(TASK_NAMES) > NOT_IN_CI_MATRIX


def test_ci_success_needs_every_other_job_and_always_runs(jobs: dict[str, dict[str, Any]]) -> None:
    # A skipped required check counts as passed, so ci-success must run even when a job it needs fails.
    assert sorted(jobs["ci-success"]["needs"]) == sorted(set(jobs) - {"ci-success"})
    assert jobs["ci-success"]["if"] == "always()"


def test_every_job_running_a_task_checks_out_then_gets_its_env(jobs: dict[str, dict[str, Any]]) -> None:
    for name in set(jobs) - {"matrix", "ci-success"}:
        uses = [step.get("uses", "") for step in jobs[name]["steps"]]
        assert uses[0].startswith("actions/checkout@"), name
        assert uses[1] == CI_ENV, name


def test_every_job_that_installs_eq1_pulse_checks_out_the_tags_its_version_comes_from(
    jobs: dict[str, dict[str, Any]],
) -> None:
    """setuptools-git-versioning derives the version from the last tag: a shallow checkout has none."""
    for name in set(jobs) - {"matrix", "ci-success"}:
        checkout = jobs[name]["steps"][0]
        assert checkout.get("with", {}).get("fetch-depth") == 0, name


def test_the_docs_job_publishes_on_main_docs_branches_and_version_tags(jobs: dict[str, dict[str, Any]]) -> None:
    condition = " ".join(jobs["docs"]["if"].split())
    for ref in ("github.ref == 'refs/heads/main'", "'refs/heads/docs-'", "'refs/tags/v'"):
        assert ref in condition
    (publish,) = [run for run in _runs(jobs["docs"]["steps"]) if "rsync" in run]
    assert '"/local/work/phanos/eq1_pulse-docs/$GIT_VERSION/"' in publish


def test_setup_conda_reuses_the_runners_conda_with_conda_forge_only() -> None:
    (step,) = [step for step in _load(ACTIONS / "setup-conda" / "action.yml")["runs"]["steps"] if "uses" in step]
    assert step["uses"].startswith("equal1/setup-miniconda@")  # the fork that takes $CONDA on aarch64 too
    assert step["with"]["activate-environment"] == ""
    assert step["with"]["conda-remove-defaults"] == "true"  # conda_env.yaml uses conda-forge only


def test_the_local_actions_exist() -> None:
    texts = [WORKFLOW.read_text(encoding="utf-8")]
    texts += [path.read_text(encoding="utf-8") for path in ACTIONS.glob("*/action.yml")]
    local = {match for text in texts for match in re.findall(r"uses: (\./\S+)", text)}
    assert local, "no local actions found"
    for action in local:
        assert (REPO_ROOT / action / "action.yml").is_file(), action
