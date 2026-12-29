"""NumPy array serialization helper for Pydantic.

It doesn't work out of the box, models and type adapters still have to enable
the ``ConfigDict(allow_arbitrary_types=True)`` setting to work with this.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

import numpy as np
from numpy import ndarray
from pydantic import BeforeValidator, ConfigDict, PlainSerializer, TypeAdapter, WithJsonSchema

type nd_array_type = ndarray[Any, Any]
if TYPE_CHECKING:
    type NumpyArrayLike = nd_array_type | list[Any]


def nd_array_validate(value: list[Any] | nd_array_type) -> nd_array_type:
    """Validate and convert input to a NumPy array."""
    if isinstance(value, list):
        return np.array(value)
    return value


def nd_array_serialize(value: nd_array_type) -> list[Any]:
    """Serialize a NumPy array to a list."""
    return value.tolist()  # type: ignore[no-any-return, return-value]


type NumpyArray = Annotated[
    nd_array_type,
    BeforeValidator(nd_array_validate),
    PlainSerializer(nd_array_serialize, return_type=list),
    WithJsonSchema({"type": "array", "items": {"type": "any"}}),
]
"""Generic NumPy array type with serialization to/from list."""

NumpyArrayConfig = ConfigDict(arbitrary_types_allowed=True)
NumpyArrayAdapter: TypeAdapter[nd_array_type] = TypeAdapter(NumpyArray, config=NumpyArrayConfig)


def np_complex_1d_array_validate(value: object) -> np.ndarray:
    """Validate and convert input to a 1D complex NumPy array."""
    value = np.asanyarray(value)
    if value.ndim == 1:
        if issubclass(value.dtype.type, complex):
            return value
        # `value` may hold non-numeric items -- an expression node from IterableSequence's smart
        # union arbitration, tried here before list[Expression] -- and `astype` raises `TypeError`
        # for those, which pydantic does not read as "this union member failed".
        try:
            return value.astype(complex)
        except TypeError as exc:
            raise ValueError(f"array items are not numeric: {exc}") from exc
    if value.ndim != 2 or value.shape[1] != 2:
        raise ValueError("Array must be 2-dimensional with shape (N, 2)")
    if np.iscomplexobj(value):  # the conversion to float below would drop the imaginary parts
        raise ValueError("Array of shape (N, 2) holds (real, imag) pairs, so its items must be real, not complex")

    float_type, complex_type = _detect_optimal_float_to_complex_type(value)
    c_array_float: np.ndarray[Any, np.dtype[np.floating[Any]]]
    try:
        c_array_float = np.ascontiguousarray(value, dtype=float_type)
    except TypeError as exc:  # as for one dimension above
        raise ValueError(f"array items are not numeric: {exc}") from exc
    c_array_view_complex: np.ndarray[Any, np.dtype[np.complexfloating[Any, Any]]] = c_array_float.view(
        dtype=complex_type
    )
    new_shape = (c_array_view_complex.shape[0],)
    result = c_array_view_complex.reshape(new_shape)
    return result


def np_complex_1d_array_serialize(value: np.ndarray) -> list[tuple[float, float]]:
    """Serialize a 1D complex NumPy array to a list of tuples."""
    return [(c.real, c.imag) for c in value.tolist()]


type NumpyComplexArray1D = Annotated[
    np.ndarray[tuple[int], np.dtype[np.complexfloating[Any, Any]]],
    BeforeValidator(np_complex_1d_array_validate),
    PlainSerializer(np_complex_1d_array_serialize, return_type=list[tuple[float, float]]),
    WithJsonSchema(
        {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}}
    ),
]
"""1D complex NumPy array type with serialization to/from list of (real, imag) tuples."""


def np_float_1d_array_validate(value: object) -> np.ndarray:
    """Validate and convert input to a 1D float NumPy array."""
    value = np.asanyarray(value)
    if np.iscomplexobj(value):
        raise ValueError("Array must be of float type, not complex")
    if value.ndim != 1:
        raise ValueError("Array must be 1-dimensional")
    if issubclass(value.dtype.type, float):
        return value
    # See np_complex_1d_array_validate's comment: `astype` raises `TypeError`, not `ValueError`,
    # for non-numeric items, which pydantic would otherwise let escape the union arbitration.
    try:
        return value.astype(float)
    except TypeError as exc:
        raise ValueError(f"array items are not numeric: {exc}") from exc


def np_float_1d_array_serialize(value: np.ndarray) -> list[float]:
    """Serialize a 1D float NumPy array to a list."""
    return value.tolist()  # type: ignore[no-any-return, return-value]


type NumpyFloatArray1D = Annotated[
    np.ndarray[tuple[int], np.dtype[np.floating[Any]]],
    BeforeValidator(np_float_1d_array_validate),
    PlainSerializer(np_float_1d_array_serialize, return_type=list[float]),
    WithJsonSchema({"type": "array", "items": {"type": "number"}}),
]
"""1D float NumPy array type with serialization to/from list."""


def np_int_1d_array_validate(value: object) -> np.ndarray:
    """Validate and convert input to a 1D integer NumPy array."""
    value = np.asanyarray(value)
    if np.iscomplexobj(value):
        raise ValueError("Array must be of integer type, not complex")
    # Checked before the float pass-through below, so that a 2-D real array -- the ``(N, 2)``
    # authoring form of a 1-D complex one -- is rejected here rather than handed on unconverted and
    # then selected as the integer member of a union that also offers the complex one.
    if value.ndim != 1:
        raise ValueError("Array must be 1-dimensional")
    if issubclass(value.dtype.type, float | np.floating):
        return value
    if issubclass(value.dtype.type, int):
        return value
    # See np_complex_1d_array_validate's comment: `astype` raises `TypeError`, not `ValueError`,
    # for non-numeric items, which pydantic would otherwise let escape the union arbitration.
    try:
        return value.astype(int)
    except TypeError as exc:
        raise ValueError(f"array items are not numeric: {exc}") from exc


def np_int_1d_array_serialize(value: np.ndarray) -> list[int]:
    """Serialize a 1D integer NumPy array to a list."""
    return value.tolist()  # type: ignore[no-any-return, return-value]


type NumpyIntArray1D = Annotated[
    np.ndarray[tuple[int], np.dtype[np.integer[Any]]],
    BeforeValidator(np_int_1d_array_validate),
    PlainSerializer(np_int_1d_array_serialize, return_type=list[int]),
    WithJsonSchema({"type": "array", "items": {"type": "integer"}}),
]
"""1D integer NumPy array type with serialization to/from list."""

type NumpyIterableArray = NumpyIntArray1D | NumpyFloatArray1D | NumpyComplexArray1D
"""The three 1D array dtypes an iteration or a sweep may carry, as one union.

Lives here rather than beside its one-time sole consumer, :mod:`~.control_flow`, so
:mod:`~.sweeps` can import it too without taking an import from an operation module -- the
constraint that keeps :mod:`~.sweeps` a leaf.
"""


def _detect_optimal_float_to_complex_type(array: np.ndarray[Any, np.dtype[np.floating[Any]]]) -> tuple[type, type]:
    """Detect the optimal float and complex types for a given float ndarray.

    :param array: A NumPy array with a floating-point dtype.
    :return: A tuple containing the float type and the corresponding complex type.
    """
    float_type: type
    complex_type: type
    match array.dtype.type:
        case np.float32:
            float_type, complex_type = np.float32, np.complex64
        case np.float64:
            float_type, complex_type = np.float64, np.complex128
        # Not ``np.float128``: NumPy defines that name only where a long double has 128 bits (not on
        # macOS arm64, nor on Windows), and this line is reached by every other dtype, integers included.
        case np.longdouble:
            float_type, complex_type = np.longdouble, np.clongdouble
        case _:
            float_type, complex_type = float, complex

    return float_type, complex_type


__all__ = ("NumpyArray", "NumpyComplexArray1D", "NumpyFloatArray1D", "NumpyIntArray1D", "NumpyIterableArray")
