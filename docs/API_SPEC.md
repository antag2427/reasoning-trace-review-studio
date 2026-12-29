# API Specification

**Status:** Planned contracts for implementation; no endpoints are implemented in Phase 0.  
**Base path:** `/api/v1` for JSON API routes. Server-rendered page routes may exist outside this prefix.

## 1. Contract conventions

- JSON request and response bodies use `application/json`.
- IDs are UUID strings.
- Timestamps are UTC ISO-8601 strings.
- Paginated collection responses use `{ "items": [], "total": 0, "limit": 50, "offset": 0 }`.
- Mutating requests require an authenticated session and CSRF protection when cookie-authenticated.
- Validation errors use HTTP 422 with field-level details.
- Unauthenticated requests return 401; forbidden role/action returns 403; missing resources return 404; state conflicts return 409.
- Unexpected server errors return a generic message and correlation ID; full details stay in logs.
- Large imports use upload limits and return an import-job report.

## 2. Common response shapes

**Phase 1 route note:** The browser form uses `POST /auth/login` with form encoding. The JSON API alias is `POST /api/v1/auth/login`; JSON logout is `POST /api/v1/auth/logout`. Both API aliases use the same signed session cookie and CSRF contract. Password reset accepts `{ "new_password": "..." }` as JSON. The `GET /api/v1/jobs/{job_id}` endpoint returns either an import-job report or generation-job progress based on the ID.

### Error

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "The trace record is invalid.",
    "details": [{"field": "problem_id", "issue": "Unknown problem ID."}],
    "request_id": "uuid"
  }
}
```

### Annotation label

```json
{
  "outcome": "wrong_step",
  "first_wrong_step_id": "uuid-of-step-in-this-revision",
  "error_type": "arithmetic",
  "review_note": null
}
```

`outcome` is one of `wrong_step`, `no_error`, `unclear`, `unannotatable`. `error_type` is one of `arithmetic`, `unit`, `logic`, `misread`, and is required only for `wrong_step`.

## 3. Endpoint catalogue

### Authentication and users

| Method | Path | Purpose | Access |
|---|---|---|---|
| POST | `/auth/login` | Validate credentials and create session | Public |
| POST | `/auth/logout` | End current session | Authenticated |
| GET | `/auth/me` | Return current user and role | Authenticated |
| GET | `/users` | List users | Admin |
| POST | `/users` | Create annotator/adjudicator/admin | Admin |
| PATCH | `/users/{user_id}` | Update role or active status | Admin |
| POST | `/users/{user_id}/reset-password` | Set a new password through an authenticated admin workflow | Admin |

Passwords are never returned. Bootstrap of the first admin is performed through a one-time CLI workflow, not a public API. Signed session cookies carry the user's `session_version`, which is checked against the database on authenticated requests; password reset increments that version to revoke all earlier sessions. Logout expires the current cookie. Cookie-authenticated mutations require CSRF validation.

### Problems and traces

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/problems` | Search/list problems | Authenticated |
| POST | `/problems` | Create one problem | Admin |
| GET | `/problems/{problem_id}` | Retrieve problem and metadata | Authenticated |
| PATCH | `/problems/{problem_id}` | Correct permitted problem metadata | Admin |
| GET | `/traces` | Filter traces by model, problem and review status | Authenticated |
| POST | `/traces` | Create/import one trace and initial revision | Admin |
| GET | `/traces/{trace_id}` | Retrieve trace metadata and current revision | Authenticated |
| GET | `/traces/{trace_id}/revisions` | List trace revisions | Authenticated |
| POST | `/traces/{trace_id}/revisions` | Create a new step revision | Admin or authorised editor |
| GET | `/revisions/{revision_id}/steps` | Retrieve ordered steps | Authenticated |

Trace external IDs are scoped to a documented source namespace. A successful structural edit creates a new revision and updates the trace's current-revision pointer transactionally.


For cookie security, use an HTTP-only signed cookie with a finite expiry, SameSite=Lax (or stricter where compatible), Secure on HTTPS and a CSRF token for state-changing requests. The signature alone is not sufficient for revocation: every request validates the included `session_version` against the current local user row.

The API must never mutate a committed trace revision in place. A step edit is submitted as a new revision through `POST /traces/{trace_id}/revisions`; the request includes the complete ordered step list and an optional edit reason. The previous revision remains immutable.

