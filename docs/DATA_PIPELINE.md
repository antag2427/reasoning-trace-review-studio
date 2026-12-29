# Data Pipeline and Dataset Specification

## 1. Dataset source

Use GSM8K `main` as the first source candidate. The current Hugging Face dataset card describes approximately 8.5K grade-school maths word problems and identifies the `question` and `answer` string fields. Its current `main` configuration lists 7,473 training examples and 1,319 test examples; the card declares an MIT licence. Source checked on 2026-12-19: https://huggingface.co/datasets/openai/gsm8k and https://huggingface.co/datasets/openai/gsm8k/blob/main/README.md. Select 200 unique source problems and preserve their source split in metadata. Treat the source `answer` as a reference solution only; generate a separate trace from the configured local model and never substitute the dataset's reference answer for a model output. Preserve the applicable licence text and attribution notice with any redistributed sample. Re-check and pin the exact source revision and licence immediately before packaging. The dataset licence does not grant rights to the model, model weights or model-generated outputs; verify those separately. Record source name, revision/commit, split, retrieval date and licence in problem metadata.

## 2. Pipeline overview

```mermaid
flowchart TD
    SRC[Public maths dataset] --> VALID[Validate and normalise problems]
    VALID --> DB[(Problem records)]
    DB --> PROMPT[Build trace-generation prompt]
    PROMPT --> OLLAMA[Optional local Ollama model]
    OLLAMA --> RAW[Persist raw output and model metadata]
    RAW --> SPLIT[Step splitter]
    SPLIT --> REV[Trace revision and ordered steps]
    REV --> CHECK[Checker run]
    REV --> ANNO[Human annotation]
    ANNO --> RES[Agreement / adjudication]
    CHECK --> EXP[Versioned dataset export]
    RES --> EXP
```

## 3. Problem input format

Recommended problem JSON object:

```json
{
  "source_namespace": "gsm8k:main",
  "external_id": "gsm8k-train-00001",
  "question": "A shop has ...",
  "reference_answer": "...",
  "source_name": "GSM8K",
  "source_license": "verify-before-use",
  "metadata": {"split": "train"}
}
```

Required: `question`. Optional: `source_namespace`, `external_id`, `reference_answer`, `source_name`, `source_license`, `source_revision`, `metadata`. The app assigns its own UUID `id`; preserve an external source identifier separately. When both namespace and external ID are present, the pair is unique.

## 4. Trace input format

```json
{
  "source_namespace": "local-generation:qwen3",
  "external_id": "trace-qwen3-00001",
  "problem_source_namespace": "gsm8k:main",
  "problem_external_id": "gsm8k-train-00001",
  "model_name": "configured-local-model",
  "model_version": null,
  "generation_source": "imported",
  "raw_trace": "Step 1 ...\nStep 2 ...",
  "generation_metadata": {
    "temperature": 0.2,
    "prompt_version": "math-trace-v1"
  }
}
```

A trace must resolve to an existing problem by internal ID or by the unique `(source_namespace, problem_external_id)` pair, or include a valid embedded problem object. Do not guess links when an identifier is ambiguous. The trace's own `external_id` is scoped by its trace source namespace and is separately unique.

## 5. Import formats

First release supports:
- A JSON array of problem objects or trace objects.
- JSONL where each line is one problem or trace object.
- The application's canonical versioned dataset JSONL export.

A JSON file is one array of a single entity type (problems or traces); mixed entity types use the canonical JSONL format. Import preview must identify the selected entity type and schema version before persistence.

Provide example templates in the eventual README. CSV, spreadsheet parsing and arbitrary inferred schemas are not required by the brief.

## 6. Import validation and duplicate handling

For each import:
1. Enforce maximum upload bytes and line count.
2. Decode UTF-8 safely; report line numbers for invalid records.
3. Validate each record with Pydantic schemas.
4. Validate required references and enum values.
5. Check duplicate external IDs within the upload and against existing records.
6. Present or return a summary of valid, invalid, duplicate and unresolved-reference records.
7. Persist valid records in short transactions; do not leave partial orphan relationships.
8. Record job status and a bounded error report. The source upload is staged on the persistent app volume using an opaque key; the database stores the key and progress cursor, not a user-visible filesystem path. A single database-backed worker resumes interrupted import/export jobs from the last committed record boundary.

Duplicate policy:
- Same external source ID and same source identity: treat as duplicate and skip by default.
- Same external ID but different content: report conflict; never silently overwrite.
- Canonical dataset import with preserved UUIDs: use dataset import identity/idempotency rules and explicit conflict handling.

## 7. Trace-generation design

Generation is optional and performed by an explicit job/script through Ollama.

Store:
- problem ID;
- model tag/name and reported version where available;
- prompt template version;
- generation parameters;
- request timestamp;
- raw response;
- completion/error status.

