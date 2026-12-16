"""Tests for sequence models."""

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from eq1_pulse.models import (
    Amplitude,
    Conditional,
    DigitalTriggerPulse,
    Duration,
    ExternalBlock,
    ExternalRef,
    Iteration,
    LinSpace,
    OpSequence,
    OpSequenceItem,
    Play,
    PulseRef,
    Range,
    Repetition,
    SquarePulse,
    StepPulse,
    VariableRef,
    WaitForTrigger,
)
from eq1_pulse.models.expressions import BinaryExpr, CompareExpr, LiteralExpr, SweepExpr, SymbolExpr
from eq1_pulse.models.sweeps import SweepDecl, SweepGroup, SweepSpec


def test_op_sequence_init():
    """Test OpSequence initialization."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    seq = OpSequence([play])
    assert len(seq.items) == 1
    assert seq.items[0] == play


def test_op_sequence_init_from_list():
    """Test OpSequence initialization from list."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    seq = OpSequence([play])
    assert len(seq.items) == 1


def test_op_sequence_serialization():
    """Test OpSequence serialization."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    seq = OpSequence([play])
    serialized = seq.model_dump_json()
    deserialized = OpSequence.model_validate_json(serialized)
    assert deserialized == seq


def test_repetition():
    """Test Repetition model."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    body = OpSequence([play])
    rep = Repetition(var="i", count=3, body=body)
    assert rep.count == 3
    assert rep.body == body


def test_repetition_count_accepts_variable_and_external_ref():
    """Test Repetition.count accepts a VariableRef or an ExternalRef, in addition to a literal."""
    body = OpSequence([])
    rep = Repetition(var="i", count=VariableRef("n"), body=body)
    assert isinstance(rep.count, VariableRef)

    rep = Repetition(var="i", count=ExternalRef(ext="q0.reps"), body=body)
    assert isinstance(rep.count, ExternalRef)


def test_iteration():
    """Test Iteration model."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    body = OpSequence([play])
    range_obj = Range(start=0, stop=5, step=1)
    it = Iteration(var=VariableRef("i"), items=range_obj, body=body)
    assert it.var == "i"
    assert it.items == range_obj
    assert it.body == body


def test_conditional():
    """Test Conditional model."""
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)
    body = OpSequence([play])
    cond = Conditional(cond=VariableRef("flag"), body=body)
    assert cond.cond == "flag"
    assert cond.body == body


def test_conditional_accepts_external_ref():
    """Test Conditional model accepts an ExternalRef for its var field."""
    body = OpSequence([])
    cond = Conditional(cond=ExternalRef(ext="q0.flag"), body=body)
    assert isinstance(cond.cond, ExternalRef)


def test_iteration_rejects_external_ref():
    """Test Iteration model rejects an ExternalRef as its loop-binding var (a write site)."""
    with pytest.raises(ValidationError):
        Iteration(
            var=ExternalRef(ext="q0"),  # type: ignore[arg-type]
            items=Range(start=0, stop=5, step=1),
            body=OpSequence([]),
        )


def test_nested_sequences():
    """Test nested operation sequences."""
    pulse1 = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    pulse2 = SquarePulse(duration={"ns": 100}, amplitude={"V": 2.0})
    play1 = Play(channel="ch1", pulse=pulse1)
    play2 = Play(channel="ch2", pulse=pulse2)

    inner_seq = OpSequence([play1])
    rep = Repetition(var="i", count=2, body=inner_seq)
    outer_seq = OpSequence([rep, play2])

    assert len(outer_seq.items) == 2
    assert isinstance(outer_seq.items[0], Repetition)
    assert isinstance(outer_seq.items[1], Play)

    serialized = outer_seq.model_dump_json()

    assert serialized == (
        r'[{"repeat":{"count":2,"var":"i","body":'
        + r'[{"play":{"channel":"ch1","pulse":{'
        + r'"pulse_type":"square","duration":{"ns":100},"amplitude":{"V":1.0}}}}]}},'
        + r'{"play":{"channel":"ch2","pulse":{'
        + r'"pulse_type":"square","duration":{"ns":100},"amplitude":{"V":2.0}}}}]'
    )
    deserialized = OpSequence.model_validate_json(serialized)
    assert deserialized == outer_seq


def test_nested_sequence_inside_a_body_still_validates():
    """A body may hold a bare nested sequence beside operations, and the array is not mistagged.

    :obj:`OpSequenceItem` is ``DiscriminableOp | OpSequence`` with no tag of its own: an operation
    is a single-key object, a nested sequence is an array. The array reaches :class:`OpSequence`
    only because :func:`~eq1_pulse.models.basic_types.op_tag_of` reports *no* tag for it, letting
    the plain union fall through instead of rejecting it as a malformed operation. Checked inside a
    body, where the enclosing operation is itself selected by tag.
    """
    pulse = {"pulse_type": "square", "duration": {"ns": 100}, "amplitude": {"V": 1.0}}
    play = {"play": {"channel": "ch1", "pulse": pulse}}
    document = [{"repeat": {"count": 2, "var": "i", "body": [[play], {"barrier": {"channels": ["ch1"]}}]}}]

    sequence = OpSequence.model_validate(document)
    repetition = sequence.items[0]
    assert isinstance(repetition, Repetition)
    assert isinstance(repetition.body.items[0], OpSequence)
    assert isinstance(repetition.body.items[0].items[0], Play)
    assert sequence.model_dump() == document


def test_the_flat_operation_form_is_not_accepted():
    """The superseded ``{"op_type": ...}`` object has no tag, so no union selects an operation for it.

    One ``union_tag_not_found`` from the operation side of :obj:`OpSequenceItem`, and one
    ``list_type`` from the sequence side -- not one error per operation.
    """
    pulse = {"pulse_type": "square", "duration": {"ns": 100}, "amplitude": {"V": 1.0}}
    flat = {"op_type": "play", "channel": "ch1", "pulse": pulse}
    with pytest.raises(ValidationError) as excinfo:
        TypeAdapter(OpSequenceItem).validate_python(flat)

    assert [error["type"] for error in excinfo.value.errors()] == ["union_tag_not_found", "list_type"]


def test_sequence_validation():
    """A sequence's wire form is the array itself -- the old ``{"items": [...]}`` object is not one."""
    with pytest.raises(ValidationError):
        OpSequence.model_validate(None)
    with pytest.raises(ValidationError):
        OpSequence.model_validate({"items": []})