### Import and generation

| Method | Path | Purpose | Access |
|---|---|---|---|
| POST | `/api/v1/imports/problems` | Upload problem JSON/JSONL | Admin |
| POST | `/api/v1/imports/traces` | Upload trace JSON/JSONL | Admin |
| GET | `/api/v1/jobs/{job_id}` | Inspect import/generation job | Initiator or Admin |
| POST | `/api/v1/generation/jobs` | Start optional Ollama generation job | Admin |
| POST | `/api/v1/generation/jobs/{job_id}/resume` | Resume failed/incomplete generation | Admin |

Import endpoints return or create a job with accepted, rejected, duplicate and unresolved-reference counts. Import policy is record-level validation with atomic persistence per valid record; the response must clearly state whether the operation completed fully or with errors.

### Review assignments

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/review-assignments/mine` | List the current annotator's assigned traces and statuses | Annotator/Admin |
| GET | `/revisions/{revision_id}/review-assignments` | Inspect reviewer slots/statuses without exposing labels | Admin/Adjudicator |
| POST | `/revisions/{revision_id}/review-assignments` | Assign one or two distinct reviewers to slots 1 and 2 | Admin |
| PATCH | `/review-assignments/{assignment_id}` | Mark own assignment in progress; admin may cancel an assignment under audit | Assigned user/Admin |

A trace revision can have at most two active reviewer slots. Agreement is eligible only when both distinct assigned reviewers have submitted definitive labels. Assignment state, not a guess based on annotation counts, drives pending-review dashboard counts.

### Annotation

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/revisions/{revision_id}/annotation-workspace` | Retrieve problem, steps, model metadata, permitted checker results and current user's annotation | Authenticated annotator |
| PUT | `/revisions/{revision_id}/my-annotation` | Save/update current user's draft annotation | Annotator |
| POST | `/revisions/{revision_id}/my-annotation/submit` | Validate and submit current user's annotation | Annotator |
| GET | `/revisions/{revision_id}/annotation-status` | Return review counts/status without exposing the other label prematurely | Authenticated |
| GET | `/annotations/{annotation_id}/history` | Retrieve own history; adjudicator/admin may inspect when needed | Owner or authorised reviewer |

A user's annotation is unique per assigned trace revision. Submitting validates cross-field rules and creates an immutable annotation history snapshot. A second reviewer cannot read another submitted label through the annotation workspace before their own submission. Agreement and adjudication must refer to the exact current submitted annotation snapshot IDs, not merely the mutable current annotation rows.

### Checker

| Method | Path | Purpose | Access |
|---|---|---|---|
| POST | `/revisions/{revision_id}/checker-runs` | Run arithmetic and unit checkers | Authenticated reviewer or Admin |
| GET | `/checker-runs/{run_id}` | Retrieve run status/results | Authenticated |
| GET | `/revisions/{revision_id}/checker-results` | Retrieve latest or selected checker results | Authenticated |

Checker calls are bounded and synchronous for one immutable trace revision. The first release does not create an asynchronous checker job; oversized revisions are rejected with a clear validation response. Runs are deterministic for a given checker version/configuration and never mutate annotations.

### Agreement and resolution

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/agreement/summary` | Calculate agreement for an optional filter/cohort | Adjudicator/Admin |
| GET | `/agreement/disagreements` | List eligible disagreements | Adjudicator/Admin |
| GET | `/resolutions/{revision_id}` | Retrieve resolution status/details | Adjudicator/Admin; limited status for annotator |
| POST | `/resolutions/{revision_id}` | Create adjudicated label and rationale, citing the exact submitted annotation snapshots | Adjudicator/Admin |
| POST | `/resolutions/{revision_id}/revisions` | Record a correction/re-adjudication as a new append-only resolution revision | Adjudicator/Admin |

The resolution UI must show both source labels only after both reviewers have submitted. Resolution is separate from the annotation rows. The initial resolution and each correction must cite the two exact annotation history snapshot IDs. Corrections append a resolution revision; they do not overwrite resolution history. If either source annotation later changes, the existing resolution becomes stale and must not be used as checker ground truth until re-adjudicated.

### Project settings

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/settings/project` | Retrieve project-level reviewer/cohort settings | Admin |
| PATCH | `/settings/project` | Set or change the candidate/primary reviewer designation | Admin |

