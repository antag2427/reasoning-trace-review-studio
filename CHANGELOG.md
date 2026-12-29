# Changelog

## 0.9.3 — Human evaluation evidence addendum (2026-12-25)

- Recorded 200 successful trace generations with zero failed or skipped items.
- Completed human annotation coverage on 171 distinct traces.
- Completed 30 eligible independent double-review pairs, meeting the project's stated second-review target.
- Recorded 100% first-wrong-step agreement, 100% full-annotation agreement and Cohen's Kappa of 1.000 for the 30-pair pilot sample.
- Documented limited category-comparison coverage and checker-validation limitations.
- Added the empirical human evaluation report and canonical JSONL evaluation evidence export.

## 0.9.3 UI refresh

- Improve dashboard navigation, report tables, metric definitions, agreement layout and form readability.

- Separate pending and submitted queues, distinguish assignment status and provide a return link for empty pages.

- Show reviewer progress, job summaries, keyboard hints and save status. Guard against repeated submission clicks.

- Grouped navigation, task-first dashboard, responsive controls and clearer step selection.

## 0.9.3 • lint and container verification

- Docker builds use the verified constraints and a 120-second pip download timeout after a slow-network failure.
- Review package refresh includes cross-platform installation, troubleshooting, removal and separate verification evidence. Application and schema versions remain unchanged.

- Reused FastAPI dependency declarations and upload field metadata. Kept the API contract and role checks.
- Updated imports, UTC and Decimal expressions, context managers, validation error handling, logging fallbacks and fixture bindings. No database revision or dataset format change.
- Verified the Docker Compose build, non-root runtime, database migrations, HTTP endpoints and persistence across restart.

## 0.9.2 • reliability patch

- Load the instance .env when running an installed wheel. Validate the HTML sign-out token as a form field and keep header checks on the API.
- Handle trace duplicate conflicts at the initial database flush. Compare problem linkage, generation identity and normalized metadata. Align restored metadata and checker JSON formatting with locally stored values.
- Roll back first-draft insert conflicts. Keep reviewer navigation accessible on small screens and remove dashboard links that the current role cannot use.
- Checker 0.1.2 handles signed values and avoids scoring isolated fragments of compound expressions. Export guidance now discloses reviewer IDs and notes.
- Add install and live workflow verification. No new schema or annotation fields.


## 0.2.0 — Phase 1 foundation

- Added FastAPI application, SQLite/SQLAlchemy data layer and Alembic migration.
- Added one-time administrator bootstrap, password hashing, signed sessions, CSRF checks and admin user management.
- Added problem/trace JSON and JSONL imports with per-record validation, duplicate/conflict handling and persisted import reports.
- Added deterministic step splitting, immutable trace revisions and stale-edit protection.
- Added trace library, import, trace detail/edit and status pages.
- Added synthetic offline sample fixtures and automated tests.
- Retained the audited Phase 0 design documents in the same package.

## 0.1.0 — Phase 0 design baseline

- Added product specification, architecture, schema, API, UI, checker, annotation, evaluation, data-pipeline, testing, roadmap and risk documents.
- Completed independent Phase 0 documentation audit and remediation.


## [0.3.0] - Phase 2 annotation implementation

- Added per-user annotation queue derived from revision and annotation ownership.
- Kept reviewer-slot assignment and pair review deferred to Phase 4.
- Added annotation workspace with first-wrong-step, four categories and non-definitive dispositions.
- Added draft save, definitive submission, optimistic version checks and idempotent request replay.
- Added append-only annotation snapshots protected by SQLite update/delete triggers.
- Added keyboard shortcuts, step navigation and unsaved-navigation choices.
- Added forward-only Alembic migration `4f2c9a71d8b3`.
- Phase 2 remains under verification; real-browser visual/accessibility checks are not claimed.

## 0.4.0 — Phase 3 checker implementation

- Added deterministic, bounded arithmetic expression evaluation and explicit unit-conversion checks.
- Added versioned checker runs and per-step findings with candidate offsets, evidence, status and explanation.
- Added reviewer-facing checker pre-flags, kept visually and semantically separate from human annotations.
- Added a forward-only Phase 3 database migration and checker API endpoints.


