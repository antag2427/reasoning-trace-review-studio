import json
from dataclasses import dataclass, field

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Problem, Trace
from app.schemas import ProblemCreate, TraceCreate
from app.services import ConflictError, NotFoundError, create_problem, create_trace, resolve_problem


@dataclass
class ImportReport:
    accepted: int = 0
    rejected: int = 0
    duplicates: int = 0
    unresolved: int = 0
    conflicts: int = 0
    errors: list[dict] = field(default_factory=list)

MAX_JSONL_LINE_BYTES = get_settings().max_jsonl_line_bytes
MAX_JSON_DEPTH = get_settings().max_json_depth


def _check_json_depth(text: str, maximum: int = MAX_JSON_DEPTH) -> None:
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped: escaped = False
            elif char == "\\": escaped = True
            elif char == '"': in_string = False
            continue
        if char == '"': in_string = True
        elif char in "[{":
            depth += 1
            if depth > maximum: raise ValueError(f"JSON nesting depth exceeds the {maximum}-level limit.")
        elif char in "]}": depth -= 1


def _record_size_ok(item: object) -> bool:
    try: return len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= MAX_JSONL_LINE_BYTES
    except (TypeError, ValueError): return False


def decode_records(raw: bytes) -> list[tuple[int, dict]]:
    settings = get_settings()
    if len(raw) > settings.max_upload_bytes:
        raise ValueError(f"Upload exceeds the {settings.max_upload_bytes}-byte limit.")
    try: text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc: raise ValueError("Upload must be valid UTF-8.") from exc
    if not text.strip(): raise ValueError("Upload is empty.")
    if text.lstrip().startswith("["):
        _check_json_depth(text)
        payload = json.loads(text)
        if not isinstance(payload, list): raise ValueError("JSON import must be an array.")
        records = [(i + 1, item if _record_size_ok(item) else {"__invalid_json__": f"Record exceeds the {MAX_JSONL_LINE_BYTES}-byte record limit."}) for i, item in enumerate(payload)]
    else:
        records = []
        for line_no, line in enumerate(text.splitlines(), 1):
            if not line.strip(): continue
            if len(line.encode("utf-8")) > MAX_JSONL_LINE_BYTES:
                records.append((line_no, {"__invalid_json__": f"JSONL line exceeds the {MAX_JSONL_LINE_BYTES}-byte line limit."}))
                continue
            try:
                _check_json_depth(line)
                records.append((line_no, json.loads(line)))
            except (json.JSONDecodeError, ValueError, RecursionError) as exc:
                records.append((line_no, {"__invalid_json__": str(exc)[:200]}))
    if len(records) > settings.max_import_records:
        raise ValueError(f"Import exceeds the {settings.max_import_records}-record limit.")
    return records


def _same_metadata(stored: str, incoming: dict) -> bool:
    # Older release imports used compact JSON. Ignore spacing, preserving JSON types.
    return json.dumps(json.loads(stored), sort_keys=True) == json.dumps(incoming, sort_keys=True)


def import_problems(db: Session, raw: bytes) -> ImportReport:
    report = ImportReport()
    records = decode_records(raw)
    for line_no, item in records:
        try:
            if not isinstance(item, dict): raise TypeError("Record must be a JSON object.")
            if "__invalid_json__" in item: raise ValueError(item["__invalid_json__"])
            data = ProblemCreate.model_validate(item)
            create_problem(db, data); report.accepted += 1
        except ConflictError:
            existing = None
            if data.source_namespace and data.external_id:
                existing = db.scalar(select(Problem).where(Problem.source_namespace == data.source_namespace, Problem.external_id == data.external_id))
            same_content = existing and existing.question == data.question and existing.reference_answer == data.reference_answer
            same_metadata = existing and existing.source_name == data.source_name and existing.source_license == data.source_license and existing.source_revision == data.source_revision and _same_metadata(existing.metadata_json, data.metadata)
            if same_content and same_metadata:
                report.duplicates += 1
            else:
                report.conflicts += 1
                report.errors.append({"line": line_no, "issue": "Source ID already exists with different content; existing record was not changed."})
        except (ValidationError, ValueError, TypeError) as exc:
            db.rollback(); report.rejected += 1
            report.errors.append({"line": line_no, "issue": str(exc)[:500]})
    return report


def import_traces(db: Session, raw: bytes) -> ImportReport:
    report = ImportReport()
    records = decode_records(raw)
    for line_no, item in records:
        try:
            if not isinstance(item, dict): raise TypeError("Record must be a JSON object.")
            if "__invalid_json__" in item: raise ValueError(item["__invalid_json__"])
            data = TraceCreate.model_validate(item)
            create_trace(db, data); report.accepted += 1
        except NotFoundError as exc:
            db.rollback(); report.rejected += 1; report.unresolved += 1
            report.errors.append({"line": line_no, "issue": str(exc)})
        except ConflictError:
            existing = None
            if data.source_namespace and data.external_id:
                existing = db.scalar(select(Trace).where(Trace.source_namespace == data.source_namespace, Trace.external_id == data.external_id))
            elif data.generation_key:
                existing = db.scalar(select(Trace).where(Trace.generation_key == data.generation_key))
            same_trace = existing and existing.original_trace_text == data.raw_trace and existing.model_name == data.model_name
            same_provenance = existing and existing.model_version == data.model_version and existing.generation_source == data.generation_source and _same_metadata(existing.generation_metadata_json, data.generation_metadata)
            same_identity = (existing and existing.problem_id == resolve_problem(db, data).id
                             and existing.source_namespace == data.source_namespace
                             and existing.external_id == data.external_id
                             and existing.generation_key == data.generation_key)
            if same_trace and same_provenance and same_identity:
                report.duplicates += 1
            else:
                report.conflicts += 1
                report.errors.append({"line": line_no, "issue": "Trace identity already exists with different content; existing trace was not changed."})
        except (ValidationError, ValueError, TypeError) as exc:
            db.rollback(); report.rejected += 1
            report.errors.append({"line": line_no, "issue": str(exc)[:500]})
    return report