def test_repetition_validation():
    with pytest.raises(ValidationError):
        Repetition(var="i", count=-1, body=OpSequence([]))


def test_iteration_multiple_variables_validation_errors():
    with pytest.raises(ValidationError):
        Iteration(var=VariableRef("i"), items=[Range(start=0, stop=5, step=1)], body=OpSequence([]))

    with pytest.raises(ValidationError):
        Iteration(var=[VariableRef("i")], items=Range(start=0, stop=5, step=1), body=OpSequence([]))

    with pytest.raises(ValidationError):
        Iteration(var=[VariableRef("s")], items=["str"], body=OpSequence([]))

    with pytest.raises(ValidationError):
        Iteration(var=VariableRef("s"), items=[["str"]], body=OpSequence([]))

    with pytest.raises(ValidationError):
        Iteration(var=[VariableRef("i"), VariableRef("j")], items=[Range(start=0, stop=5, step=1)], body=OpSequence([]))

    with pytest.raises(ValidationError):
        Iteration(
            var=[VariableRef("i"), VariableRef("j")],
            items=[Range(start=0, stop=5, step=1), [1, 2]],
            body=OpSequence([]),
        )


def test_iteration_multiple_variables_construction():
    """The fourth iterable is a bare sweep reference, not a ``list[str]`` -- removed by this plan."""
    iter_obj = Iteration(
        var=[VariableRef("i"), VariableRef("j"), VariableRef("k"), VariableRef("s")],
        items=[[0, 1, 2], Range(start=3, stop=5, step=1), LinSpace(start=10, stop=20, num=3), SweepExpr(sweep="s")],
        axis="ijks",
        body=OpSequence([]),
    )
    assert isinstance(iter_obj, Iteration)
    assert iter_obj.var == [VariableRef("i"), VariableRef("j"), VariableRef("k"), VariableRef("s")]
    assert isinstance(iter_obj.items, list)
    assert len(iter_obj.items) == 4
    assert isinstance(iter_obj.items[0], np.ndarray)
    assert isinstance(iter_obj.items[1], Range)
    assert isinstance(iter_obj.items[2], LinSpace)
    assert isinstance(iter_obj.items[3], SweepExpr)


