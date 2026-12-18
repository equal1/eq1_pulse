"""The supported Python versions: ``[tool.eq1_pulse.ci]`` itself, and every other place that names a version.

When one of the consistency tests fails, fix the file it names so that it agrees with ``[tool.eq1_pulse.ci]`` in
``pyproject.toml``. Change the supported versions there, never only in one of these places.
"""

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from packaging.specifiers import SpecifierSet
from python_versions import ENV_FILE, PYPROJECT, TABLE, PythonVersions, load, main, render_env_file
from ruamel.yaml import YAML

CLASSIFIER_PREFIX = "Programming Language :: Python :: "


@pytest.fixture(scope="module")
def versions() -> PythonVersions:
    return load()


@pytest.fixture(scope="module")
def pyproject() -> dict[str, Any]:
    with PYPROJECT.open("rb") as f:
        return tomllib.load(f)


def _python_dependencies() -> list[str]:
    """The ``python`` dependencies of ``conda_env.yaml``, as written (not ``python-dateutil`` and the like)."""
    dependencies = YAML(typ="safe", pure=True).load(ENV_FILE.read_text(encoding="utf-8"))["dependencies"]
    return [d for d in dependencies if isinstance(d, str) and re.match(r"python\b(?!-)", d)]


# --- the other places agree with [tool.eq1_pulse.ci] ----------------------------------------------------------------


def test_requires_python_is_the_minimum(versions: PythonVersions, pyproject: dict[str, Any]) -> None:
    requires_python = pyproject["project"]["requires-python"]
    assert requires_python == f">={versions.minimum}", (
        f"{PYPROJECT}: [project] requires-python is {requires_python!r}; make it '>={versions.minimum}', "
        f"the minimum of {TABLE} python-versions"
    )


def test_classifiers_list_the_required_versions(versions: PythonVersions, pyproject: dict[str, Any]) -> None:
    listed = [
        c.removeprefix(CLASSIFIER_PREFIX)
        for c in pyproject["project"]["classifiers"]
        if re.fullmatch(re.escape(CLASSIFIER_PREFIX) + r"3\.\d+", c)
    ]
    assert listed == list(versions.required), (
        f"{PYPROJECT}: the '{CLASSIFIER_PREFIX}3.x' classifiers list {listed}; "
        f"list {list(versions.required)} ({TABLE} python-versions), in that order"
    )


def test_type_checkers_target_the_minimum(versions: PythonVersions, pyproject: dict[str, Any]) -> None:
    targets = {
        "[tool.mypy] python_version": pyproject["tool"]["mypy"].get("python_version"),
        "[tool.pyright] pythonVersion": pyproject["tool"]["pyright"].get("pythonVersion"),
    }
    wrong = {setting: target for setting, target in targets.items() if target != versions.minimum}
    assert not wrong, f"{PYPROJECT}: set {', '.join(wrong)} to {versions.minimum!r}, got {wrong}"


def test_conda_env_has_one_python_dependency_admitting_default_python(versions: PythonVersions) -> None:
    """The setup scripts build ``eq1_pulse-dev`` from the file as it is, so its own spec must give default-python."""
    python_specs = _python_dependencies()
    assert len(python_specs) == 1, (
        f"{ENV_FILE}: the dependencies list {python_specs} for Python; list exactly one. "
        f"CI replaces it with python=X.Y, one env per version of {TABLE}"
    )
    spec = python_specs[0].removeprefix("python").strip()
    assert not spec or versions.default in SpecifierSet(spec), (
        f"{ENV_FILE}: {python_specs[0]!r} excludes Python {versions.default}, default-python of {TABLE}; "
        "the setup scripts build eq1_pulse-dev with it"
    )


def test_conda_env_file_is_ascii() -> None:
    assert ENV_FILE.read_bytes().isascii(), (
        f"{ENV_FILE}: keep this file ASCII. Printed by `render-env` without --output, the rendered text crosses "
        "console pipes whose encoding differs per platform: on Windows, Python writes its stdout in the ANSI code "
        "page while PowerShell captures it in the OEM one, so non-ASCII text would not survive intact."
    )


# --- python_versions.load() validates the table ---------------------------------------------------------------------


