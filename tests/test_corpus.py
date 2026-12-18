"""Every document in ``tests/corpus/invalid`` is refused, with the message its file names."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from eq1_pulse.models.pulse_program import PulseProgram

CORPUS = Path(__file__).parent / "corpus" / "invalid"
CASES = sorted(CORPUS.glob("*.json"))


def test_corpus_is_not_empty() -> None:
    assert CASES


@pytest.mark.parametrize("path", CASES, ids=[path.stem for path in CASES])
def test_invalid_document_is_refused(path: Path) -> None:
    case = json.loads(path.read_text())
    with pytest.raises(ValidationError) as caught:
        PulseProgram.model_validate(case["document"])
    assert case["error"] in str(caught.value)