Prompt instructions should request a clear, numbered or paragraph-separated worked solution and final answer. Do not request private chain-of-thought or claim that generated text is faithful internal reasoning. It is a generated solution trace for external evaluation.

Generation process:
1. Select eligible problems and persist the immutable job configuration plus one `generation_job_items` row per selected problem.
2. Submit one request at a time or with a small configurable concurrency limit.
3. Save each successful raw output immediately.
4. Record failures per problem and continue where safe.
5. Avoid duplicate outputs using a deterministic job/problem/model/config key.
6. Support resuming incomplete jobs.
7. Create an initial trace revision using the splitter version active at generation time.
8. Commit the trace and mark its job item `succeeded` in one transaction; after restart, resume only pending/failed items and never regenerate succeeded items.

The product target is approximately 200 distinct successful traces generated from the selected public problem set using a configured local open-weight model. The implementation report must state the actual successful count, failed count, skipped count, model tag/reported version, prompt version and generation parameters. Do not pad the dataset with duplicates to reach the target. Begin first-review labelling as soon as the Phase 2 annotation workflow is verified; do not defer the full labelling effort to final packaging. The project planning target is at least 30 of the 100 human-labelled traces receiving a genuine second independent review, subject to recruiting a second person in time. This is an operational planning target, not a claim of statistical power; report the actual count and interpret agreement as pilot evidence. The final submission separately requires at least 100 distinct traces to carry genuine human labels.

## 8. Step splitting

Start with deterministic rules: numbered/bulleted lines, paragraph boundaries and common step markers. Preserve order and text. The splitter emits confidence/diagnostic information for ambiguous cases and never claims semantic correctness. Reviewers can edit the generated step list. Splitter version is attached to the trace revision.

## 9. Canonical export JSONL (Phase 6 implementation)

The application exports one UTF-8 JSONL file. The first line is a `manifest` record. Subsequent lines are typed records:

1. `reviewer_identity`: one record per user identity referenced by exported assignments, annotation authors, adjudicators, resolution-history actors or trace-revision editors. It contains an opaque stable ID, export label and role only. It never contains username, password hash, session or secret.
2. `trace_revision`: one record per immutable trace revision. It contains source IDs for the problem, trace and revision; the problem and trace metadata; revision metadata; ordered steps with original step IDs; reviewer slots and current annotation state; append-only annotation history; checker runs/results; and adjudication plus resolution history. A problem shared by multiple traces is repeated in each bundle but restored idempotently by its original ID.

Manifest fields include `dataset_name`, `dataset_version`, integer `schema_version`, `release_id`, export time/label, `record_count`, `content_sha256` and identity policy. The canonical body is the UTF-8 concatenation of canonical JSON data lines, each terminated by a newline. The SHA-256 digest covers all data lines after the manifest. `dataset_version` is content-addressed as `1.0.0+sha256.<first 12 digest hex characters>`; `schema_version` is `1`. The release ID distinguishes exported release instances, while the digest/version identify identical content.

The implementation currently exports all persisted trace revisions and their related records; it does not expose a user-defined filtering UI. Credentials and login usernames are excluded.

## 10. Import and round-trip semantics

The importer validates UTF-8, manifest identity/version, record count, JSON nesting depth, line/upload limits, typed record shapes, reviewer slots, submitted-label completeness, step references, checker-result references and SHA-256 before restoring any operational data. It then restores exact IDs and relationships for problems, traces, revisions, steps, reviewer identities, assignments, annotations and history, checker runs/results, and resolutions/history in one transaction. It also stores an immutable copy of every imported record and its manifest in the dataset release archive.

Imported reviewer identities are represented as inactive `external_identity` user rows with no password hash. They preserve attribution and foreign keys but cannot authenticate; the login route rejects external identities. Existing local accounts are never overwritten: an identity collision with mismatching role or export label is a conflict. The importer is idempotent for the same release ID and digest. A release ID reused with different content, or an entity ID reused with different content, is rejected; existing records are never silently overwritten. A failed restore is rolled back as a whole.

The admin UI exposes JSONL export/import, an imported-release list and re-download of archived releases. Archive tables are protected by SQLite update/delete triggers; downgrade is blocked while imported releases exist.

## 11. Versioning

- Application version is maintained in `pyproject.toml` and application settings.
- Dataset content version is content-addressed (`1.0.0+sha256.<12 hex>`). A content change produces a different dataset version.
- Dataset schema version is integer `1`; a change to record structure or interpretation requires a schema-version increment and compatible importer behaviour.
- Each exported file has a unique `release_id`, even when its content matches a previous release. Identical re-import of the same release ID/digest is idempotent.

## 12. Findings report source data

The final findings report must be generated from actual labelled records and include dataset composition, model mix, annotation counts, error categories, agreement cohort sizes and checker performance. Include limitations and missingness. Do not manufacture human labels or claim independent review unless a second human completed it.
