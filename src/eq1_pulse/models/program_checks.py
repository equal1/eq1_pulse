"""Checks on a whole program that no single operation can make, run by :class:`~.pulse_program.PulseProgram`.

- **Declarations.** Every variable or parameter read or written, external constant, pulse and sweep
  named is declared: a ``var_decl`` or ``param_decl``, an ``extern_decl``, a ``pulse_decl``, a
  ``sweep_decl`` or ``sweep_group``. A loop binds
  its own variables for its body: a ``repeat``'s counter and a ``for``'s variables, which a
  ``var_decl`` may also declare, to give them a dtype or a unit.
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
- **Where a complex value can't go.** A field that only takes a real value refuses a complex one;
  an amplitude and ``scale_amp`` take either. A variable that is not ``complex`` can't be assigned a
  complex value or iterate complex items.
- **Result types.** A demodulated ``record`` or ``measure`` writes a ``complex`` variable, and a
  ``discriminate`` writes a ``bool`` one.
- **A switch's value** is an integer: one known to be a boolean, a float or complex is refused.
- **Dimensions** (lenient). An expression's dimension follows its quantity literals and the units
  its symbols are declared with (a variable, parameter, external constant or sweep; an item of a
  sweep, or a loop variable iterating one, has the sweep's). ``+``, ``-``, ``%``, a comparison,
  ``min`` and ``max`` are refused only where both operands have known dimensions that differ; a bare
  number has none and combines with anything, and ``*`` and ``/`` are not followed. A value whose
  known dimension differs from its field's (the field's ``x-eq1-dimension`` mark), or from the
  declared unit of the variable an ``assign`` writes, is refused.
- **Discriminating a combination.** A ``discriminate`` source is a record or a linear combination
  of records: sums and differences of terms, each a variable times (or divided by) a coefficient
  that reads no variable.

Declarations are scoped as the builder scopes them: one made inside a nested body -- a
sequence, a loop's body, a branch -- ends with it, and a loop's variable belongs to its body.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, RootModel

from .basic_types import ComplexVoltage, LinSpace, Range, dimension_tag_of, dimension_unit_tag_map
from .channel_ops import DemodIntegration, Measure, Play, Record
from .control_flow import Break, Continue
from .data_ops import Assign, Discriminate, ExternalDecl, ParameterDecl, PulseDecl, VariableDecl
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
from .reference_types import ExternalRef, PulseRef, VariableRef
from .schema_marks import DIMENSION_KEY, accepts_complex, field_marks
from .sequence import Conditional, Iteration, OpSequence, Repetition, Strict, Switch, Unrolled, While
from .sweeps import SweepDecl, SweepGroup

__all__ = ("check_control_flow", "check_declarations", "check_dimensions", "check_types", "leaves_early")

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


@dataclass
class _Declared:
    """The names declared in scope, collected in program order."""

    variables: set[str] = field(default_factory=set)
    """Variables, parameters and, inside a loop, the variables it binds."""
    externals: set[str] = field(default_factory=set)
    pulses: set[str] = field(default_factory=set)
    sweeps: set[str] = field(default_factory=set)

    def scope(self) -> _Declared:
        """A copy for a nested body, whose declarations end with it."""
        return _Declared(set(self.variables), set(self.externals), set(self.pulses), set(self.sweeps))

    def require(self, value: Any) -> None:
        """Refuse a reference anywhere in *value*, operations' bodies excluded, to a name not declared."""
        if isinstance(value, VariableRef):
            if value.var not in self.variables:
                raise ValueError(f"variable {value.var!r} is not declared: declare it with var_decl or param_decl")
        elif isinstance(value, ExternalRef):
            if value.ext not in self.externals:
                raise ValueError(f"external constant {value.ext!r} is not declared: declare it with extern_decl")
        elif isinstance(value, PulseRef):
            if value.pulse_name not in self.pulses:
                raise ValueError(f"pulse {value.pulse_name!r} is not declared: declare it with pulse_decl")
        elif isinstance(value, SweepExpr):
            if value.sweep not in self.sweeps:
                raise ValueError(f"sweep {value.sweep!r} is not declared: declare it with sweep_decl")
        elif isinstance(value, OpSequence):
            return
        elif isinstance(value, RootModel):
            self.require(value.root)
        elif isinstance(value, BaseModel):
            for item in value.__dict__.values():
                self.require(item)
        elif isinstance(value, list | tuple):
            for item in value:
                self.require(item)
        elif isinstance(value, dict):
            for item in value.values():
                self.require(item)


