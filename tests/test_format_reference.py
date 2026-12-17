"""Every JSON example on the format reference page is a valid program or operation.

The page states the 1.0 format for consumers, so its examples are read as the wire form itself:
one that drifts from the models would mislead a reader who copies it.
"""

import json
import re
import textwrap
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from eq1_pulse.models import PulseProgram
from eq1_pulse.models.sequence import OpSequenceItem

PAGE = Path(__file__).parent.parent / "docs" / "source" / "user_guide" / "format.rst"

_BLOCK = re.compile(r"^(?P<indent> *)\.\. code-block:: json\n\n(?P<body>(?:(?P=indent) {4}.*\n|\n)+)", re.MULTILINE)


def _json_blocks() -> list[tuple[int, str]]:
    """Return every ``code-block:: json`` on the page, with the line it starts on."""
    text = PAGE.read_text()
    return [(text.count("\n", 0, m.start()) + 1, textwrap.dedent(m.group("body"))) for m in _BLOCK.finditer(text)]


BLOCKS = _json_blocks()


def test_the_page_has_examples() -> None:
    assert len(BLOCKS) >= 6


@pytest.mark.parametrize(("line", "block"), BLOCKS, ids=[f"line {line}" for line, _ in BLOCKS])
def test_a_json_example_is_valid(line: int, block: str) -> None:
    value = json.loads(block)
    if isinstance(value, dict) and "eq1_pulse" in value:
        PulseProgram.model_validate(value)
    else:
        TypeAdapter(OpSequenceItem).validate_python(value)
