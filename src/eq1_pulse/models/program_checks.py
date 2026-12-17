"""Checks on a whole program that no single operation can make, run by :class:`~.document.Document`.

- **Leaving a loop.** A ``break`` or ``continue`` acts on the innermost enclosing ``for``,
  ``repeat`` or ``while``. One outside every loop is refused, and so is one whose innermost loop is
  an ``unrolled``: that is a loop the builder unrolled, left with Python's own ``break``.
- **A while's bound.** A ``while``'s ``max_passes`` is known before the run: it reads only
  literals, parameters and external constants, like the condition of a branch fixed before the run.
- **Complex values.** Expression types follow the declarations: a value is complex when it reads a
  complex variable, parameter, external constant or sweep (an item of one, or a loop variable
  iterating one), or a complex literal, and ``real``, ``imag`` and ``abs`` make it real again. An
  ordering comparison (``<``, ``<=``, ``>``, ``>=``), ``min`` or ``max`` on a complex value is
  refused, and so is a complex value used as a condition or in a boolean connective. Expressions
  are checked wherever they sit, an external pulse's ``params`` included.
- **A switch's value** is an integer: one known to be a boolean, a float or complex is refused.
- **Discriminating a combination.** A ``discriminate`` source is a record or a linear combination
  of records: sums and differences of terms, each a variable times (or divided by) a coefficient
  that reads no variable.

Scoping is not reconstructed: declarations are collected in program order, as
:mod:`~.results` does.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, RootModel

from .basic_types import ComplexVoltage
from .control_flow import Break, Continue
from .data_ops import Discriminate, ExternalDecl, ParameterDecl, VariableDecl
from .expressions import (
    BinaryExpr,
    CallExpr,
    CompareExpr,
    ExprBase,
    IndexExpr,
    LenExpr,
    LiteralExpr,
    LogicalExpr,
    NotExpr,
    SweepExpr,
    SymbolExpr,
    UnaryExpr,
)
from .reference_types import ExternalRef, VariableRef
from .sequence import Conditional, Iteration, OpSequence, Repetition, Strict, Switch, Unrolled, While
from .sweeps import SweepDecl, SweepGroup

__all__ = ("check_control_flow", "check_types", "leaves_early")

type _Kind = Literal["bool", "real", "complex"] | None
"""An expression's type, as far as these checks need it; :obj:`None` when it is not known."""

_ORDERING = frozenset({"<", "<=", ">", ">="})


def leaves_early(body: OpSequence) -> bool:
    """Whether a ``break`` or ``continue`` in *body* acts on the loop *body* belongs to.

    :param body: A loop's body.
    :return: :obj:`True` if one does; one inside a nested loop acts on that loop instead.
    """
    for item in body.items:
        if isinstance(item, Break | Continue):
            return True
        if isinstance(item, OpSequence) and leaves_early(item):
            return True
        if isinstance(item, Conditional) and (
            leaves_early(item.body) or (item.else_ is not None and leaves_early(item.else_))
        ):
            return True
        if isinstance(item, Strict) and leaves_early(item.body):
            return True
        if isinstance(item, Switch) and any(leaves_early(each) for each in item.bodies()):
            return True
    return False


def check_control_flow(body: OpSequence) -> None:
    """Refuse a ``break`` or ``continue`` outside a loop, or directly inside an ``unrolled``.

    :param body: The program.
    :raises ValueError: Naming the operation and where it stands.
    """
    _check_exits(body, None)


def _check_exits(sequence: OpSequence, innermost: Literal["loop", "unrolled"] | None) -> None:
    for item in sequence.items:
        if isinstance(item, Break | Continue):
            if innermost is None:
                raise ValueError(f"{item.op_type!r} is outside every loop: it leaves a for, repeat or while loop")
            if innermost == "unrolled":
                raise ValueError(
                    f"{item.op_type!r} is directly inside an unrolled loop, which the builder unrolled: "
                    "use Python's own break or continue there, or put it inside a for, repeat or while"
                )
        elif isinstance(item, OpSequence):
            _check_exits(item, innermost)
        elif isinstance(item, Repetition | Iteration | While):
            _check_exits(item.body, "loop")
        elif isinstance(item, Unrolled):
            for each in item.bodies:
                _check_exits(each, "unrolled")
        elif isinstance(item, Conditional):
            _check_exits(item.body, innermost)
            if item.else_ is not None:
                _check_exits(item.else_, innermost)
        elif isinstance(item, Strict):
            _check_exits(item.body, innermost)
        elif isinstance(item, Switch):
            for each in item.bodies():
                _check_exits(each, innermost)