def _write_table(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "pyproject.toml"
    path.write_text(f"{TABLE}\n{body}\n", encoding="utf-8")
    return path


def test_load_reads_the_table(tmp_path: Path) -> None:
    path = _write_table(
        tmp_path,
        'python-versions = ["3.12", "3.13"]\nexperimental-python-versions = ["3.14"]\ndefault-python = "3.13"\n'
        '[tool.eq1_pulse.ci.requires-python-allowlist]\nsome-dist = "works anyway"',
    )
    versions = load(path)
    assert versions == PythonVersions(("3.12", "3.13"), ("3.14",), "3.13", {"some-dist": "works anyway"})
    assert versions.minimum == "3.12"
    assert versions.all == ("3.12", "3.13", "3.14")


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ('experimental-python-versions = []\ndefault-python = "3.12"', "python-versions must be a list"),
        ('python-versions = []\nexperimental-python-versions = []\ndefault-python = "3.12"', "must not be empty"),
        ('python-versions = ["3.12", "3.10"]\nexperimental-python-versions = []\ndefault-python = "3.12"', "sorted"),
        ('python-versions = ["3.12", "3.12"]\nexperimental-python-versions = []\ndefault-python = "3.12"', "sorted"),
        ('python-versions = ["3.12", "3.13.1"]\nexperimental-python-versions = []\ndefault-python = "3.12"', "like"),
        ('python-versions = ["3.12"]\nexperimental-python-versions = []\ndefault-python = "3.11"', "default-python"),
        ('python-versions = ["3.12"]\nexperimental-python-versions = ["3.12"]\ndefault-python = "3.12"', "both"),
        ('python-versions = ["3.13"]\nexperimental-python-versions = ["3.12"]\ndefault-python = "3.13"', "newer"),
        ('python-versions = ["3.12"]\nexperimental-python-versions = []\ndefault-python = "3.12"\n'
         '[tool.eq1_pulse.ci.requires-python-allowlist]\nsome-dist = ""', "non-empty reason"),
    ],
)  # fmt: skip
def test_load_rejects_an_inconsistent_table(tmp_path: Path, body: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        load(_write_table(tmp_path, body))


def test_load_sorts_versions_numerically(tmp_path: Path) -> None:
    path = _write_table(
        tmp_path, 'python-versions = ["3.9", "3.10"]\nexperimental-python-versions = []\ndefault-python = "3.9"'
    )
    assert load(path).required == ("3.9", "3.10")


def test_load_needs_the_table(tmp_path: Path) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text("[project]\nname = 'x'\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"has no \[tool\.eq1_pulse\.ci\] table"):
        load(path)


# --- render_env_file(): the one python=X.Y substitution -------------------------------------------------------------


def test_render_env_file_replaces_the_versioned_python_of_conda_env_yaml() -> None:
    text = ENV_FILE.read_text(encoding="utf-8")
    (spec,) = _python_dependencies()
    rendered = render_env_file(text, "3.13")
    python_lines = [line.strip() for line in rendered.splitlines() if line.strip().startswith("- python")]
    assert python_lines == ["- python=3.13"]
    assert rendered == text.replace(f"- {spec}\n", "- python=3.13\n")  # nothing else changes


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("dependencies:\n  - python>=3.12,<3.13\n  - uv\n", "dependencies:\n  - python=3.13\n  - uv\n"),
        ("dependencies:\n  - python>=3.10\n  - uv\n", "dependencies:\n  - python=3.13\n  - uv\n"),
        ("dependencies:\n  - python-dateutil\n  - python\n", "dependencies:\n  - python-dateutil\n  - python=3.13\n"),
    ],
)
def test_render_env_file_replaces_only_the_python_dependency(text: str, expected: str) -> None:
    assert render_env_file(text, "3.13") == expected


@pytest.mark.parametrize("text", ["dependencies:\n  - uv\n", "dependencies:\n  - python>=3.12\n  - python<3.14\n"])
def test_render_env_file_needs_exactly_one_python_dependency(text: str) -> None:
    with pytest.raises(ValueError, match="expected one python dependency"):
        render_env_file(text, "3.13")


# --- the command line -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("which", ["default", "minimum", "required", "experimental", "all"])
def test_main_prints_the_versions(versions: PythonVersions, which: str, capsys: pytest.CaptureFixture[str]) -> None:
    expected = getattr(versions, which)
    expected_lines = [expected] if isinstance(expected, str) else list(expected)

    assert main([which]) == 0
    assert capsys.readouterr().out.splitlines() == expected_lines

    assert main([which, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == (expected if isinstance(expected, str) else list(expected))


def test_main_render_env_prints_the_rendered_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["render-env", "3.13"]) == 0
    assert capsys.readouterr().out == render_env_file(ENV_FILE.read_text(encoding="utf-8"), "3.13")


def test_main_render_env_writes_the_rendered_file_to_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "with space" / "conda_env.yaml"
    output.parent.mkdir()
    assert main(["render-env", "3.13", "--output", str(output)]) == 0
    assert capsys.readouterr().out == ""
    # The bytes, not read_text(): no BOM, and LF line endings on Windows too.
    expected = render_env_file(ENV_FILE.read_text(encoding="utf-8"), "3.13")
    assert output.read_bytes() == expected.encode("utf-8")


def test_main_render_env_reports_an_unwritable_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "missing" / "conda_env.yaml"
    assert main(["render-env", "3.13", "--output", str(output)]) == 1
    assert repr(str(output)) in capsys.readouterr().err  # the OSError message, which quotes the path


def test_main_render_env_needs_a_major_minor_version() -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["render-env", "3.13.1"])
    assert exit_info.value.code == 2


def test_main_render_env_needs_a_python_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / "conda_env.yaml"
    env_file.write_text("dependencies:\n  - uv\n", encoding="utf-8")
    monkeypatch.setattr("python_versions.ENV_FILE", env_file)  # main() reads ENV_FILE at call time
    assert main(["render-env", "3.13"]) == 1
    assert "expected one python dependency" in capsys.readouterr().err
