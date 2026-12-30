"""The ``x-eq1-*`` marks the published JSON Schema carries on fields.

A tool that reads the exported schema -- a code generator, a compiler's front end -- learns three
things about a field from its marks alone, without a hand-kept list of field names and without
inferring meaning from type names:

``x-eq1-resource``
    The kind of resource the field names: ``channel`` (a timeline) or ``stream`` (a result
    stream, whose save order is the stream's order). Operations touching the same resource keep
    their order.

``x-eq1-dimension``
    The physical dimension of a quantity field -- ``time``, ``frequency``, ``voltage``, ``angle``
    or ``none`` for a dimensionless number -- on the field itself, so it holds on every branch of
    the field's union, the reference branch included.

``x-eq1-stage``
    The latest stage at which the field's value may become known: ``bind`` for a field that
    accepts an external (calibration) reference, ``run`` for one that also accepts a run-time
    variable or an expression over one. A consumer may support fewer stages than a field allows.
    A field that accepts expressions but only over values known before the run -- a ``while``'s
    ``max_passes`` -- is ``bind``, stated with :func:`stage`.

The marks are derived from each field's annotation by :func:`field_marks`, which
:meth:`~.base_models.LeanModel.__get_pydantic_json_schema__` applies to every field it publishes.
Deriving them in one place means a new field cannot be left unmarked; a field whose meaning the
annotation cannot tell -- the result stream a :class:`~.data_ops.Store` writes is a plain string --
states its mark explicitly with :func:`resource` or :func:`stage`.
"""

from __future__ import annotations

import types
from collections.abc import Callable
from typing import Annotated, Any, Final, Literal, TypeAliasType, Union, get_args, get_origin

from pydantic import Field

__all__ = (
    "DIMENSION_KEY",
    "RESOURCE_KEY",
    "STAGE_KEY",
    "Dimension",
    "ResourceKind",
    "Stage",
    "accepts_complex",
    "branches_overlap",
    "field_marks",
    "resource",
    "stage",
    "tag_is_required",
)

RESOURCE_KEY: Final = "x-eq1-resource"
DIMENSION_KEY: Final = "x-eq1-dimension"
STAGE_KEY: Final = "x-eq1-stage"

type ResourceKind = Literal["channel", "stream"]
"""The resource kinds of 1.0. A value shared with a running program (``shared``) comes in 1.1."""

type Dimension = Literal["time", "frequency", "voltage", "angle", "none"]
"""The physical dimensions a quantity field can carry."""

type Stage = Literal["compile", "bind", "run"]
"""The stages at which a field's value may become known."""


def resource(kind: ResourceKind) -> Any:
    """Return field metadata marking a field as naming a resource of *kind*.

    For a field whose annotation does not say what it names -- a plain string used as a result
    stream's key. Channel fields need no explicit mark: :func:`field_marks` recognises them.

    :param kind: The resource kind.
    :return: A :func:`~pydantic.Field` to use as the field's default or in its ``Annotated``.
    """
    return Field(json_schema_extra={RESOURCE_KEY: kind})


def stage(value: Stage) -> Any:
    """Return field metadata marking a field's stage as *value*, over the one its annotation gives.

    For a field whose annotation accepts more than its value may: a ``while``'s ``max_passes`` is
    typed as a :data:`~.expressions.ValueRef`, but a program's checks refuse one reading a run-time
    variable.

    :param value: The stage.
    :return: A :func:`~pydantic.Field` to use in the field's ``Annotated``.
    """
    return Field(json_schema_extra={STAGE_KEY: value})


def _leaf_types(annotation: Any, seen: set[int] | None = None) -> list[Any]:
    """Flatten *annotation* to the types it can hold: through aliases, ``Annotated``, unions and containers.

    :param annotation: A field annotation.
    :param seen: Alias ids already expanded, so a recursive alias stops.
    :return: The leaf types, in order of appearance.
    """
    seen = set() if seen is None else seen
    if isinstance(annotation, TypeAliasType):
        if id(annotation) in seen:
            return []
        seen.add(id(annotation))
        return _leaf_types(annotation.__value__, seen)
    origin = get_origin(annotation)
    if origin is Annotated:
        return _leaf_types(get_args(annotation)[0], seen)
    if origin is Union or origin is types.UnionType or origin is list or origin is tuple:
        return [leaf for arg in get_args(annotation) for leaf in _leaf_types(arg, seen)]
    if origin is dict:
        args = get_args(annotation)
        return _leaf_types(args[1], seen) if len(args) == 2 else []
    if origin is Literal:
        return []
    if isinstance(origin, TypeAliasType):  # a parameterised generic alias
        return _leaf_types(origin, seen)
    return [annotation]


