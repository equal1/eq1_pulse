"""The fold check that :class:`~.data_ops.Store` and :class:`~.channel_ops.Trace` share."""

from __future__ import annotations

from enum import StrEnum

__all__ = ("check_fold",)


def check_fold(what: str, key: str, mode: StrEnum | None, fold: list[str]) -> None:
    """Refuse a fold that names an axis twice, a fold without a mode, and a mode without a fold.

    :param what: The operation, for the message: ``"store"`` or ``"trace"``.
    :param key: The result key, for the message.
    :param mode: How the folded loops are folded, or :obj:`None`.
    :param fold: The axis names of the loops to fold.
    :raises ValueError: Naming the key.
    """
    if len(set(fold)) != len(fold):
        raise ValueError(f"{what} {key!r}: 'fold' names an axis twice: {fold}")
    if fold and mode is None:
        raise ValueError(f"{what} {key!r}: 'fold' names {fold}, so 'mode' must say how they are folded")
    if mode is not None and not fold:
        raise ValueError(
            f"{what} {key!r}: 'mode' {mode.value!r} folds the loops 'fold' names, and it names none: "
            "every enclosing loop is an axis, so leave 'mode' out"
        )
