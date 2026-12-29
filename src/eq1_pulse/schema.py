"""The published schemas of eq1_pulse's JSON program format, and the command that writes them.

Two files, generated from the models and committed under ``schema/`` so that tools can pin them by
commit:

``eq1_pulse.schema.json``
    A JSON Schema (draft 2020-12) whose root is the :class:`~eq1_pulse.models.PulseProgram`, with the
    format version in its ``$id``. ``$defs/ProgramArguments`` is what a program is invoked with.

``eq1_pulse.openapi.json``
    OpenAPI 3.1 with the same definitions under ``components/schemas``, including a named
    ``PulseProgram`` schema for an API to reference.

Both carry the ``x-eq1-*`` field marks (:mod:`~eq1_pulse.models.schema_marks`), and both are
rendered deterministically -- sorted keys, two-space indent, a final newline -- so a regeneration
that changes nothing changes no byte. A test regenerates them and fails if the committed files are
stale.

.. code-block:: bash

    python -m eq1_pulse.schema            # write schema/ in the current directory
    python -m eq1_pulse.schema --check    # exit 1 if the files there are stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Final

from pydantic import TypeAdapter

from .models.arguments import ProgramArguments
from .models.pulse_program import FORMAT_VERSION, PulseProgram

__all__ = (
    "JSON_SCHEMA_FILE",
    "OPENAPI_FILE",
    "main",
    "openapi_schema",
    "program_json_schema",
    "render",
    "schema_files",
)

JSON_SCHEMA_FILE: Final = "eq1_pulse.schema.json"
OPENAPI_FILE: Final = "eq1_pulse.openapi.json"

_SCHEMA_ID: Final = f"urn:eq1-pulse:document:{FORMAT_VERSION}"
_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"


def program_json_schema() -> dict[str, Any]:
    """Return the JSON Schema whose root is the program object.

    ``ProgramArguments``, the program's invocation contract, is one of its definitions: nothing in a
    program refers to it.

    :return: The schema, with ``$schema`` and ``$id`` set.
    :raises ValueError: If a program and its arguments define one name differently.
    """
    schema = TypeAdapter(PulseProgram).json_schema(mode="validation")
    arguments = TypeAdapter(ProgramArguments).json_schema(mode="validation")
    definitions = schema["$defs"]
    for name, definition in {**arguments.pop("$defs", {}), ProgramArguments.__name__: arguments}.items():
        if definitions.setdefault(name, definition) != definition:
            raise ValueError(f"the program and its arguments define {name!r} differently")
    return {"$schema": _DIALECT, "$id": _SCHEMA_ID, **schema}


def openapi_schema() -> dict[str, Any]:
    """Return the OpenAPI 3.1 document holding the same definitions, ``PulseProgram`` among them.

    Its ``info.version`` is the format version, not the package version, so the file changes only
    when the format does.

    :return: The OpenAPI document.
    """
    from .utilities.openapi_generator import generate_openapi_schema

    return generate_openapi_schema(title="eq1_pulse JSON program format", version=FORMAT_VERSION)


def render(schema: dict[str, Any]) -> str:
    """Render *schema* as the committed files are written: sorted keys, two-space indent, final newline.

    :param schema: A schema document.
    :return: Its text.
    """
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def schema_files() -> dict[str, str]:
    """Return the published files, by name, as they should read.

    :return: ``{file name: text}``.
    """
    return {JSON_SCHEMA_FILE: render(program_json_schema()), OPENAPI_FILE: render(openapi_schema())}


def main(argv: list[str] | None = None) -> int:
    """Write the schema files, or check that they are current.

    :param argv: Command-line arguments, or :obj:`None` for :data:`sys.argv`.
    :return: The exit status: 1 if ``--check`` found a stale or missing file, else 0.
    """
    parser = argparse.ArgumentParser(prog="python -m eq1_pulse.schema", description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=Path("schema"), help="directory of the files (default: schema)")
    parser.add_argument("--check", action="store_true", help="don't write; exit 1 if a file is stale or missing")
    args = parser.parse_args(argv)

    stale = []
    for name, text in schema_files().items():
        path = args.out / name
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == text:
            continue
        if args.check:
            stale.append(str(path))
        else:
            args.out.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path}")

    if stale:
        print("stale: " + ", ".join(stale) + "; run python -m eq1_pulse.schema", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