Changing the candidate reviewer changes the selected candidate-label cohort, but does not alter existing annotations. Record the designation in export metadata by opaque reviewer identity ID.

### Phase 5 analytics and project settings

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/api/v1/analytics/dashboard` | Operational totals, reviewer progress, agreement, model-wise distributions and separate checker evaluation cohorts | Authenticated |
| GET | `/api/v1/settings/project` | Read explicit candidate/primary reviewer designation | Admin |
| PATCH | `/api/v1/settings/project` | Set/clear candidate reviewer (`candidate_reviewer_user_id`, nullable) | Admin + CSRF |
| GET | `/settings/project` | Admin project settings page | Admin |

Checker metrics are step-level and cohort-specific. See `AGREEMENT_AND_EVALUATION.md` and `PHASE_5_DESIGN.md` for label semantics, downstream-step exclusions and undefined-denominator handling.

### Dashboard and exports

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/api/v1/analytics/dashboard` | Operational totals, reviewer progress, agreement, error distribution and checker cohort metrics | Authenticated |
| GET | `/api/v1/settings/project` | Candidate/primary reviewer designation | Admin |
| PATCH | `/api/v1/settings/project` | Update candidate/primary reviewer designation | Admin + CSRF |
| GET | `/health/live` | Process liveness | Public or internal |
| GET | `/health/ready` | Database readiness | Public or internal; no secrets |
| GET | `/status` | Sanitised operational status for the in-app status page | Admin |

The server-rendered status page is `GET /status` outside the `/api/v1` prefix and is admin-authenticated; it is a browser UI route rather than a JSON API endpoint. It shows application version, database readiness, sample-data availability and recent import/generation job outcomes. Optional Ollama connectivity is shown only when explicitly checked; no filesystem paths, environment variables, secrets or raw exception details are exposed.

