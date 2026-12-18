"""The Python versions eq1_pulse supports, read from ``[tool.eq1_pulse.ci]`` in ``pyproject.toml``.

That table is the single source of truth for the supported versions. This module uses only the standard library, so
it runs on any Python >= 3.11, including conda's base environment before an eq1_pulse environment exists.

CI and ``ci/run.py`` ask it for the versions, and for the conda env file of one version:

.. code-block:: bash

    python ci/python_versions.py default           # 3.12
    python ci/python_versions.py required          # 3.12 3.13, one per line
    python ci/python_versions.py all --json        # ["3.12", "3.13"], e.g. for a CI matrix
    python ci/python_versions.py render-env 3.13   # conda_env.yaml with python=3.13, on stdout
    python ci/python_versions.py render-env 3.13 --output env.yaml   # the same, written to env.yaml

``render-env`` renders the conda env file: the one copy of the ``python=X.Y`` substitution
(:func:`render_env_file`), which :mod:`run` imports. ``conda_env.yaml`` itself keeps the versioned ``python``
dependency that the setup scripts build ``eq1_pulse-dev`` with; ``tests/ci/test_python_versions.py`` checks that it
admits ``default-python``. ``--output`` writes the file instead of printing it, so that it never goes through
``conda run``'s stdout: before conda 26.1, that added a newline to whatever the command printed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib  # Python >= 3.11
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
TABLE = "[tool.eq1_pulse.ci]"

ENV_FILE = REPO_ROOT / "setup" / "conda_envs" / "conda_env.yaml"
"""The conda env file the envs are built from. Its one ``python`` dependency keeps the version specification the
setup scripts use; :func:`render_env_file` swaps it for ``python=X.Y``."""

VERSION_RE = re.compile(r"3\.\d+")
"""A ``major.minor`` Python version, e.g. ``3.13``; use it with :meth:`re.Pattern.fullmatch`."""


def version_tuple(version: str) -> tuple[int, int]:
    """Convert a ``"3.13"`` version string into ``(3, 13)``.

    :param version: a ``major.minor`` version
    :return: the version as a tuple of integers
    """
    major, minor = version.split(".")
    return int(major), int(minor)


@dataclass(frozen=True)
class PythonVersions:
    """The supported Python versions, as configured in :data:`TABLE`."""

    required: tuple[str, ...]
    """Tested, and required to pass; the first one is the minimum."""
    experimental: tuple[str, ...]
    """Tested, but their failures don't block merges."""
    default: str
    """The version CI's once tasks run on, and the one ``conda_env.yaml``'s own ``python`` gives ``eq1_pulse-dev``."""
    requires_python_allowlist: dict[str, str]
    """Distributions whose ``Requires-Python`` may exclude the running interpreter, mapped to the reason."""

    @property
    def minimum(self) -> str:
        """The oldest supported version."""
        return self.required[0]

    @property
    def all(self) -> tuple[str, ...]:
        """The required and experimental versions, in that order."""
        return self.required + self.experimental


def _versions(table: dict[str, Any], key: str, *, allow_empty: bool) -> tuple[str, ...]:
    value = table.get(key)
    if not isinstance(value, list) or not all(isinstance(v, str) and VERSION_RE.fullmatch(v) for v in value):
        raise ValueError(f"{TABLE} {key} must be a list of versions like '3.13', got {value!r}")
    if not value and not allow_empty:
        raise ValueError(f"{TABLE} {key} must not be empty")
    if [version_tuple(v) for v in value] != sorted({version_tuple(v) for v in value}):
        raise ValueError(f"{TABLE} {key} must be sorted, oldest first, without duplicates: {value!r}")
    return tuple(value)