def test_iteration_multiple_variables_validation():
    iter_obj: OpSequenceItem = TypeAdapter(OpSequenceItem).validate_python(
        {
            "for": {
                "var": ["i", "j", "k", "s"],
                "items": [
                    [0, 1, 2],
                    {"start": 3, "stop": 5, "step": 1},
                    {"start": 10, "stop": 20, "num": 3},
                    {"sweep": "s"},
                ],
                "axis": "ijks",
                "body": [],
            }
        }
    )
    assert isinstance(iter_obj, Iteration)
    assert iter_obj.var == [VariableRef("i"), VariableRef("j"), VariableRef("k"), VariableRef("s")]
    assert isinstance(iter_obj.items, list)
    assert len(iter_obj.items) == 4
    assert isinstance(iter_obj.items[0], np.ndarray)
    assert isinstance(iter_obj.items[1], Range)
    assert isinstance(iter_obj.items[2], LinSpace)
    assert isinstance(iter_obj.items[3], SweepExpr)


def test_iteration_multiple_variables_validate_json():
    iter_obj: OpSequenceItem = TypeAdapter(OpSequenceItem).validate_json(
        r"""{
            "for": {
                "var": ["i", "j", "k", "s"],
                "items": [
                    [0, 1, 2],
                    {"start": 3, "stop": 5, "step": 1},
                    {"start": 10, "stop": 20, "num": 3},
                    {"sweep": "s"}
                ],
                "axis": "ijks",
                "body": []
            }
        }"""
    )
    assert isinstance(iter_obj, Iteration)
    assert iter_obj.var == [VariableRef("i"), VariableRef("j"), VariableRef("k"), VariableRef("s")]
    assert isinstance(iter_obj.items, list)
    assert len(iter_obj.items) == 4
    assert isinstance(iter_obj.items[0], np.ndarray)
    assert issubclass(iter_obj.items[0].dtype.type, np.integer)
    assert isinstance(iter_obj.items[1], Range)
    assert isinstance(iter_obj.items[2], LinSpace)
    assert isinstance(iter_obj.items[3], SweepExpr)


def test_iteration_multiple_variables_serialize_json():
    iter_obj = Iteration(
        var=[VariableRef("i"), VariableRef("j"), VariableRef("k"), VariableRef("s")],
        items=[[0, 1, 2], Range(start=3, stop=5, step=1), LinSpace(start=10, stop=20, num=3), SweepExpr(sweep="s")],
        axis="ijks",
        body=OpSequence([]),
    )
    serialized = iter_obj.model_dump_json()
    assert serialized == (
        '{"for":{'
        + '"var":["i","j","k","s"],'
        + '"items":['
        + '[0,1,2],{"start":3,"stop":5,"step":1},'
        + '{"start":10,"stop":20,"num":3},'
        + '{"sweep":"s"}'
        + '],"axis":"ijks","body":[]}}'
    )


def test_a_zipped_loop_needs_an_axis():
    with pytest.raises(ValidationError, match="give it an 'axis'"):
        Iteration(var=[VariableRef("i"), VariableRef("j")], items=[[0, 1], [2, 3]], body=OpSequence([]))


def test_a_repeat_needs_a_var():
    with pytest.raises(ValidationError, match="A repeat loop needs a 'var'"):
        Repetition(count=3, body=OpSequence([]))  # type: ignore[call-arg]


