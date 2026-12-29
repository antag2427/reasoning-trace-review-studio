import pytest

from app.splitter import split_trace


def test_numbered_steps_are_split_and_markers_removed():
    result = split_trace("Step 1: Calculate 3 + 4 = 7.\n2) State the answer.")
    assert result.steps == ["Calculate 3 + 4 = 7.", "State the answer."]
    assert result.confidence == "high"


def test_paragraphs_are_preserved_in_order():
    result = split_trace("First calculate the total.\n\nThen divide by two.")
    assert result.steps == ["First calculate the total.", "Then divide by two."]
    assert result.method == "paragraphs"


def test_sentence_fallback_is_disclosed_as_low_confidence():
    result = split_trace("Add 2 and 3. Then write 5 as the answer.")
    assert result.steps == ["Add 2 and 3.", "Then write 5 as the answer."]
    assert result.confidence == "low"
    assert result.diagnostics


def test_empty_trace_rejected():
    with pytest.raises(ValueError): split_trace("  \n ")