def load(pyproject: Path = PYPROJECT) -> PythonVersions:
    """Read and validate :data:`TABLE` from ``pyproject.toml``.

    :param pyproject: the ``pyproject.toml`` file to read
    :return: the configured versions
    :raises ValueError: if the table is missing or inconsistent
    """
    with pyproject.open("rb") as f:
        table = tomllib.load(f).get("tool", {}).get("eq1_pulse", {}).get("ci")
    if not isinstance(table, dict):
        raise ValueError(f"{pyproject} has no {TABLE} table")

    required = _versions(table, "python-versions", allow_empty=False)
    experimental = _versions(table, "experimental-python-versions", allow_empty=True)
    if set(required) & set(experimental):
        raise ValueError(f"{TABLE} lists {sorted(set(required) & set(experimental))} as both required and experimental")
    if experimental and version_tuple(experimental[0]) <= version_tuple(required[-1]):
        raise ValueError(f"{TABLE} experimental-python-versions must be newer than every required one")

    default = table.get("default-python")
    if default not in required:
        raise ValueError(f"{TABLE} default-python must be one of python-versions {list(required)}, got {default!r}")

    allowlist = table.get("requires-python-allowlist", {})
    if not isinstance(allowlist, dict) or not all(
        isinstance(reason, str) and reason.strip() for reason in allowlist.values()
    ):
        raise ValueError(f"{TABLE} requires-python-allowlist must map each distribution name to a non-empty reason")

    return PythonVersions(required, experimental, default, dict(allowlist))


PYTHON_SPEC_RE = re.compile(r"^(\s*-\s*)python([<>=!~ ].*)?$", re.MULTILINE)
"""One ``- python`` dependency line of ``conda_env.yaml``, with or without a version specification."""


def render_env_file(text: str, version: str) -> str:
    """Pin the ``python`` dependency of ``conda_env.yaml``'s text to ``python=X.Y``, whatever its specification.

    The one copy of this substitution: :mod:`run` imports this function, and the ``render-env`` command calls it.

    :param text: the env file's text
    :param version: the ``X.Y`` Python version
    :return: the text with the ``python`` dependency replaced by ``python=X.Y``
    :raises ValueError: when the text does not have exactly one ``python`` dependency
    """
    rendered, count = PYTHON_SPEC_RE.subn(lambda m: f"{m[1]}python={version}", text)
    if count != 1:
        raise ValueError(f"expected one python dependency in {ENV_FILE.name}, found {count}")
    return rendered


def _version_arg(value: str) -> str:
    """Argparse type accepting only a ``major.minor`` version; anything else is an argparse error (exit 2)."""
    if not VERSION_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"a version like 3.13 is required, got {value!r}")
    return value


_VERSION_COMMANDS = {
    "default": "default-python, the version CI's once tasks run on",
    "minimum": "the oldest required version",
    "required": "the required versions",
    "experimental": "the experimental versions",
    "all": "the required and experimental versions",
}
"""The commands printing :class:`PythonVersions` attributes of the same names, with their help."""


def main(argv: list[str] | None = None) -> int:
    """Print the requested versions (one per line or as JSON), or render the env file to stdout or ``--output``."""
    parser = argparse.ArgumentParser(
        description=f"Print the Python versions from {TABLE} in pyproject.toml, or the conda env file for one."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    version_command = argparse.ArgumentParser(add_help=False)  # the parent shared by the version commands
    version_command.add_argument(
        "--json", action="store_true", help="print a JSON list (a JSON string for one version)"
    )
    for which, help_text in _VERSION_COMMANDS.items():
        subparsers.add_parser(which, parents=[version_command], help=f"print {help_text}")
    render_env = subparsers.add_parser(
        "render-env", help="print conda_env.yaml with python=X.Y in place of its python, on stdout or to --output"
    )
    render_env.add_argument("version", type=_version_arg, help="the X.Y Python version to fill in")
    render_env.add_argument("-o", "--output", type=Path, help="write the rendered file here instead of on stdout")
    args = parser.parse_args(argv)

    if args.command == "render-env":
        # ENV_FILE is read here, at call time, not through a default: callers may point it elsewhere.
        try:
            text = render_env_file(ENV_FILE.read_text(encoding="utf-8"), args.version)
            if args.output is not None:
                # newline="": the rendered text exactly, with LF line endings on Windows too
                args.output.write_text(text, encoding="utf-8", newline="")
        except (OSError, ValueError) as error:
            print(error, file=sys.stderr)
            return 1
        if args.output is None:
            sys.stdout.write(text)  # the rendered file byte for byte, without an added newline
        return 0

    versions = load()
    selected: str | tuple[str, ...] = getattr(versions, args.command)
    if args.json:
        print(json.dumps(selected if isinstance(selected, str) else list(selected)))
    else:  # one per line; nothing at all for an empty list
        for version in [selected] if isinstance(selected, str) else selected:
            print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
