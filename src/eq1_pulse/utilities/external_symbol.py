"""A reference implementation of reading an external symbol's name, given as an example.

It is not part of the format: the exact meaning of an external symbol is implementation-defined, and
whatever submits a program may read the string differently. Nothing in ``models/`` or ``builder/``
calls this module.
"""

from __future__ import annotations

from ..models.identifier_str import str_is_external_symbol

__all__ = ("split_external_symbol",)


def split_external_symbol(symbol: str, /) -> list[str | int]:
    """Split an external symbol into its keys, as one example of reading it.

    Each dot-separated segment gives a :obj:`str` key, also where it is a number, and each bracketed
    index gives an :obj:`int`. This is an example, not part of the format.

    .. code-block:: python

        split_external_symbol("qubits.0.levels[1]")  # ["qubits", "0", "levels", 1]

    :param symbol: An external symbol name.

    :return: The keys, outermost first.

    :raises ValueError: If ``symbol`` is not a valid external symbol.
    """
    keys: list[str | int] = []
    for segment in str_is_external_symbol(symbol).split("."):
        name, bracket, index = segment.partition("[")
        keys.append(name)
        if bracket:
            keys.append(int(index.removesuffix("]")))
    return keys