def test_sequence_with_sweep_operations_round_trips_through_json():
    """A sequence carrying a ``sweep_decl``, a ``sweep_group`` and both loop forms over them.

    Matches plan section 15's declaration and loop wire forms literally: no ``sweep_decl:`` key repeated
    inside the group, ``LeanModel`` elision leaving out unset ``shape``/``limits``, and a bare
    ``{"sweep": ...}`` for both the single-var and the zipped-over-a-group loop.
    """
    sequence = OpSequence(
        [
            SweepDecl(name="vg", dtype="float", unit="mV"),
            SweepGroup(
                sweeps=[
                    SweepSpec(name="i_amp", dtype="float", unit="mV"),
                    SweepSpec(name="drive_freq", dtype="float", unit="MHz"),
                ]
            ),
            Iteration(var=VariableRef("v"), items=SweepExpr(sweep="vg"), body=OpSequence([])),
            Iteration(
                var=[VariableRef("a"), VariableRef("f")],
                items=[SweepExpr(sweep="i_amp"), SweepExpr(sweep="drive_freq")],
                axis="drive",
                body=OpSequence([]),
            ),
        ]
    )
    serialized = sequence.model_dump_json()
    assert serialized == (
        '[{"sweep_decl":{"name":"vg","dtype":"float","unit":"mV"}},'
        '{"sweep_group":{"sweeps":[{"name":"i_amp","dtype":"float","unit":"mV"},'
        '{"name":"drive_freq","dtype":"float","unit":"MHz"}]}},'
        '{"for":{"var":"v","items":{"sweep":"vg"},"body":[]}},'
        '{"for":{"var":["a","f"],"items":[{"sweep":"i_amp"},{"sweep":"drive_freq"}],"axis":"drive","body":[]}}]'
    )
    round_tripped = OpSequence.model_validate_json(serialized)
    assert round_tripped == sequence


def test_sequence_external_param_references_round_trip_without_degrading():
    """A VariableRef, PulseRef, and ExternalRef in external params keep their own type through JSON."""
    block = ExternalBlock(
        channels={"a": "ch1"},
        duration={"ns": 100},
        params={
            "var": VariableRef("x"),
            "pulse": PulseRef("p1"),
            "ext": ExternalRef("q0.f01"),
        },
    )
    seq = OpSequence([block])
    serialized = seq.model_dump_json()
    deserialized = OpSequence.model_validate_json(serialized)
    assert deserialized == seq

    restored = deserialized.items[0]
    assert isinstance(restored, ExternalBlock)
    params = restored.params
    assert params is not None
    assert isinstance(params["var"], VariableRef)
    assert isinstance(params["pulse"], PulseRef)
    assert isinstance(params["ext"], ExternalRef)


def test_sequence_with_expressions_round_trips_through_json():
    """A sequence with a widened field holding an Expression round-trips through JSON, not just model_dump."""
    count = BinaryExpr(binary_op="+", lhs=SymbolExpr(symbol=VariableRef("n")), rhs=LiteralExpr(value=1))
    predicate = CompareExpr(compare_op=">", lhs=SymbolExpr(symbol=VariableRef("x")), rhs=LiteralExpr(value=1))
    pulse = SquarePulse(duration={"ns": 100}, amplitude={"V": 1.0})
    play = Play(channel="ch1", pulse=pulse)

    rep = Repetition(var="i", count=count, body=OpSequence([play]))
    cond = Conditional(cond=predicate, body=OpSequence([play]))
    seq = OpSequence([rep, cond])

    dumped = seq.model_dump_json()
    restored = OpSequence.model_validate_json(dumped)
    assert restored == seq

    restored_rep = restored.items[0]
    assert isinstance(restored_rep, Repetition)
    assert isinstance(restored_rep.count, BinaryExpr)

    restored_cond = restored.items[1]
    assert isinstance(restored_cond, Conditional)
    assert isinstance(restored_cond.cond, CompareExpr)


def test_sequence_with_step_trigger_and_wait_for_trigger_round_trips():
    """A sequence combining a step pulse, a trigger pulse, and a wait-for-trigger round-trips through JSON."""
    step = Play(channel="plunger", pulse=StepPulse(duration=Duration(ns=100), amplitude=Amplitude(mV=150)))
    trigger = Play(channel="trig_out", pulse=DigitalTriggerPulse(duration=Duration(ns=100)))
    wait = WaitForTrigger(channel="trig_in")
    seq = OpSequence([step, trigger, wait])

    dumped = seq.model_dump_json()
    restored = OpSequence.model_validate_json(dumped)
    assert restored == seq

    assert isinstance(restored.items[0], Play)
    assert isinstance(restored.items[0].pulse, StepPulse)
    assert isinstance(restored.items[1], Play)
    assert isinstance(restored.items[1].pulse, DigitalTriggerPulse)
    assert isinstance(restored.items[2], WaitForTrigger)
