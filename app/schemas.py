import json

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import get_settings


def _validate_json_object(value: dict, label: str, max_bytes: int | None = None, max_depth: int | None = None) -> dict:
    settings = get_settings()
    max_bytes = max_bytes or settings.max_metadata_bytes
    max_depth = max_depth or settings.max_json_depth
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"{label} must contain valid JSON values.") from exc
    if len(encoded) > max_bytes: raise ValueError(f"{label} exceeds the {max_bytes}-byte limit.")
    stack = [(value, 1)]
    while stack:
        node, level = stack.pop()
        if level > max_depth: raise ValueError(f"{label} exceeds the {max_depth}-level nesting limit.")
        if isinstance(node, dict): stack.extend((child, level + 1) for child in node.values())
        elif isinstance(node, list): stack.extend((child, level + 1) for child in node)
    return value


class ProblemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_namespace: str | None = Field(default=None, max_length=120)
    external_id: str | None = Field(default=None, max_length=160)
    question: str = Field(min_length=1, max_length=get_settings().max_question_chars)
    reference_answer: str | None = Field(default=None, max_length=get_settings().max_trace_chars)
    source_name: str | None = Field(default=None, max_length=160)
    source_license: str | None = Field(default=None, max_length=160)
    source_revision: str | None = Field(default=None, max_length=160)
    metadata: dict = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value):
        return _validate_json_object(value, "metadata")

    @field_validator("question")
    @classmethod
    def question_nonblank(cls, value):
        if not value.strip(): raise ValueError("Question must not be blank.")
        return value


class TraceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_id: str | None = None
    problem_source_namespace: str | None = Field(default=None, max_length=120)
    problem_external_id: str | None = Field(default=None, max_length=160)
    source_namespace: str | None = Field(default=None, max_length=120)
    external_id: str | None = Field(default=None, max_length=160)
    generation_key: str | None = Field(default=None, max_length=256)
    model_name: str = Field(min_length=1, max_length=160)
    model_version: str | None = Field(default=None, max_length=160)
    generation_source: str = Field(default="imported", max_length=40)
    raw_trace: str = Field(min_length=1, max_length=get_settings().max_trace_chars)
    generation_metadata: dict = Field(default_factory=dict)

    @field_validator("model_name")
    @classmethod
    def model_name_nonblank(cls, value):
        value = value.strip()
        if not value: raise ValueError("model_name must not be blank.")
        return value

    @field_validator("generation_metadata")
    @classmethod
    def validate_generation_metadata(cls, value):
        return _validate_json_object(value, "generation_metadata")

    @field_validator("raw_trace")
    @classmethod
    def trace_nonblank(cls, value):
        if not value.strip(): raise ValueError("Trace text must not be blank.")
        return value


class RevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_current_revision_id: str
    steps: list[str] = Field(min_length=1, max_length=get_settings().max_steps_per_revision)
    edit_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("steps")
    @classmethod
    def validate_steps(cls, steps):
        if any(not isinstance(s, str) or not s.strip() or len(s) > 20_000 for s in steps):
            raise ValueError("Every step must contain 1–20,000 non-whitespace characters.")
        return [s.strip() for s in steps]


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(default="annotator")

    @field_validator("username")
    @classmethod
    def normalise_username(cls, value):
        value = value.strip().lower()
        if not value or any(ch.isspace() for ch in value): raise ValueError("Username cannot contain whitespace.")
        return value

    @field_validator("role")
    @classmethod
    def valid_role(cls, value):
        if value not in {"admin", "annotator", "adjudicator"}: raise ValueError("Role must be admin, annotator or adjudicator.")
        return value


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str | None = None
    is_active: bool | None = None

    @field_validator("role")
    @classmethod
    def valid_role(cls, value):
        if value is not None and value not in {"admin", "annotator", "adjudicator"}: raise ValueError("Role must be admin, annotator or adjudicator.")
        return value


class GenerationJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problem_ids: list[str] = Field(min_length=1, max_length=500)
    model_tag: str = Field(min_length=1, max_length=160)
    prompt_version: str = Field(default="math-trace-v1", min_length=1, max_length=80)
    parameters: dict = Field(default_factory=lambda: {"temperature": 0.2, "num_predict": 1024})

    @field_validator("model_tag", "prompt_version")
    @classmethod
    def nonblank_generation_text(cls, value):
        value = value.strip()
        if not value: raise ValueError("Generation model tag and prompt version must not be blank.")
        return value

    @field_validator("problem_ids")
    @classmethod
    def unique_problem_ids(cls, values):
        if any(not value.strip() for value in values): raise ValueError("problem_ids cannot contain blank IDs.")
        if len(values) != len(set(values)): raise ValueError("problem_ids must not contain duplicates.")
        return values

    @field_validator("parameters")
    @classmethod
    def safe_parameters(cls, values):
        allowed = {"temperature", "top_p", "top_k", "num_predict", "seed", "repeat_penalty"}
        if set(values) - allowed: raise ValueError("Unsupported generation parameter.")
        for key, value in values.items():
            numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not numeric: raise ValueError(f"{key} must be numeric.")
        if "temperature" in values and not 0 <= values["temperature"] <= 2: raise ValueError("temperature must be between 0 and 2.")
        if "top_p" in values and not 0 < values["top_p"] <= 1: raise ValueError("top_p must be greater than 0 and at most 1.")
        for key in ("top_k", "num_predict", "seed"):
            if key in values and not isinstance(values[key], int): raise ValueError(f"{key} must be an integer.")
        if "top_k" in values and not 1 <= values["top_k"] <= 200: raise ValueError("top_k must be between 1 and 200.")
        if "num_predict" in values and not 1 <= values["num_predict"] <= 8192: raise ValueError("num_predict must be between 1 and 8192.")
        if "seed" in values and not 0 <= values["seed"] <= 2**31 - 1: raise ValueError("seed is outside the supported range.")
        if "repeat_penalty" in values and not 0.5 <= values["repeat_penalty"] <= 2.0: raise ValueError("repeat_penalty must be between 0.5 and 2.0.")
        return values


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_password: str = Field(min_length=12, max_length=256)


class ProblemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_name: str | None = Field(default=None, max_length=160)
    source_license: str | None = Field(default=None, max_length=160)
    source_revision: str | None = Field(default=None, max_length=160)
    metadata: dict | None = None

    @field_validator("metadata")
    @classmethod
    def validate_update_metadata(cls, value):
        return _validate_json_object(value, "metadata") if value is not None else value

from typing import Literal

from pydantic import field_validator, model_validator

AnnotationOutcome = Literal["wrong_step", "no_error", "unclear", "unannotatable"]
ErrorCategory = Literal["arithmetic", "unit", "logic", "misread"]

class AnnotationDraftInput(BaseModel):
    outcome: AnnotationOutcome | None = None
    first_wrong_step_id: str | None = None
    error_category: ErrorCategory | None = None
    review_note: str | None = None
    expected_version: int | None = None
    idempotency_key: str | None = None

    @field_validator("review_note")
    @classmethod
    def note_limit(cls, value):
        if value is not None and len(value) > 5000:
            raise ValueError("Review note must be 5,000 characters or fewer.")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def key_limit(cls, value):
        if value is not None and (not value.strip() or len(value) > 100):
            raise ValueError("Idempotency key must contain 1–100 characters.")
        return value

    @model_validator(mode="after")
    def validate_fields(self):
        if self.outcome == "wrong_step":
            # Drafts may be incomplete; definitive submission validates both fields server-side.
            pass
        elif self.outcome in ("no_error", "unclear", "unannotatable"):
            if self.first_wrong_step_id is not None or self.error_category is not None:
                raise ValueError("This outcome cannot include a step or error category.")
        elif self.first_wrong_step_id is not None or self.error_category is not None:
            raise ValueError("Select Wrong Step before choosing a step or category.")
        if self.expected_version is not None and self.expected_version < 1:
            raise ValueError("Expected version must be positive.")
        return self

class AnnotationSubmitInput(BaseModel):
    expected_version: int
    idempotency_key: str

    @field_validator("idempotency_key")
    @classmethod
    def key_limit(cls, value):
        if not value.strip() or len(value) > 100:
            raise ValueError("Idempotency key must contain 1–100 characters.")
        return value


class ReviewAssignmentInput(BaseModel):
    reviewer_user_ids: list[str] = Field(min_length=1, max_length=2)

    @field_validator("reviewer_user_ids")
    @classmethod
    def distinct_reviewers(cls, values):
        if len(values) != len(set(values)) or any(not v.strip() for v in values):
            raise ValueError("Reviewer IDs must be non-empty and distinct.")
        return values


class ResolutionInput(BaseModel):
    outcome: Literal["wrong_step", "no_error"]
    first_wrong_step_id: str | None = None
    error_category: Literal["arithmetic", "unit", "logic", "misread"] | None = None
    rationale: str = Field(min_length=1, max_length=5000)
    change_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("rationale")
    @classmethod
    def rationale_not_blank(cls, value):
        if not value.strip(): raise ValueError("Rationale cannot be blank.")
        return value.strip()

    @field_validator("change_reason")
    @classmethod
    def reason_not_blank(cls, value):
        if value is not None and not value.strip(): raise ValueError("Change reason cannot be blank.")
        return value.strip() if value is not None else None
