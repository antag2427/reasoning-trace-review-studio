# Operations Guide

## Runtime modes

- Development: `APP_ENV=development`; bind to loopback for local use. A development secret is available only as a convenience and must not be reused outside local development.
- Production: set `APP_ENV=production`, a unique random `APP_SECRET_KEY` of at least 32 characters, an explicit `TRUSTED_HOSTS` allowlist for the public host(s), and terminate HTTPS at a trusted reverse proxy. Production forces Secure session/CSRF cookies, adds HSTS and disables the interactive OpenAPI/Swagger documentation routes. Do not expose the application directly to the public internet without TLS, network controls and a deployment-specific security review.
- Keep one Uvicorn worker. Generation serialization and the login throttle are process-local; multi-worker/multi-instance deployments require a shared job lock and shared rate limiter.

## Structured logs

Application logs are JSON lines written to stdout/stderr. Request entries contain a generated request ID, method, path, status code and duration. Request bodies, passwords, session values and CSRF values are not logged. A redaction filter masks common password/token/cookie fields. Use the response `X-Request-ID` to correlate a client-visible error with application logs. Configure `LOG_LEVEL` with `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`.

## Authentication throttling

Login failures are throttled by a sliding window: five failures per username/IP key and twenty per IP over the configured 15-minute window by default. A blocked attempt returns HTTP 429 and `Retry-After`. The limiter is process-local; keep the single-worker deployment or add an edge/shared limiter before scaling horizontally.

## Backups

Use SQLite's online backup API through the CLI while the application is running:

```bash
rtrs backup --output backups/review-studio.sqlite
rtrs verify-backup --file backups/review-studio.sqlite
```

The backup command writes a SHA-256 manifest sidecar and verifies SQLite integrity and foreign-key consistency. Keep the database and `.manifest.json` sidecar together. Store backups encrypted and access-controlled; they contain reasoning traces and reviewer annotations. When running inside Docker, write backups under `/app/data/backups` so they persist in the named volume, or mount a dedicated backup directory.

## Restore

Stop the application before replacing its live database. Restore requires explicit `--replace-existing` when the target database already exists:

```bash
rtrs restore --file backups/review-studio.sqlite --replace-existing
```

The command verifies the source backup, creates a pre-restore backup of an existing target, restores through a temporary file and atomically replaces the target. Restart the application after restore. Verify readiness and sign in. Never restore into a running application because SQLite WAL side files may be active. For Docker, stop the service first, then run the restore command in a one-off container using the same data volume and an entrypoint override; restart the service after it succeeds.

## Docker Compose

Use the [quick install](../README.md) to create a private configuration, connect to host Ollama if needed and start the service.

The container runs as a non-root user, drops Linux capabilities, uses a read-only root filesystem, stores the SQLite database in a named volume and binds the development port to `127.0.0.1:8000`. Alembic migrations are applied at container startup. For a production deployment, set `APP_ENV=production`, route traffic through a trusted HTTPS reverse proxy and avoid publishing the app port publicly.

To stop the service:

```bash
docker compose down
```

The named `review-studio-data` volume remains. `docker compose down -v` deletes the database volume and should only be used when data destruction is intended.

## Human annotation and evaluation

The files supplied in the `examples/` directory are synthetic demonstration fixtures and are separate from the actual externally sourced dataset used for the project's 200-trace generation and human evaluation. All reported human evaluation results are derived from the actual evaluation dataset and its recorded annotations.
