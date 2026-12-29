"""A small helper module to define identifier strings."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator


def str_is_identifier(s: str, /) -> str:
    """Validate that a string is a valid identifier."""
    if not s.isidentifier():
        raise ValueError(f"{s!r} is not a valid identifier")
    return s


type IdentifierStr = Annotated[str, AfterValidator(str_is_identifier)]


def str_is_fully_qualified_identifier(s: str, /) -> str:
    """Validate that a string is a valid fully qualified identifier."""
    parts = s.split(".")
    if not all(part.isidentifier() for part in parts):
        raise ValueError(f"{s!r} is not a valid fully qualified identifier")
    return s


type FullyQualifiedIdentifier = Annotated[str, AfterValidator(str_is_fully_qualified_identifier)]
"""A string that is a valid fully qualified identifier.

Fully qualified identifiers consist of dot-separated parts, each of which is a valid identifier."""


_INTEGER = re.compile(r"[0-9]+")
"""A segment that is a plain number: ASCII digits, as in an index."""

_INDEXED_SEGMENT = re.compile(r"(?P<name>.+?)\[(?P<index>[0-9]+)\]")
"""A single external symbol segment carrying a bracketed index, split into its name and its index."""


def str_is_external_symbol(s: str, /) -> str:
    """Validate that a string is a valid external symbol name.

    The grammar is a dot-separated path whose segments may each carry a bracketed non-negative
    integer index. A segment after the first may also be a plain number::

        external_symbol ::= first ( "." segment )*
        first           ::= identifier ( "[" integer "]" )?
        segment         ::= ( identifier | integer ) ( "[" integer "]" )?

    ``integer`` is ASCII digits. The string is returned exactly as given.
    """
    for position, segment in enumerate(s.split(".")):
        match = _INDEXED_SEGMENT.fullmatch(segment)
        name = match["name"] if match is not None else segment
        if not (name.isidentifier() or (position > 0 and _INTEGER.fullmatch(name))):
            raise ValueError(f"{s!r} is not a valid external symbol")
    return s


type ExternalSymbolStr = Annotated[str, AfterValidator(str_is_external_symbol)]
"""A string that names an external symbol.

External symbols consist of dot-separated segments, each optionally followed by a bracketed integer
index. The first segment is an identifier; a later one is an identifier or a number. Examples are
``q0``, ``q0[1].amp``, ``chip.q0[3].readout.threshold`` and ``qubits.0.f01``.

The exact meaning of the string is implementation-defined."""