class _Types:
    """The declared types of the program's symbols, collected in program order."""

    def __init__(self) -> None:
        self.symbols: dict[str, _Kind] = {}
        self.externals: dict[str, _Kind] = {}
        self.sweeps: dict[str, _Kind] = {}
        self.variables: set[str] = set()
        self.dtypes: dict[str, str] = {}

    def collect(self, value: Any) -> None:
        if isinstance(value, VariableDecl | ParameterDecl):
            self.symbols[value.name] = _dtype_kind(value.dtype)
            self.dtypes[value.name] = value.dtype
            if isinstance(value, VariableDecl):
                self.variables.add(value.name)
        elif isinstance(value, ExternalDecl):
            self.externals[str(value.name)] = _dtype_kind(value.dtype)
        elif isinstance(value, SweepDecl):
            self.sweeps[value.name] = _dtype_kind(value.dtype)
        elif isinstance(value, SweepGroup):
            for spec in value.sweeps:
                self.sweeps[spec.name] = _dtype_kind(spec.dtype)
        elif isinstance(value, Iteration):
            refs = value.var if isinstance(value.var, list) else [value.var]
            iterables = value.items if isinstance(value.items, list) else [value.items]
            for ref, iterable in zip(refs, iterables, strict=False):
                # An item of a sweep has the sweep's type; ranges, linspaces and indices are real.
                kind = self.kind(iterable) if isinstance(iterable, ExprBase) else "real"
                self.symbols.setdefault(ref.var, kind)
                self.variables.add(ref.var)
        elif isinstance(value, Repetition) and value.var is not None:
            self.symbols.setdefault(value.var.var, "real")
            self.variables.add(value.var.var)

    def kind(self, node: Any) -> _Kind:
        """The type of *node*, an expression or a symbol reference, after checking its operands."""
        if isinstance(node, bool):
            return "bool"
        if isinstance(node, VariableRef):
            return self.symbols.get(node.var)
        if isinstance(node, ExternalRef):
            return self.externals.get(node.ext)
        if isinstance(node, SymbolExpr):
            return self.kind(node.symbol)
        if isinstance(node, LiteralExpr):
            return _value_kind(node.value)
        if isinstance(node, IndexExpr):
            for index in node.indices:
                self.kind(index)
            return self.kind(node.operand)
        if isinstance(node, SweepExpr):
            return self.sweeps.get(node.sweep)
        if isinstance(node, LenExpr):
            self.kind(node.operand)
            return "real"
        if isinstance(node, UnaryExpr):
            return self.kind(node.rhs)
        if isinstance(node, BinaryExpr):
            operands = {self.kind(node.lhs), self.kind(node.rhs)}
            return "complex" if "complex" in operands else None if None in operands else "real"
        if isinstance(node, CompareExpr):
            sides = (self.kind(node.lhs), self.kind(node.rhs))
            if node.compare_op in _ORDERING and "complex" in sides:
                raise ValueError(
                    f"{node.compare_op!r} compares a complex value, which has no order: "
                    "compare its real or imag part, or its abs"
                )
            return "bool"
        if isinstance(node, NotExpr):
            self.condition(node.rhs, "'not'")
            return "bool"
        if isinstance(node, LogicalExpr):
            self.condition(node.lhs, repr(node.logical_op))
            self.condition(node.rhs, repr(node.logical_op))
            return "bool"
        if isinstance(node, CallExpr):
            args: list[_Kind] = [self.kind(arg) for arg in node.args]
            if node.function in ("real", "imag", "abs"):
                return "real"
            if node.function in ("min", "max") and "complex" in args:
                raise ValueError(f"{node.function!r} compares complex values, which have no order")
            if node.function in ("conj", "exp", "sqrt", "log", "sin", "cos", "tan"):
                return args[0]
            return "complex" if "complex" in args else None if None in args else "real"
        return None

    def integer(self, node: Any) -> None:
        """Refuse a switch value whose type is known not to be an integer."""
        kind = self.kind(node)
        if kind in ("bool", "complex"):
            raise ValueError(f"switch: its value is {kind}, not an integer")
        ref = node.symbol if isinstance(node, SymbolExpr) else node
        declared = self.dtypes.get(ref.var) if isinstance(ref, VariableRef) else None
        if declared == "float" or (isinstance(node, LiteralExpr) and isinstance(node.value, float)):
            raise ValueError("switch: its value is a float, not an integer")

    def condition(self, node: Any, where: str) -> None:
        """Refuse a complex value used as a condition."""
        if self.kind(node) == "complex":
            raise ValueError(f"{where}: a complex value is not a condition: compare its real or imag part, or its abs")


_DTYPE_KINDS: dict[str, _Kind] = {"bool": "bool", "int": "real", "float": "real", "complex": "complex"}


def _dtype_kind(dtype: str) -> _Kind:
    return _DTYPE_KINDS.get(dtype)


