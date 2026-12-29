# Reasoning Trace Review Studio 0.9.3

## Human evaluation evidence

See [the changelog](/CHANGELOG.md) for aggregate evaluation results. The detailed report and raw reviewer data are private.


Review school mathematics solutions step by step. The app stores data in SQLite. Docker includes Python 3.12. The sample workflow runs offline after installation without Ollama or an external database.

## Quick install with Docker

Extract the ZIP into a new directory. Open a terminal in the studio folder beside compose.yaml. Use Docker Desktop with Linux containers on Windows, or Docker Engine with Compose v2 on Linux. Start Docker and run `docker info` and `docker compose version` first. Keep the same project directory for later runs so Compose finds the same volume.

**Windows PowerShell** — Create a private configuration once for a fresh installation.

~~~powershell
if (Test-Path .env) { throw 'Keep your existing .env' }
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$key = [BitConverter]::ToString($bytes).Replace('-','')
(Get-Content .env.example -Raw).Replace('replace-with-a-long-random-secret-before-use',$key).Replace('127.0.0.1:11434','host.docker.internal:11434') | Set-Content .env -Encoding ascii
~~~

**Linux** — Use a shell with OpenSSL. This preserves an existing configuration.

~~~sh
umask 077
if [ ! -e .env ]; then
  key=$(openssl rand -hex 32) && sed -e "s/replace-with-a-long-random-secret-before-use/$key/" -e 's/127.0.0.1:11434/host.docker.internal:11434/' .env.example > .env
fi
~~~

**Both platforms** — Build and wait for migrations and readiness. Create the administrator only on the first start. Enter a unique password of at least 12 characters when prompted.

~~~sh
docker compose up -d --build --wait
docker compose ps
docker compose exec review-studio rtrs bootstrap-admin --username admin
~~~

Open [login](http://127.0.0.1:8000/login) and [readiness](http://127.0.0.1:8000/health/ready). For later starts use `docker compose up -d --wait`. For native Python and upgrades see [installation](INSTALLATION.md).

## First check

Sign in and open Import. Load examples/problems.jsonl first and examples/traces.jsonl second. Open a trace and inspect the numbered steps. Run the checker. Its flags are advisory. Provision separate accounts using [installation](INSTALLATION.md), assign the same revision to two reviewers and use each private queue. See [annotation rules](docs/ANNOTATION_RULES.md). Keep example records separate from evaluation data.

## Optional local generation

Install Ollama on the host, start the service and use `ollama list` to identify an installed model. Pull a compatible model if needed. In Generate select the exact installed tag and one problem first. Docker uses host.docker.internal. Native Python uses 127.0.0.1. On Linux a host service listening only on loopback may be unreachable from Docker. Use native Python with local Ollama in that case. Keep the inference endpoint private.

## Troubleshooting

- Missing Docker pipe or socket — Start the engine, check the Linux container context and retry docker info.
- Port 8000 busy — Stop the conflicting service or change only the host port in compose.yaml and open that port.
- Download timeout during build — Confirm package index access and retry docker compose build. The build allows 120 seconds per pip network read.
- Unhealthy service — Run `docker compose logs --tail 80 review-studio`. Check the secret, volume permissions and migrations. Preserve data before repairing anything.
- Login or CSRF failure — Use the same host throughout, refresh the login page and check that the secret persists across restarts.
- Generation unavailable — Check the host model tag and service address. After editing .env run `docker compose up -d --force-recreate`. Imported traces still work.
- Slow local model — If a request times out, keep the job ID. Set OLLAMA_TIMEOUT_SECONDS=300 and GENERATION_STALE_SECONDS=360 in .env, each on its own line. The stale limit must exceed the request timeout. When the worker is idle, recreate the service with the command above. Resume the interrupted job instead of creating a duplicate. If the page no longer shows it, use the authenticated generation resume endpoint in [the API guide](docs/API_SPEC.md).
- Empty dashboard after moving folders — Check `docker compose ls` and `docker volume ls` for the original project before creating new accounts.

## Backup and uninstall

Back up before removal. Use a fresh filename for each backup and keep a private copy outside the project.

~~~sh
docker compose exec review-studio rtrs backup --output /app/data/snapshot.sqlite
docker compose exec review-studio rtrs verify-backup --file /app/data/snapshot.sqlite
docker compose cp review-studio:/app/data/snapshot.sqlite ../snapshot.sqlite
docker compose cp review-studio:/app/data/snapshot.sqlite.manifest.json ../snapshot.sqlite.manifest.json
~~~

For [restore instructions](docs/OPERATIONS.md#restore), keep the snapshot and manifest together. Stop Studio before restoring. With Docker, run `docker compose stop review-studio`, then `docker compose run --rm --no-deps review-studio rtrs restore --file /app/data/snapshot.sqlite --replace-existing` only if you intend to overwrite the current database. Start again with `docker compose up -d --wait`.

Run `docker compose down` to remove the service and network while retaining the database volume. For permanent removal only after checking the external backup, run `docker compose down --volumes` from the same project. This deletes the project database. Remove the extracted folder only after preserving .env and any needed files. Native users should stop Uvicorn and remove only their dedicated virtual environment and backed-up instance. Ollama and Docker are shared tools and can remain installed.

See [verification](INDEPENDENT_ENVIRONMENT_VERIFICATION.md) for test coverage and limits.

## Reading results and saving a review

Import and Generate show counts above Technical details. Processed includes generated, skipped and failed items. Expand the details for the original server response. On the dashboard each progress bar counts submitted reviews out of assigned traces.

In Annotation queue, open a trace and read the question and steps. Select the earliest incorrect step by clicking or using the arrow keys. Choose the category with keys 1 through 4 or use N for No Error. Use Ctrl+S for a draft and Ctrl+Enter to open confirmation. Check the saved state before moving on. Unclear and Unannotatable remain drafts. Checker findings are advisory.

## Finding a review

Open Annotation queue and choose To review for pending work or Submitted for completed reviews. Resume draft reopens your saved decision. Review assignments includes both groups. The counts reflect only the signed-in reviewer. The current queue page shows up to 25 traces.

## Dashboard navigation

Use the links below Review dashboard to move between reviewer progress, recent traces, agreement, checker performance and errors by model. On narrow screens scroll inside each table to read the remaining columns. Open How to read these scores for definitions. N/A indicates an unavailable score. Agreement compares two reviewers and checker performance compares automatic flags with the selected reference labels.