def check_declarations(body: OpSequence) -> None:
    """Refuse a reference to a variable, external constant, pulse or sweep not declared where it is used.

    :param body: The program.
    :raises ValueError: At the first undeclared name.
    """
    _check_declarations(body, _Declared())


def _check_declarations(sequence: OpSequence, declared: _Declared) -> None:
    for item in sequence.items:
        if isinstance(item, OpSequence):
            _check_declarations(item, declared.scope())
            continue
        if isinstance(item, VariableDecl | ParameterDecl):
            declared.variables.add(item.name)
        elif isinstance(item, ExternalDecl):
            declared.externals.add(str(item.name))
        elif isinstance(item, SweepDecl):
            declared.sweeps.add(item.name)
        elif isinstance(item, SweepGroup):
            declared.sweeps.update(spec.name for spec in item.sweeps)
        elif isinstance(item, Repetition):
            declared.require(item.count)
        elif isinstance(item, Iteration):
            declared.require(item.items)
        else:
            declared.require(item)
            if isinstance(item, PulseDecl):
                declared.pulses.add(item.name)
        for child in _bodies(item):
            inner = declared.scope()
            if isinstance(item, Repetition | Iteration) and item.var is not None:
                inner.variables.update(ref.var for ref in (item.var if isinstance(item.var, list) else [item.var]))
            _check_declarations(child, inner)


