from typing import Any

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from eq1_pulse.models import PulseProgram
from eq1_pulse.models.nd_array import (
    NumpyArrayAdapter,
    NumpyArrayConfig,
    NumpyComplexArray1D,
    NumpyFloatArray1D,
    NumpyIntArray1D,
)


def test_numpy_array_serialization():
    x = np.array([1, 2, 3])
    assert NumpyArrayAdapter.dump_python(x) == [1, 2, 3]


def test_numpy_array_json_serialization():
    x = np.array([1, 2, 3])
    assert NumpyArrayAdapter.dump_json(x) == b"[1,2,3]"


def test_numpy_array_validation():
    result = NumpyArrayAdapter.validate_python([1, 2, 3])
    assert isinstance(result, np.ndarray)
    assert np.array_equal(result, [1, 2, 3])


def test_numpy_array_json_validation():
    result = NumpyArrayAdapter.validate_json(b"[1,2,3]")
    assert isinstance(result, np.ndarray)
    assert np.array_equal(result, [1, 2, 3])


def test_numpy_array_validation_2d():
    result = NumpyArrayAdapter.validate_python([[1, 2, 3], [4, 5, 6], [7, 8, 9]])
    assert isinstance(result, np.ndarray)
    assert np.array_equal(result, [[1, 2, 3], [4, 5, 6], [7, 8, 9]])


def test_numpy_array_json_validation_2d():
    result = NumpyArrayAdapter.validate_json(b"[[1,2,3],[4,5,6],[7,8,9]]")
    assert isinstance(result, np.ndarray)
    assert np.array_equal(result, [[1, 2, 3], [4, 5, 6], [7, 8, 9]])


def test_numpy_array_serialization_2d():
    x = np.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]])
    assert NumpyArrayAdapter.dump_python(x) == [[1, 2, 3], [4, 5, 6], [7, 8, 9]]


def test_numpy_array_json_serialization_2d():
    x = np.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]])
    assert NumpyArrayAdapter.dump_json(x) == b"[[1,2,3],[4,5,6],[7,8,9]]"


def test_int_1d_array_rejects_a_2d_real_array():
    """``(N, 2)`` is the authoring form of a 1-D *complex* array, and is not a 1-D integer one.

    The integer validator lets a real-*dtype* array through unconverted so that a float array is
    not silently truncated; the dimension check runs first, so that pass-through cannot make the
    integer member of a union accept the complex member's input.
    """
    adapter: TypeAdapter[Any] = TypeAdapter(NumpyIntArray1D, config=NumpyArrayConfig)
    with pytest.raises(ValidationError):
        adapter.validate_python([[1.0, 2.0], [3.0, 4.0]])


def test_iterable_array_union_selects_the_complex_member():
    """A ``(N, 2)`` real array reaches the complex member rather than stopping at the integer one."""
    adapter: TypeAdapter[Any] = TypeAdapter(
        NumpyIntArray1D | NumpyFloatArray1D | NumpyComplexArray1D, config=NumpyArrayConfig
    )
    result = adapter.validate_python([[1.0, 2.0], [3.0, 4.0]])
    assert np.array_equal(result, np.array([1 + 2j, 3 + 4j]))


@pytest.mark.parametrize("has_float128", [True, False])
@pytest.mark.parametrize(
    ("dtype", "expected"),
    [
        (np.int32, np.complex128),
        (np.int64, np.complex128),
        (np.float16, np.complex128),
        (np.float32, np.complex64),
        (np.float64, np.complex128),
        (np.longdouble, np.clongdouble),
    ],
)
def test_complex_1d_array_from_pairs_of_any_real_dtype(
    monkeypatch: pytest.MonkeyPatch, dtype: Any, expected: Any, has_float128: bool
):
    # NumPy defines float128 on some platforms only: macOS on arm64 and Windows have none.
    if not has_float128:
        monkeypatch.delattr(np, "float128", raising=False)
        monkeypatch.delattr(np, "complex256", raising=False)
    adapter: TypeAdapter[Any] = TypeAdapter(NumpyComplexArray1D, config=NumpyArrayConfig)
    result = adapter.validate_python(np.array([[1, 0], [0, 1]], dtype=dtype))
    assert result.dtype.type is expected
    assert np.array_equal(result, [1, 1j])


def test_complex_1d_array_from_json_with_whole_numbers():
    adapter: TypeAdapter[Any] = TypeAdapter(NumpyComplexArray1D, config=NumpyArrayConfig)
    result = adapter.validate_json(b"[[1, 0], [0, 1]]")
    assert result.dtype == np.complex128
    assert np.array_equal(result, adapter.validate_json(b"[[1.0, 0.0], [0.0, 1.0]]"))


def test_complex_1d_array_rejects_pairs_of_expressions():
    adapter: TypeAdapter[Any] = TypeAdapter(NumpyComplexArray1D, config=NumpyArrayConfig)
    with pytest.raises(ValidationError, match="not numeric"):
        adapter.validate_python([[{"var": "x"}, {"var": "y"}]])


@pytest.mark.parametrize(
    "pairs",
    [
        [[1 + 2j, 3 + 4j]],
        [[1, 3j]],
        np.array([[1, 3]], dtype=np.complex64),
    ],
)
def test_complex_1d_array_rejects_pairs_of_complex_numbers(pairs: Any):
    """The items of a pair are a real and an imaginary part; reading complex ones would drop their imaginary parts."""
    adapter: TypeAdapter[Any] = TypeAdapter(NumpyComplexArray1D, config=NumpyArrayConfig)
    with pytest.raises(ValidationError, match="must be real, not complex"):
        adapter.validate_python(pairs)


@pytest.mark.parametrize("length", [2, 3])
def test_loop_items_that_are_expressions_are_a_validation_error(length: int):
    """Loop items are numbers. Lists of two look like a complex array, and get the same answer as any other length."""
    items = [[{"var": "x"}] * length, [{"var": "y"}] * length]
    loop = {"for": {"var": ["a", "b"], "items": items, "axis": "pair", "body": []}}
    declarations = [{"var_decl": {"name": name, "dtype": "float"}} for name in ("x", "y", "a", "b")]
    with pytest.raises(ValidationError):
        PulseProgram.model_validate({"eq1_pulse": "1.0", "channels": {}, "body": [*declarations, loop]})
