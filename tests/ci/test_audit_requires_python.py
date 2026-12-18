"""The ``Requires-Python`` audit: its logic, and the audit of the environment the tests run in."""

from email.message import Message
from importlib.metadata import Distribution, distributions
from typing import cast

import pytest
from audit_requires_python import Finding, audit, main, release_version
from python_versions import load


class _FakeDist:
    def __init__(self, name: str, version: str, requires_python: str | None) -> None:
        self.metadata = Message()
        self.metadata["Name"] = name
        if requires_python is not None:
            self.metadata["Requires-Python"] = requires_python
        self.version = version


def _audit(*dists: _FakeDist, python: str = "3.13.1", allowlist: dict[str, str] | None = None) -> list[Finding]:
    return audit(cast(list[Distribution], list(dists)), python, allowlist)


def test_the_test_environment_passes_the_audit() -> None:
    findings = audit(distributions(), release_version(), load().requires_python_allowlist)
    violations = [str(f) for f in findings if f.is_violation]
    assert not violations, "\n".join(violations)


def test_compatible_and_undeclared_distributions_pass() -> None:
    assert _audit(_FakeDist("a", "1", ">=3.10"), _FakeDist("b", "1", None), _FakeDist("c", "1", "<3.15")) == []


def test_an_upper_bound_below_the_interpreter_is_a_violation() -> None:
    (finding,) = _audit(_FakeDist("capped-dist", "1.2.6", ">=3.9,<3.13"))
    assert finding == Finding("capped-dist", "1.2.6", ">=3.9,<3.13", "excludes Python 3.13.1")
    assert str(finding) == "capped-dist 1.2.6: Requires-Python '>=3.9,<3.13' excludes Python 3.13.1"


def test_a_patch_level_bound_is_checked_against_the_full_version() -> None:
    dist = _FakeDist("x", "1", "!=3.13.1")
    assert len(_audit(dist, python="3.13.1")) == 1
    assert _audit(dist, python="3.13.2") == []


@pytest.mark.parametrize("requires_python", ["3.13", ">=3.6.*"])
def test_an_invalid_specifier_is_a_warning_not_a_violation(requires_python: str) -> None:
    # pip ignores an invalid Requires-Python with a warning, so the audit mustn't fail an install over it.
    (finding,) = _audit(_FakeDist("x", "1", requires_python))
    assert finding.problem == "is not a valid version specifier (pip ignores it)"
    assert finding.invalid
    assert not finding.is_violation


@pytest.mark.parametrize(
    ("requires_python", "excluded"),
    [(">=3.9", False), (">=3.15", False), ("<3.15", True), (">=3.9,<3.15", True), ("<3.16", False)],
)
def test_a_pre_release_interpreter_is_checked_as_its_release(requires_python: str, excluded: bool) -> None:
    # pip checks sys.version_info[:3]. Checking "3.15.0a1" itself would, before packaging 26, put it outside every
    # specifier (">=3.9" included), and after it, outside ">=3.15", which pip accepts.
    findings = _audit(_FakeDist("x", "1", requires_python), python="3.15.0a1")
    assert bool(findings) == excluded
    assert all(f.problem == "excludes Python 3.15.0" for f in findings)


def test_main_checks_the_release_version_as_pip_does(monkeypatch: pytest.MonkeyPatch) -> None:
    # pip checks sys.version_info[:3], so a 3.15.0a1 interpreter counts as 3.15.0.
    monkeypatch.setattr("sys.version_info", (3, 15, 0, "alpha", 1))
    assert release_version() == "3.15.0"


def test_the_allowlist_matches_normalized_names_and_keeps_the_reason() -> None:
    (finding,) = _audit(_FakeDist("Some_Dist", "2", "<3.13"), allowlist={"some-dist": "only its CLI is excluded"})
    assert finding.allowed_because == "only its CLI is excluded"
    assert str(finding).endswith("(allowed: only its CLI is excluded)")


def test_a_distribution_installed_twice_is_reported_once() -> None:
    assert len(_audit(_FakeDist("x", "1", "<3.13"), _FakeDist("X", "1", "<3.13"))) == 1


@pytest.mark.parametrize(
    ("findings", "exit_code", "stdout", "stderr"),
    [
        ([], 0, "requires-python audit: OK on Python", ""),
        ([Finding("x", "1", "<3", "excludes Python 3.13.1", "reason")], 0, "ALLOWED   x 1", ""),
        ([Finding("x", "1", "<3", "excludes Python 3.13.1")], 1, "VIOLATION x 1", "requires-python-allowlist]"),
        ([Finding("x", "1", "3.13", "is not a valid version specifier", invalid=True)], 0, "WARNING   x 1", ""),
    ],
)
def test_main_exits_with_1_on_violations_only(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    findings: list[Finding],
    exit_code: int,
    stdout: str,
    stderr: str,
) -> None:
    monkeypatch.setattr("audit_requires_python.audit", lambda *_: findings)
    assert main() == exit_code
    captured = capsys.readouterr()
    assert stdout in captured.out
    assert stderr in captured.err