class _Types:
    """The declared types of the symbols in scope, collected in program order.

    Each nested body -- a sequence, a loop's body, a branch -- checks with its own :meth:`scope`, so
    a declaration inside it, or a loop variable it binds, ends with it, and a name it shadows is the
    outer one again afterwards.
    """

    def __init__(self) -> None:
        self.symbols: dict[str, _Kind] = {}
        self.externals: dict[str, _Kind] = {}
        self.sweeps: dict[str, _Kind] = {}
        self.variables: set[str] = set()
        self.dtypes: dict[str, str] = {}
        """Declared dtypes by name: a variable's or parameter's, ``ext:`` + an external's, ``sweep:`` + a sweep's."""

    def scope(self) -> _Types:
        """A copy for a nested body, whose declarations end with it."""
        inner = _Types()
        inner.symbols, inner.externals, inner.sweeps = dict(self.symbols), dict(self.externals), dict(self.sweeps)
        inner.variables, inner.dtypes = set(self.variables), dict(self.dtypes)
        return inner

    def collect(self, value: Any) -> None:
        if isinstance(value, VariableDecl | ParameterDecl):
            self.symbols[value.name] = _dtype_kind(value.dtype)
            self.dtypes[value.name] = value.dtype
            if isinstance(value, VariableDecl):
                self.variables.add(value.name)
            else:
                self.variables.discard(value.name)
        elif isinstance(value, ExternalDecl):
            self.externals[str(value.name)] = _dtype_kind(value.dtype)
            self.dtypes[f"ext:{value.name}"] = value.dtype
        elif isinstance(value, SweepDecl):
            self.sweeps[value.name] = _dtype_kind(value.dtype)
            self.dtypes[f"sweep:{value.name}"] = value.dtype
        elif isinstance(value, SweepGroup):
            for spec in value.sweeps:
                self.sweeps[spec.name] = _dtype_kind(spec.dtype)
                self.dtypes[f"sweep:{spec.name}"] = spec.dtype

    def bind_loop(self, loop: Any) -> None:
        """Bind *loop*'s variables in this scope, its body's."""
        if isinstance(loop, Iteration):
            refs = loop.var if isinstance(loop.var, list) else [loop.var]
            iterables = loop.items if isinstance(loop.items, list) else [loop.items]
            for ref, iterable in zip(refs, iterables, strict=False):
                # An item of a sweep has the sweep's type; ranges, linspaces and indices are real.
                kind = self.kind(iterable) if isinstance(iterable, ExprBase) else _items_kind(iterable)
                if kind == "complex":
                    self.written_complex(ref.var, "iterates complex items")
                # A declaration of the name gives the variable its type; without one its items do, not an outer loop.
                if ref.var not in self.dtypes:
                    self.symbols[ref.var] = kind
                self.variables.add(ref.var)
        elif isinstance(loop, Repetition) and loop.var is not None:
            # The counter is the loop's own: an outer name of the same spelling says nothing about it.
            self.symbols[loop.var.var] = "real"
            self.dtypes.pop(loop.var.var, None)
            self.variables.add(loop.var.var)

    def declared_dtype(self, node: Any) -> str | None:
        """The declared dtype behind *node*: a symbol's, or a sweep's for an item of one; :obj:`None` if none."""
        if isinstance(node, SymbolExpr):
            return self.declared_dtype(node.symbol)
        if isinstance(node, VariableRef):
            return self.dtypes.get(node.var)
        if isinstance(node, ExternalRef):
            return self.dtypes.get(f"ext:{node.ext}")
        if isinstance(node, IndexExpr) and isinstance(node.operand, SweepExpr):
            return self.dtypes.get(f"sweep:{node.operand.sweep}")
        return None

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

    def written_complex(self, name: str, how: str) -> None:
        """Refuse a complex value written to the variable *name*, unless it is declared complex."""
        dtype = self.dtypes.get(name)
        if dtype not in (None, "complex"):
            raise ValueError(f"variable {name!r} is declared {dtype} but {how}")

    def written(self, item: Any) -> None:
        """Refuse an operation writing a variable whose declared type can't hold what it writes."""
        if isinstance(item, Assign):
            value = item.value
            is_node = isinstance(value, ExprBase | VariableRef | ExternalRef)
            if (self.kind(value) if is_node else _value_kind(value)) == "complex":
                self.written_complex(item.target.var, "is assigned a complex value")
        elif isinstance(item, Record | Measure) and isinstance(item.integration, DemodIntegration):
            dtype = self.dtypes.get(item.var.var)
            if dtype not in (None, "complex"):
                raise ValueError(
                    f"{item.op_type}: a demodulated result is complex, but variable {item.var.var!r} is {dtype}"
                )
        elif isinstance(item, Discriminate):
            dtype = self.dtypes.get(item.target.var)
            if dtype not in (None, "bool"):
                raise ValueError(f"discriminate: its result is a bool, but variable {item.target.var!r} is {dtype}")

    def real_fields(self, value: Any) -> None:
        """Refuse a complex reference or expression in a field, at any depth, that only takes a real value.

        A real value field is one with a dimension mark (``x-eq1-dimension``) and no complex member.
        Operation bodies are left to :func:`_check_types`.
        """
        if isinstance(value, OpSequence | RootModel):
            return
        if isinstance(value, list | tuple):
            for each in value:
                self.real_fields(each)
        elif isinstance(value, dict):
            for each in value.values():
                self.real_fields(each)
        elif isinstance(value, BaseModel):
            for name, each in value.__dict__.items():
                if isinstance(each, ExprBase | VariableRef | ExternalRef):
                    real_only = _field_dimension(value, name) is not None and not _field_takes_complex(value, name)
                    if real_only and self.kind(each) == "complex":
                        raise ValueError(f"{type(value).__name__}.{name} takes a real value, but its value is complex")
                else:
                    self.real_fields(each)

    def integer(self, node: Any) -> None:
        """Refuse a switch value whose type is known not to be an integer."""
        kind = self.kind(node)
        if kind in ("bool", "complex"):
            raise ValueError(f"switch: its value is {kind}, not an integer")
        if self.declared_dtype(node) == "float" or (isinstance(node, LiteralExpr) and isinstance(node.value, float)):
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
        # An Amplitude built from a real number is one too, and is written as a plain voltage.
        return "complex" if isinstance(value.root._raw, complex) else "real"
    return "real"


def _items_kind(iterable: Any) -> _Kind:
    """The type of a loop's literal items: complex for a complex range, linear space or array."""
    if isinstance(iterable, LinSpace):
        return "complex" if complex in (type(iterable.start), type(iterable.stop)) else "real"
    if isinstance(iterable, Range):
        return "complex" if complex in (type(iterable.start), type(iterable.stop), type(iterable.step)) else "real"
    return "complex" if isinstance(iterable, np.ndarray) and np.iscomplexobj(iterable) else "real"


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
            _check_types(item, types.scope())
            continue
        types.collect(item)
        for node in _expressions(item):
            types.kind(node)
        types.written(item)
        if isinstance(item, Conditional | While):
            types.condition(item.cond, item.op_type)
        if isinstance(item, Play) and item.cond is not None:
            types.condition(item.cond, "play 'cond'")
        if isinstance(item, While):
            _check_bound(item, types)
        if isinstance(item, Switch):
            types.integer(item.value)
        types.real_fields(item)
        if isinstance(item, Discriminate) and isinstance(item.source, ExprBase):
            _check_linear(item.source, types)
        for child in _bodies(item):
            inner = types.scope()
            inner.bind_loop(item)
            _check_types(child, inner)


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