def _is_subclass(leaf: Any, cls: type | types.UnionType) -> bool:
    return isinstance(leaf, type) and issubclass(leaf, cls)


def branches_overlap() -> Any:
    """Return metadata publishing a discriminated union as ``anyOf``, not ``oneOf``.

    For a union told apart by a function, whose branches' schemas overlap: ``{"mV": 1}`` is both a
    voltage and a complex one to a schema, and ``1`` both an integer and a number. ``oneOf`` would
    refuse both, while validation picks one.

    :return: A :func:`~pydantic.Field` to use in the union's ``Annotated``.
    """

    def publish(schema: dict[str, Any]) -> None:
        schema["anyOf"] = schema.pop("oneOf")

    return Field(json_schema_extra=publish)


def tag_is_required(tag: str) -> Callable[[dict[str, Any]], None]:
    """Return a ``json_schema_extra`` publishing the field *tag* as required, without its default.

    For the members of a union told apart by a field, such as ``pulse_type``: the field has a default
    so that Python code needn't give it, but validation refuses a document without it.

    :param tag: The field the union is told apart by.
    :return: The function to set as ``json_schema_extra`` in the model's configuration.
    """

    def publish(schema: dict[str, Any]) -> None:
        schema["properties"][tag].pop("default", None)
        schema["required"] = [tag, *(name for name in schema.get("required", ()) if name != tag)]

    return publish


def accepts_complex(annotation: Any) -> bool:
    """Whether a field annotated *annotation* accepts a complex value: a number or a voltage."""
    from .basic_types import ComplexVoltage

    return any(leaf is complex or _is_subclass(leaf, ComplexVoltage) for leaf in _leaf_types(annotation))


def field_marks(annotation: Any) -> dict[str, str]:
    """Derive the ``x-eq1-*`` marks of a field from its annotation.

    - a channel reference anywhere in the annotation makes it a ``channel`` resource;
    - a quantity type gives its dimension, and a bare number accepting a reference gives ``none``;
      a field holding quantities of several dimensions -- an external pulse's ``params`` -- has no
      dimension mark, since each value carries its own unit;
    - a field that accepts a run-time value (a variable reference beside an external one, or an
      expression) gives stage ``run``; an external reference without one gives ``bind``. A field
      that accepts no reference has no stage mark: its value is a literal, known when the program
      is written. A field typed by variable references alone names a variable and has none either.

    :param annotation: The field's annotation.
    :return: The marks, empty if the field carries none.
    """
    from .basic_types import Angle, ComplexVoltage, Frequency, Time, Voltage
    from .expressions import ExprBase
    from .reference_types import ChannelRef, ExternalRef, VariableRef

    leaves = _leaf_types(annotation)
    marks: dict[str, str] = {}

    if any(_is_subclass(leaf, ChannelRef) for leaf in leaves):
        marks[RESOURCE_KEY] = "channel"

    # A field typed by variable references alone *names* a variable -- the one a record writes, a
    # store reads, a loop binds -- and a name has no stage. A field holding a value accepts an
    # expression or an external reference beside the variable, as ValueRef and SymbolRef do.
    bind = any(_is_subclass(leaf, ExternalRef) for leaf in leaves)
    run = any(_is_subclass(leaf, ExprBase) for leaf in leaves) or (
        bind and any(_is_subclass(leaf, VariableRef) for leaf in leaves)
    )
    if run:
        marks[STAGE_KEY] = "run"
    elif bind:
        marks[STAGE_KEY] = "bind"

    by_type: tuple[tuple[type, Dimension], ...] = (
        (Time, "time"),
        (Frequency, "frequency"),
        (Angle, "angle"),
        (Voltage, "voltage"),
        (ComplexVoltage, "voltage"),
    )
    dimensions = [dimension for cls, dimension in by_type if any(_is_subclass(leaf, cls) for leaf in leaves)]
    if len(set(dimensions)) == 1:
        marks[DIMENSION_KEY] = dimensions[0]
    elif not dimensions and STAGE_KEY in marks and any(leaf in (int, float, complex) for leaf in leaves):
        marks[DIMENSION_KEY] = "none"

    return marks