def _value_kind(value: Any) -> _Kind:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, complex):
        return "complex"
    if isinstance(value, int | float):
        return "real"
    if isinstance(value, ComplexVoltage):
        return "complex"
    return "real"


def _expressions(value: Any) -> Iterator[ExprBase]:
    """Yield the outermost expression nodes anywhere in *value*, operations' bodies excluded."""
    if isinstance(value, ExprBase):
        yield value
    elif isinstance(value, OpSequence):
        return
    elif isinstance(value, RootModel):
        yield from _expressions(value.root)
    elif isinstance(value, BaseModel):
        for item in value.__dict__.values():
            yield from _expressions(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _expressions(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _expressions(item)


def check_types(body: OpSequence) -> None:
    """Check expression types against the declarations; see the module docstring.

    :param body: The program.
    :raises ValueError: At the first value used against its type.
    """
    _check_types(body, _Types())


def _check_types(sequence: OpSequence, types: _Types) -> None:
    for item in sequence.items:
        if isinstance(item, OpSequence):
            _check_types(item, types)
            continue
        types.collect(item)
        for node in _expressions(item):
            types.kind(node)
        if isinstance(item, Conditional | While):
            types.condition(item.cond, item.op_type)
        if isinstance(item, While):
            _check_bound(item, types)
        if isinstance(item, Switch):
            types.integer(item.value)
        if isinstance(item, Discriminate) and isinstance(item.source, ExprBase):
            _check_linear(item.source, types)
        for child in _bodies(item):
            _check_types(child, types)


def _bodies(item: Any) -> Iterator[OpSequence]:
    if isinstance(item, Repetition | Iteration | While | Strict):
        yield item.body
    elif isinstance(item, Conditional):
        yield item.body
        if item.else_ is not None:
            yield item.else_
    elif isinstance(item, Unrolled):
        yield from item.bodies
    elif isinstance(item, Switch):
        yield from item.bodies()


def _reads_variable(node: Any, types: _Types) -> bool:
    if isinstance(node, VariableRef):
        return node.var in types.variables
    if isinstance(node, RootModel):
        return _reads_variable(node.root, types)
    if isinstance(node, BaseModel):
        return any(_reads_variable(item, types) for item in node.__dict__.values())
    if isinstance(node, list | tuple):
        return any(_reads_variable(item, types) for item in node)
    if isinstance(node, dict):
        return any(_reads_variable(item, types) for item in node.values())
    return False


def _check_bound(loop: While, types: _Types) -> None:
    """Refuse a ``while`` whose ``max_passes`` is not known before the run."""
    if loop.max_passes is not None and not _known_before_the_run(loop.max_passes, types):
        raise ValueError(
            f"while {loop.axis!r}: max_passes reads a variable, a loop variable or a sweep; it is known "
            "before the run: a literal, a parameter or an external constant"
        )


def _known_before_the_run(node: Any, types: _Types) -> bool:
    """Whether *node* reads only literals, parameters and external constants: no variable or sweep."""
    if isinstance(node, SweepExpr):
        return False
    if isinstance(node, VariableRef):
        return node.var not in types.variables
    if isinstance(node, RootModel):
        return _known_before_the_run(node.root, types)
    if isinstance(node, BaseModel):
        return all(_known_before_the_run(item, types) for item in node.__dict__.values())
    if isinstance(node, list | tuple):
        return all(_known_before_the_run(item, types) for item in node)
    return True


def _check_linear(source: ExprBase, types: _Types) -> None:
    """Refuse a ``discriminate`` source that is not a linear combination of records."""
    if not _is_linear(source, types):
        raise ValueError(
            "discriminate: the source is a record or a linear combination of records, such as a - b "
            "or 0.5*a + 0.5*b, whose coefficients read no variable"
        )


def _is_linear(node: Any, types: _Types) -> bool:
    """Whether *node* is a sum of terms, each a variable scaled by coefficients that read no variable."""
    if isinstance(node, SymbolExpr):
        return _is_linear(node.symbol, types)
    if isinstance(node, VariableRef):
        return node.var in types.variables
    if isinstance(node, UnaryExpr):
        return _is_linear(node.rhs, types)
    if isinstance(node, BinaryExpr):
        if node.binary_op in ("+", "-"):
            return _is_linear(node.lhs, types) and _is_linear(node.rhs, types)
        if node.binary_op == "*":
            return (_is_linear(node.lhs, types) and not _reads_variable(node.rhs, types)) or (
                _is_linear(node.rhs, types) and not _reads_variable(node.lhs, types)
            )
        if node.binary_op == "/":
            return _is_linear(node.lhs, types) and not _reads_variable(node.rhs, types)
    return False