_UNIT_DIMENSIONS: dict[str, str] = {
    unit: "voltage" if tag == "complex_voltage" else tag for unit, tag in dimension_unit_tag_map().items()
}
"""Unit key -> dimension, a complex voltage counted as a voltage."""

_SAME_DIMENSION = frozenset({"+", "-", "%"})
"""The arithmetic operators whose operands must agree in dimension."""

_FIELD_DIMENSIONS: dict[tuple[type, str], str | None] = {}
"""Each model field's ``x-eq1-dimension`` mark, by class and field name, computed once."""


_FIELD_COMPLEX: dict[tuple[type, str], bool] = {}
"""Whether each model field accepts a complex value, by class and field name, computed once."""


def _field_dimension(model: BaseModel, name: str) -> str | None:
    key = (type(model), name)
    if key not in _FIELD_DIMENSIONS:
        field = type(model).model_fields[name]
        _FIELD_DIMENSIONS[key] = field_marks(field.annotation).get(DIMENSION_KEY)
    return _FIELD_DIMENSIONS[key]


def _field_takes_complex(model: BaseModel, name: str) -> bool:
    key = (type(model), name)
    if key not in _FIELD_COMPLEX:
        _FIELD_COMPLEX[key] = accepts_complex(type(model).model_fields[name].annotation)
    return _FIELD_COMPLEX[key]


def _unit_dimension(unit: str | None) -> str | None:
    return None if unit is None else _UNIT_DIMENSIONS.get(unit)


class _Dimensions:
    """The dimensions of the symbols in scope, from their declared units; scoped as :class:`_Types` is."""

    def __init__(self) -> None:
        self.symbols: dict[str, str | None] = {}
        self.externals: dict[str, str | None] = {}
        self.sweeps: dict[str, str | None] = {}
        self.declared: dict[str, str | None] = {}
        """The dimension each variable's or parameter's declaration gives, by name."""

    def scope(self) -> _Dimensions:
        """A copy for a nested body, whose declarations end with it."""
        inner = _Dimensions()
        inner.symbols, inner.externals, inner.sweeps = dict(self.symbols), dict(self.externals), dict(self.sweeps)
        inner.declared = dict(self.declared)
        return inner

    def collect(self, value: Any) -> None:
        if isinstance(value, VariableDecl | ParameterDecl):
            self.symbols[value.name] = self.declared[value.name] = _unit_dimension(value.unit)
        elif isinstance(value, ExternalDecl):
            self.externals[str(value.name)] = _unit_dimension(value.unit)
        elif isinstance(value, SweepDecl):
            self.sweeps[value.name] = _unit_dimension(value.unit)
        elif isinstance(value, SweepGroup):
            for spec in value.sweeps:
                self.sweeps[spec.name] = _unit_dimension(spec.unit)

    def bind_loop(self, loop: Any) -> None:
        """Bind *loop*'s variables in this scope, its body's.

        An item of a sweep has the sweep's dimension; ranges, linspaces and indices are not followed.
        A loop variable declared without a unit takes it; one declared with a unit of another
        dimension is refused. A repeat's counter has none.
        """
        if isinstance(loop, Repetition) and loop.var is not None:
            self.symbols[loop.var.var] = None
            self.declared.pop(loop.var.var, None)
        if not isinstance(loop, Iteration):
            return
        refs = loop.var if isinstance(loop.var, list) else [loop.var]
        iterables = loop.items if isinstance(loop.items, list) else [loop.items]
        for ref, iterable in zip(refs, iterables, strict=False):
            found = self.of(iterable) if isinstance(iterable, ExprBase) else None
            declared = self.declared.get(ref.var)
            self.symbols[ref.var] = declared or found
            if declared is not None and found is not None and found != declared:
                raise ValueError(f"loop variable {ref.var!r} is declared a {declared} but iterates a {found}")

    def of(self, node: Any) -> str | None:
        """The dimension of *node*, after checking its operands; :obj:`None` when not known."""
        if isinstance(node, VariableRef):
            return self.symbols.get(node.var)
        if isinstance(node, ExternalRef):
            return self.externals.get(node.ext)
        if isinstance(node, SymbolExpr):
            return self.of(node.symbol)
        if isinstance(node, LiteralExpr):
            tag = dimension_tag_of(node.value)
            return "voltage" if tag == "complex_voltage" else tag
        if isinstance(node, IndexExpr):
            for index in node.indices:
                self.of(index)
            return self.of(node.operand)
        if isinstance(node, SweepExpr):
            return self.sweeps.get(node.sweep)
        if isinstance(node, LenExpr):
            self.of(node.operand)
            return None
        if isinstance(node, UnaryExpr):
            return self.of(node.rhs)
        if isinstance(node, BinaryExpr):
            lhs, rhs = self.of(node.lhs), self.of(node.rhs)
            if node.binary_op not in _SAME_DIMENSION:
                return None
            self.agree(lhs, rhs, repr(node.binary_op))
            return lhs or rhs
        if isinstance(node, CompareExpr):
            self.agree(self.of(node.lhs), self.of(node.rhs), repr(node.compare_op))
            return None
        if isinstance(node, NotExpr):
            self.of(node.rhs)
            return None
        if isinstance(node, LogicalExpr):
            self.of(node.lhs)
            self.of(node.rhs)
            return None
        if isinstance(node, CallExpr):
            args = [self.of(arg) for arg in node.args]
            if node.function in ("min", "max"):
                known = [arg for arg in args if arg is not None]
                for other in known[1:]:
                    self.agree(known[0], other, repr(node.function))
                return known[0] if known else None
            if node.function in ("abs", "real", "imag", "conj"):
                return args[0] if args else None
            return None
        tag = dimension_tag_of(node)  # a quantity written as a value, as an assign may hold
        return "voltage" if tag == "complex_voltage" else tag

    @staticmethod
    def agree(lhs: str | None, rhs: str | None, where: str) -> None:
        if lhs is not None and rhs is not None and lhs != rhs:
            raise ValueError(f"{where} combines a {lhs} with a {rhs}")


