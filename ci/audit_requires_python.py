"""Check every installed distribution's ``Requires-Python`` against the running interpreter.

uv installs a distribution even when the upper bound of its ``Requires-Python`` excludes the target interpreter,
where pip would refuse it. This audit catches such distributions after an install. Run it with the environment's own
Python:

.. code-block:: bash

    python ci/audit_requires_python.py

It checks what pip checks: the interpreter's release version (``sys.version_info[:3]``, so ``3.15.0`` on
``3.15.0a1``). It exits with 1 when a distribution excludes the interpreter and is not in
``[tool.eq1_pulse.ci.requires-python-allowlist]`` of ``pyproject.toml``, which maps each allowed name to its reason.
An invalid ``Requires-Python``, which pip ignores with a warning, is reported as a warning only. Needs ``packaging``,
which every ``eq1_pulse[dev]`` environment has (pytest depends on it).
"""

from __future__ import annotations

import platform
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.metadata import Distribution, distributions

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version
from python_versions import TABLE, load


@dataclass(frozen=True)
class Finding:
    """An installed distribution whose ``Requires-Python`` excludes (or can't be checked against) the interpreter."""

    name: str
    version: str
    requires_python: str
    problem: str
    allowed_because: str | None = None
    """The allowlist's reason, or :obj:`None` when the finding isn't allowlisted."""
    invalid: bool = False
    """The ``Requires-Python`` doesn't parse. pip ignores it with a warning, so this is never a violation."""

    @property
    def is_violation(self) -> bool:
        """Whether the finding fails the audit: it excludes the interpreter and isn't allowlisted."""
        return self.allowed_because is None and not self.invalid

    def __str__(self) -> str:
        """Describe the finding on one line, with the allowlist's reason if it has one."""
        line = f"{self.name} {self.version}: Requires-Python {self.requires_python!r} {self.problem}"
        return f"{line} (allowed: {self.allowed_because})" if self.allowed_because else line


def audit(
    dists: Iterable[Distribution], python_version: str, allowlist: Mapping[str, str] | None = None
) -> list[Finding]:
    """Find the distributions whose ``Requires-Python`` excludes ``python_version``.

    :param dists: the installed distributions, e.g. from :func:`importlib.metadata.distributions`
    :param python_version: the interpreter version, e.g. ``"3.13.1"``. Only its release part is checked, as pip
        does: ``"3.15.0a1"`` is checked as ``"3.15.0"``.
    :param allowlist: distribution names mapped to the reason they may violate their ``Requires-Python``
    :return: the findings, sorted by name; those in ``allowlist`` carry its reason
    """
    allowed = {canonicalize_name(name): reason for name, reason in (allowlist or {}).items()}
    python_version = Version(python_version).base_version
    findings: dict[str, Finding] = {}
    for dist in dists:
        name = dist.metadata["Name"]
        requires_python = dist.metadata.get("Requires-Python")
        if not name or not requires_python:
            continue
        try:
            if python_version in SpecifierSet(requires_python):
                continue
            problem, invalid = f"excludes Python {python_version}", False
        except InvalidSpecifier:
            problem, invalid = "is not a valid version specifier (pip ignores it)", True
        key = canonicalize_name(name)
        findings[key] = Finding(name, dist.version, requires_python, problem, allowed.get(key), invalid)
    return sorted(findings.values(), key=lambda f: canonicalize_name(f.name))


def release_version() -> str:
    """The version pip checks a ``Requires-Python`` against: ``sys.version_info[:3]``, without a pre-release tag."""
    return ".".join(map(str, sys.version_info[:3]))


def main() -> int:
    """Audit the running environment and report; exit with 1 on violations."""
    python_version = release_version()
    allowlist = load().requires_python_allowlist
    findings = audit(distributions(), python_version, allowlist)
    violations = [f for f in findings if f.is_violation]

    for finding in findings:
        label = "ALLOWED   " if finding.allowed_because else "WARNING   " if finding.invalid else "VIOLATION "
        print(label + str(finding))
    unused = sorted(set(map(canonicalize_name, allowlist)) - {canonicalize_name(f.name) for f in findings})
    if unused:
        # Not an error: an entry may only be needed on another Python version.
        print(f"note: no finding on Python {python_version} for allowlisted {', '.join(unused)}")
    if violations:
        print(
            f"{len(violations)} installed distribution(s) declare a Requires-Python that excludes Python "
            f"{python_version} ({platform.python_version()}, {sys.executable}). Install a compatible release, or add "
            f"the distribution to {TABLE[:-1]}.requires-python-allowlist] in pyproject.toml with the reason it works "
            "anyway.",
            file=sys.stderr,
        )
        return 1
    print(f"requires-python audit: OK on Python {python_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