## 0.5.0 — Phase 4 independent review and adjudication

- Added explicit one/two reviewer slots and a forward-only migration that backfills existing annotations into slot 1.
- Allowed separate annotation rows for distinct reviewers on the same trace revision, with assignment-scoped access and blind peer labels.
- Added reviewer queue, admin assignment page and retained pre-submission cancellation.
- Added exact first-step/full-label/category agreement and unweighted Cohen's kappa with undefined-case handling.
- Added adjudicator-only pair inspection, disagreement resolution, exact source snapshot binding, stale-resolution detection and immutable resolution history.
- Added Phase 4 service/API/UI tests and design/verification documentation.
- Browser/accessibility verification remains open; no genuine second-review corpus is claimed.

## 0.6.0 — Phase 5 dashboard and checker evaluation

- Added a persisted singleton project setting for explicit candidate/primary reviewer designation.
- Added separate candidate-reviewer and adjudicated/unanimous-consensus checker evaluation cohorts.
- Added step-level arithmetic/unit TP, FP, FN, TN, precision, recall and F1 with undefined-denominator handling.
- Excluded downstream steps after the first wrong step and inconclusive/missing checker observations from the corresponding metric denominator.
- Added model-wise adjudicated/consensus error distributions, reviewer assignment progress and agreement summary to the dashboard.
- Added admin-only project-settings APIs and page; candidate designation never changes reviewer labels or assignments.
- Added Phase 5 migration, API/service/UI tests and verification documentation.


## 0.7.0 — Phase 6 versioned dataset releases

- Added canonical UTF-8 JSONL export with manifest, content-addressed dataset version and SHA-256 checksum.
- Exported problem/trace/revision/step data, reviewer identities, assignments, annotation state/history, checker runs/results and adjudication/resolution history with original IDs.
- Added strict dataset import validation, exact-ID transactional restoration, conflict detection and idempotent release re-import.
- Imported reviewer identities are inactive external identities without usernames/password hashes or session credentials; local accounts are never overwritten.
- Added immutable dataset release and record archive tables with SQLite update/delete protection and downgrade guard.
- Added admin-only export/import/release-list/archive-download APIs and dataset management controls on the Import page.
- Added cross-database round-trip tests for annotations, reviewer identities, checker evidence and adjudication history.


## 0.8.0 — Phase 7 operational hardening

- Added JSON-structured application logs with secret redaction, per-request correlation IDs and response `X-Request-ID`.
- Added strict same-origin Content Security Policy, clickjacking/MIME/referrer/permissions protections, no-store responses and production HSTS.
- Moved inline scripts into same-origin static assets so pages work without `unsafe-inline`.
- Added per-username/IP and per-IP login throttling with HTTP 429 and `Retry-After`; generic credential failures perform a dummy password hash to reduce account-enumeration timing differences.
- Added authenticated in-app labelling guide.
- Added SQLite online backup, backup verification, checksum sidecars and safe restore with pre-restore backup.
- Added non-root hardened Dockerfile and loopback-bound Docker Compose deployment with persistent volume and migration startup.
- Added synthetic example-data notes and operator documentation. Human findings/evaluation reporting remains deferred at the user's request.


### 0.9.0 — Phase 8 integrated audit fixes

- Closed a reference-answer exposure path in general problem API responses and trace detail pages; answers are now available only through the explicit assigned-reviewer reveal endpoint or admin-only dataset export.
- Preserved cancelled reviewer assignments and withdrawn annotation drafts in versioned dataset exports/imports.
- Corrected agreement workflow counts for pairs with non-definitive drafts.
- Added an adjudicator-only resolution-history API and history display.
- Sanitised request-validation responses so submitted input values are not echoed; removed exception tracebacks from application logs to avoid logging trace/problem values.
- Added a streaming ASGI request-body cap for requests without Content-Length.
- Added production trusted-host allowlisting and disabled interactive OpenAPI docs in production; reject credential-bearing Ollama URLs.
- Corrected API/database documentation to match implemented routes and state transitions.