def check_dimensions(body: OpSequence) -> None:
    """Check expression dimensions against the declared units and the fields; see the module docstring.

    :param body: The program.
    :raises ValueError: At the first value of a dimension its place does not allow.
    """
    _check_dimensions(body, _Dimensions())


def _check_dimensions(sequence: OpSequence, dims: _Dimensions) -> None:
    for item in sequence.items:
        if isinstance(item, OpSequence):
            _check_dimensions(item, dims.scope())
            continue
        dims.collect(item)
        for node in _expressions(item):
            dims.of(node)
        _check_fields(item, dims)
        if isinstance(item, Assign):
            dims.agree(dims.of(item.target), dims.of(item.value), f"assign to {item.target.var!r}")
        for child in _bodies(item):
            inner = dims.scope()
            inner.bind_loop(item)
            _check_dimensions(child, inner)


def _check_fields(model: BaseModel, dims: _Dimensions) -> None:
    """Refuse a reference or expression whose known dimension differs from its field's mark.

    Models nested in the fields -- directly, or in a list or a mapping -- are checked against their
    own fields; operation bodies are left to :func:`_check_dimensions`.
    """
    for name, value in model.__dict__.items():
        if name in type(model).model_fields:
            _check_value(model, name, value, dims)


def _check_value(model: BaseModel, name: str, value: Any, dims: _Dimensions) -> None:
    if isinstance(value, ExprBase | VariableRef | ExternalRef):
        expected = _field_dimension(model, name)
        found = dims.of(value)
        if expected is not None and found is not None and found != expected:
            wanted = "plain number" if expected == "none" else expected
            raise ValueError(f"{type(model).__name__}.{name} is a {wanted}, but its value is a {found}")
    elif isinstance(value, OpSequence):
        return
    elif isinstance(value, BaseModel) and not isinstance(value, RootModel):
        _check_fields(value, dims)
    elif isinstance(value, list | tuple):
        for each in value:
            _check_value(model, name, each, dims)
    elif isinstance(value, dict):
        for each in value.values():
            if isinstance(each, BaseModel) and not isinstance(each, RootModel | OpSequence):
                _check_fields(each, dims)