The following browser route is outside the `/api/v1` JSON contract:

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/status` | Render the human-readable application status page | Admin |

## 4. Endpoint request/response contract matrix

All paths below are relative to `/api/v1` unless explicitly noted. `UUID` means a UUID string and timestamps are UTC ISO-8601 strings. All mutation responses include the created/updated entity or a job resource; they do not return a success message without the resulting state.

### 4.1 Authentication and users

| Operation | Request | Success response | Important validation/state rules |
|---|---|---|---|
| `POST /auth/login` | `{ "username": "reviewer", "password": "..." }` | `200 { "user": {"id": "UUID", "username": "reviewer", "role": "annotator"} }` plus HTTP-only signed session cookie whose claims include `user_id`, `session_version`, issue time and expiry | Generic 401 on failure; rate-limit repeated failures; never return password/hash. Reject external identity records and inactive accounts. |
| `POST /auth/logout` | No body | `204` and expired session cookie | Idempotent; clear the current browser session cookie. Account-wide invalidation uses `session_version` and is reserved for password reset/security revocation. |
| `GET /auth/me` | No body | `200 { "user": {"id": "UUID", "username": "reviewer", "role": "annotator"} }` | 401 without valid session. |
| `GET /users` | Query: `limit`, `offset`, optional `role`, `is_active` | Paginated user summaries; never include password hashes | Admin only. Exclude external identity records from login-account management by default. |
| `POST /users` | `{ "username": "reviewer2", "password": "...", "role": "annotator" }` | `201 { "id": "UUID", "username": "reviewer2", "role": "annotator", "is_active": true }` | Admin only; password is hashed immediately; enforce unique normalised username and password policy. |
| `PATCH /users/{user_id}` | `{ "role": "adjudicator", "is_active": true }` (partial fields) | Updated public user summary | Admin only; cannot convert an imported external identity into a login account through this route. Deactivation increments `session_version` and is enforced on every request, blocking existing sessions even if the account is later re-enabled. |
| `POST /users/{user_id}/reset-password` | `{ "new_password": "..." }` | `204` | Admin only; hash the new password, increment the target user's `session_version` transactionally and thereby invalidate all previously issued signed sessions for that account. |

### 4.2 Problems and traces

| Operation | Request | Success response | Important validation/state rules |
|---|---|---|---|
| `GET /problems` | Query: `q`, `source_namespace`, `limit`, `offset` | Paginated problem summaries | Authenticated; search is bounded and parameterised. |
| `POST /problems` | `{ "source_namespace": "gsm8k:main", "external_id": "...", "question": "...", "reference_answer": "...", "source_name": "GSM8K", "source_license": "MIT", "metadata": {} }` | `201` problem record | Admin only; unique source namespace/external ID; conflicting same external ID returns 409. |
| `GET /problems/{problem_id}` | No body | Full problem record | 404 if absent. |
| `PATCH /problems/{problem_id}` | Allowed metadata fields only (`source_name`, `source_license`, `source_revision`, validated `metadata`) | Updated metadata and unchanged source content | Admin only; `question` and `reference_answer` are immutable in the first release. Corrected source content is imported as a separately identified problem; do not overwrite it. |
| `GET /traces` | Query: `q`, `problem_id`, `model_name`, `review_status`, `limit`, `offset` | Paginated trace summaries including current revision and assignment/review status | Authenticated; `review_status` is derived from assignment and annotation records. |
| `POST /traces` | `{ "problem_id": "UUID", "source_namespace": "...", "external_id": "...", "model_name": "...", "model_version": null, "generation_source": "imported", "raw_trace": "...", "generation_metadata": {} }` | `201` trace with initial revision and steps | Admin only; references must resolve; creates trace, revision 1, steps and current-revision pointer transactionally. |
| `GET /traces/{trace_id}` | No body | Trace metadata, immutable original text and current revision summary | Authenticated; 404 if absent. |
| `GET /traces/{trace_id}/revisions` | No body | Ordered revision summaries | Authenticated; newest/current clearly identified. |
| `POST /traces/{trace_id}/revisions` | `{ "steps": [{"step_number": 1, "content": "..."}], "edit_reason": "Corrected split" }` | `201` new immutable revision and step records | Admin/authorised editor; require complete ordered list and current-revision precondition; stale edit returns 409. |
| `GET /revisions/{revision_id}/steps` | No body | Ordered step list with stable step IDs | Authenticated; read-only for committed revision. |

### 4.3 Imports, generation and jobs

| Operation | Request | Success response | Important validation/state rules |
|---|---|---|---|
| `POST /api/v1/imports/problems` | Multipart upload `file` containing JSON array or JSONL problem records | Import summary with job ID and accepted/rejected/duplicate/conflict counts | Admin only; enforce size/record limits. |
| `POST /api/v1/imports/traces` | Multipart upload `file` containing JSON array or JSONL trace records | Import summary with job ID and accepted/rejected/duplicate/conflict/unresolved counts | Admin only; unresolved or ambiguous problem references are reported, never guessed. |
| `GET /api/v1/jobs/{job_id}` | No body | Job status and safe summary | Initiator or Admin; never return raw secrets or unbounded input. |
| `POST /api/v1/generation/jobs` | `{ "problem_ids": ["UUID", "UUID"], "model_tag": "local-model-tag", "prompt_version": "math-trace-v1", "parameters": {"temperature": 0.2} }` | `202` generation-job reference | Admin only; Ollama must be configured; problem IDs must be unique; successful responses are persisted incrementally. |
| `POST /api/v1/generation/jobs/{job_id}/resume` | Optional `{ "retry_failed": true }` | `202` updated generation-job reference | Admin only; successful items are never regenerated. |

### 4.4 Annotation workspace and reviewer assignments

| Method | Path | Access / behaviour |
|---|---|---|
| `GET` | `/api/v1/annotation-queue/mine` | Annotator/Admin; own assignment-derived queue with pagination and completed filter. |
| `GET` | `/api/v1/revisions/{revision_id}/annotation-workspace` | Assigned annotator/Admin only; problem, trace, steps and own annotation; no peer label or reference answer. |
| `GET` | `/api/v1/revisions/{revision_id}/annotation-status` | Assigned annotator/Admin; own assignment status only. |
| `GET` | `/api/v1/revisions/{revision_id}/reference-answer` | Assigned annotator/Admin; only requested by the explicit reveal action; not included in general problem/trace APIs or workspace payload. |
| `PUT` | `/api/v1/revisions/{revision_id}/my-annotation` | Assigned reviewer + CSRF; saves own draft with expected version and idempotency key. |
| `POST` | `/api/v1/revisions/{revision_id}/my-annotation/submit` | Assigned reviewer + CSRF; only definitive `wrong_step` or `no_error`; creates append-only snapshot. |
| `GET` | `/api/v1/annotations/{annotation_id}/history` | Owner or adjudicator/Admin; ordered annotation history. |
| `POST` | `/api/v1/revisions/{revision_id}/review-assignments` | Admin + CSRF; assigns one or two distinct active local reviewers into slots 1 and 2. |
| `GET` | `/api/v1/review-assignments/mine` | Annotator/Admin; own review assignments only. |
| `POST` | `/api/v1/review-assignments/{assignment_id}/cancel` | Admin + CSRF; can cancel only before definitive submission; slot remains reserved. |

The first successful draft save establishes annotation ownership in Phase 2. Phase 4 assignments bind independent reviewers to distinct slots. Peer labels remain hidden from annotators; adjudicators/Admin can access the pair view only after review submissions are available.

### 4.5 Checker

| Method | Path | Access / behaviour |
|---|---|---|
| `POST` | `/api/v1/revisions/{revision_id}/checker-runs` | Assigned reviewer/Admin + CSRF; synchronously evaluates one immutable revision and persists versioned run/results. |
| `GET` | `/api/v1/revisions/{revision_id}/checker-results` | Assigned reviewer/Admin; latest run or selected run results; statuses are `flagged`, `clear`, `no_candidate` or `inconclusive`. |

The checker uses a restricted arithmetic parser and allowlisted unit conversions. It never evaluates arbitrary Python or modifies human annotations. Unsupported expressions are inconclusive.

### 4.6 Agreement and resolution

| Method | Path | Access / behaviour |
|---|---|---|
| `GET` | `/api/v1/agreement` | Adjudicator/Admin; agreement values, denominators, exclusions and workflow counts. |
| `GET` | `/api/v1/revisions/{revision_id}/review-pair` | Adjudicator/Admin; both exact submitted snapshots and reviewer notes for adjudication. |
| `POST` | `/api/v1/revisions/{revision_id}/resolution` | Adjudicator/Admin + CSRF; records or re-adjudicates a final `wrong_step`/`no_error` outcome with rationale and exact source snapshot IDs. Re-adjudication requires a change reason. |
| `GET` | `/api/v1/revisions/{revision_id}/resolution` | Adjudicator/Admin; current resolution and stale status. |
| `GET` | `/api/v1/revisions/{revision_id}/resolution/history` | Adjudicator/Admin; append-only resolution snapshots, actors, rationale and change reasons. |

Agreement uses only current definitive submissions from two distinct non-cancelled reviewer slots. Drafts, withdrawn states and non-definitive draft dispositions are excluded from definitive agreement and counted in workflow statistics. Resolution history does not mutate source reviewer annotations.

### 4.7 Dashboard, project settings and health

| Method | Path | Access / behaviour |
|---|---|---|
| `GET` | `/api/v1/analytics/dashboard` | Authenticated; operational counts, reviewer progress, model/category distributions, agreement and separate candidate/consensus checker cohorts. |
| `GET` | `/api/v1/settings/project` | Admin; candidate/primary reviewer setting. |
| `PATCH` | `/api/v1/settings/project` | Admin + CSRF; target must be an active local annotator/admin. |
| `GET` | `/health/live` | Public; liveness only. |
| `GET` | `/health/ready` | Public; database readiness only, no secrets or stack trace. |
| `GET` | `/status` | Admin-only rendered operational status page. |

Undefined metrics display as N/A. Cohorts below 30 eligible revisions display a low-sample warning. No placeholder performance values are generated.

### Phase 6 implemented dataset release endpoints

| Method | Path | Response | Rules |
|---|---|---|---|
| `GET` | `/api/v1/datasets/export` | Download `application/x-ndjson` JSONL release | Admin only; includes complete current trace-revision bundles and opaque reviewer identities; manifest includes content-addressed version and SHA-256 of canonical data lines. |
| `POST` | `/api/v1/datasets/import` | `{ release_id, status, record_count, schema_version, content_sha256 }` | Admin + CSRF; validate complete file before one-transaction restoration; reject checksum/version/reference/ID conflicts; imported identities are inactive non-login accounts. |
| `GET` | `/api/v1/datasets/releases` | `{ items: [...] }` | Admin only; list immutable imported release metadata. |
| `GET` | `/api/v1/datasets/releases/{release_id}/export` | Download archived JSONL | Admin only; verifies stored checksum before returning the exact archived release. |

The first line is a `manifest` record. Data records are `reviewer_identity`, optional `project_settings` and `trace_revision`. `dataset_version` is `1.0.0+sha256.<12 hex>` derived from the body digest; `schema_version` is integer `1`. The import is idempotent for the same release ID and digest. Existing entity IDs with different content cause a conflict and are not overwritten.

### 4.8 Server-rendered browser routes (outside `/api/v1`)

| Route | Access | Purpose |
|---|---|---|
| `/`, `/traces/{trace_id}` | Authenticated | Dashboard and trace detail. General trace detail does not render the reference answer. |
| `/login` | Public | Browser login form. |
| `/generate`, `/import` | Admin | Generation and import/dataset release management. |
| `/guide` | Authenticated | Read-only labelling guide. |
| `/annotation-queue`, `/annotate/{revision_id}` | Annotator/Admin with assignment | First-pass annotation queue and workspace. |
| `/review-queue` | Annotator/Admin | Own second-review assignment queue. |
| `/review-admin` | Admin | Reviewer assignment administration. |
| `/agreement`, `/adjudication/{revision_id}` | Adjudicator/Admin | Agreement report and adjudication workspace. |
| `/settings/project` | Admin | Candidate reviewer setting. |
| `/status` | Admin | Sanitised operational status. |


## 5. Key request examples

### Save a draft annotation

`PUT /api/v1/revisions/{revision_id}/my-annotation`

```json
{
  "expected_version": 1,
  "outcome": "wrong_step",
  "first_wrong_step_id": "9d8e4a10-0000-4000-8000-000000000001",
  "error_category": "arithmetic",
  "review_note": "The product is 15, not 18.",
  "idempotency_key": "draft-save-unique-key"
}
```

`expected_version` is `null` for the first draft. Drafts may be incomplete; definitive submission validates the required fields. A save after submission creates a new draft revision.

### Submit the saved annotation

`POST /api/v1/revisions/{revision_id}/my-annotation/submit`

```json
{
  "expected_version": 2,
  "idempotency_key": "submit-unique-key"
}
```

Only a valid `wrong_step` or `no_error` draft can be submitted. Retrying the same submission key is idempotent; a new submission requires a new draft.

### Create or update an adjudication resolution

`POST /api/v1/revisions/{revision_id}/resolution`

```json
{
  "outcome": "wrong_step",
  "first_wrong_step_id": "9d8e4a10-0000-4000-8000-000000000001",
  "error_category": "arithmetic",
  "rationale": "The first submitted calculation is incorrect.",
  "change_reason": null
}
```

`change_reason` is required when replacing an existing resolution. The server binds the resolution to the exact current submitted annotation snapshots.

## 6. Assignment request example

`POST /api/v1/revisions/{revision_id}/review-assignments`

```json
{
  "assignments": [
    {"annotator_user_id": "user-uuid-a", "review_slot": 1},
    {"annotator_user_id": "user-uuid-b", "review_slot": 2}
  ]
}
```

The service validates that the two accounts are distinct, active and permitted to annotate. Assignment slot uniqueness and a maximum of two slots per revision are enforced by the data model/service transaction.

## 7. Import API behaviour

Uploads must be staged on the persistent application volume before the job is accepted, size-limited and validated before database writes. The staged object is referenced by an opaque application-managed key in immutable job configuration; never expose internal filesystem paths via the API. A durable single-process worker claims queued jobs, records progress/heartbeat and resumes stale jobs after restart. Return a summary with `records_seen`, `created`, `updated`, `duplicates`, `rejected` and row-level error references. Do not echo unlimited raw input in error responses. The detailed import report may be downloaded by an authorised user.

## 8. API contract rules

- Pydantic schemas are the source of truth for request validation.
- OpenAPI output should be generated from FastAPI and checked against this document during implementation.
- Use consistent pagination and filtering conventions.
- Use 409 for state conflicts, such as submitting a second current annotation or modifying an obsolete revision.
- Use idempotency/deduplication for imports and export jobs where appropriate.
- Do not expose other annotator's hidden label before the current reviewer submits.
- Do not expose stack traces or internal paths to users.


## Phase 2 implemented API addendum

The Phase 2 routes are implemented in the FastAPI application and are the authoritative runtime paths:

- `GET /api/v1/annotation-queue/mine` — current user's eligible revisions and own drafts; supports bounded `limit`, `offset` and `completed` filtering.
- `GET /api/v1/revisions/{revision_id}/annotation-workspace` — problem, immutable revision metadata, ordered steps and only the current user's annotation.
- `GET /api/v1/revisions/{revision_id}/annotation-status` — current user's status only; hides another annotator's ownership/label.
- `PUT /api/v1/revisions/{revision_id}/my-annotation` — save own draft with `expected_version` and optional idempotency key.
- `POST /api/v1/revisions/{revision_id}/my-annotation/submit` — submit only a valid definitive label, with expected version and idempotency key.
- `GET /api/v1/annotations/{annotation_id}/history` — owner reads own history; admin/adjudicator may inspect under authorised audit policy.

Mutating routes require the existing CSRF header and authenticated session. Annotator identity is derived from the session, never client input. The first successful draft save establishes exclusive annotation ownership for that trace revision. A different annotator cannot read or mutate the row and receives 403. `wrong_step` drafts may be incomplete; submission requires a same-revision step and category. `no_error` requires null step/category. Unclear/unannotatable cannot be submitted. Optimistic version conflicts return 409. Exact same idempotency-key retries do not append duplicate snapshots. Reviewer-slot assignment endpoints remain Phase 4 and are not implemented in Phase 2.

## Phase 3 — Automatic checker

- `POST /api/v1/revisions/{revision_id}/checker-runs` — authenticated annotator/admin; CSRF required. Executes the deterministic arithmetic and unit pre-check for every step in the immutable revision, persists a new versioned run and result rows, and returns the run summary and findings. Each invocation creates a new run; previous runs remain queryable. Response explicitly states that human annotation is unchanged.
- `GET /api/v1/revisions/{revision_id}/checker-results` — authenticated annotator/admin; returns the latest completed run and its findings, or `{run: null, results: []}` when no run exists.

Checker result statuses are `flagged`, `clear`, `no_candidate`, and `inconclusive`. Findings include checker type/version via the run, step ID, candidate substring and offsets where available, parsed expression, asserted/calculated values, finding code, explanation and structured details. Checker findings are evidence only and never submit, preselect, or modify a human label.


## Phase 4 reviewer workflow endpoints

| Method / path | Purpose | Authorization / rules |
|---|---|---|
| `POST /api/v1/revisions/{revision_id}/review-assignments` | Create one/two slots or add slot 2 to an existing slot 1 | Admin + CSRF; distinct active local annotators/admins; no silent slot replacement |
| `GET /api/v1/review-assignments/mine` | List the signed-in reviewer's assignments | Annotator/admin; cancelled slots omitted |
| `POST /api/v1/review-assignments/{assignment_id}/cancel` | Cancel a pre-submission assignment | Admin + CSRF; submitted slots cannot be cancelled; slot remains reserved |
| `GET /api/v1/agreement` | Return pair counts, exact agreement, Cohen's kappa and disagreement details | Admin/adjudicator |
| `GET /api/v1/revisions/{revision_id}/review-pair` | Retrieve both current definitive submitted snapshots | Admin/adjudicator only; both slots must be submitted |
| `POST /api/v1/revisions/{revision_id}/resolution` | Create/correct a final resolution | Admin/adjudicator + CSRF; requires two current definitive labels and an actual disagreement; correction requires change reason |
| `GET /api/v1/revisions/{revision_id}/resolution` | Retrieve current resolution and derived staleness | Admin/adjudicator |

Reviewer queue and admin assignment pages are `/review-queue` and `/review-admin`; the agreement and adjudication pages are `/agreement` and `/adjudication/{revision_id}`.


## Phase 7 response/security behaviour

All application responses include a generated `X-Request-ID`, strict same-origin Content Security Policy, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Resource-Policy: same-origin` and `Cache-Control: no-store`. Production responses also include HSTS; production cookies are Secure. The application uses a single-worker process-local login throttle and JSON-structured request logs with secret redaction. Request bodies and query strings are not logged.
