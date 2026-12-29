import pytest
from pydantic import ValidationError

from app.schemas import GenerationJobCreate, ProblemCreate, TraceCreate


def test_metadata_object_depth_and_size_limits():
    nested = current = {}
    for _ in range(34):
        child = {}; current["next"] = child; current = child
    with pytest.raises(ValidationError, match="nesting limit"):
        ProblemCreate(question="A question?", metadata=nested)
    with pytest.raises(ValidationError, match="1048576-byte limit"):
        ProblemCreate(question="A question?", metadata={"payload": "x" * (1024 * 1024)})


def test_generation_parameters_are_allowlisted_and_typed():
    with pytest.raises(ValidationError, match="Unsupported generation parameter"):
        GenerationJobCreate(problem_ids=["p1"], model_tag="m", parameters={"num_ctx": 99999})
    with pytest.raises(ValidationError, match="must be an integer"):
        GenerationJobCreate(problem_ids=["p1"], model_tag="m", parameters={"top_k": 10.5})
    with pytest.raises(ValidationError, match="repeat_penalty"):
        GenerationJobCreate(problem_ids=["p1"], model_tag="m", parameters={"repeat_penalty": 5})


def test_trace_generation_metadata_is_limited():
    nested = current = {}
    for _ in range(34):
        child = {}; current["next"] = child; current = child
    with pytest.raises(ValidationError, match="nesting limit"):
        TraceCreate(problem_id="p", model_name="m", raw_trace="A trace", generation_metadata=nested)
