# telescopefish-backend-v3 server

B01-A (PostgreSQL schema and migration foundation) + B01-B (FastAPI server foundation, auth, seed).
B02+ business modules are not implemented yet; their shared service functions are explicit `NotImplementedError` stubs.

## Requirements

- Python 3.11+ (verified with 3.14.3)
- PostgreSQL 17 for local verification
- No ORM; SQL migrations + psycopg 3

## Project Python environment

```bash
cd server
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Environment variables

Copy `server/.env.example` to your local `.env` if needed; never commit real values or connection strings. The server reads the process environment.

| Name | Required | Use |
| --- | --- | --- |
| `DATABASE_URL` | yes | Runtime connection |
| `MIGRATION_DATABASE_URL` | no | Migration-only connection (falls back to `DATABASE_URL`) |
| `TEST_DATABASE_URL` | tests | Isolated test database only. Tests never fall back to `DATABASE_URL`. |
| `SECRET_KEY` | yes | HMAC-SHA256 signing key for 7-day Bearer tokens |
| `DEMO_PASSWORD` | yes | Initial password for the 7 demo accounts (scrypt hash only stored in DB) |
| `DEVICE_KEYS` | no | `SL01-L:<key>,SL01-R:<key>`. Keys are SHA-256 hashed into `devices`; absent means no slipper devices are registered. |
| `CHECKIN_DEADLINE_S` | no | Default 30 |
| `CARE_APP_SCHEMA` | no | Default `care_app`; server connections set `search_path` to it explicitly. |

Optional names reserved for later modules (`OPENROUTER_API_KEY`, `AGENT_MODEL`, `DATA_GO_KR_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`) are listed in `.env.example` with empty values.

Migration runs set `search_path` explicitly to the target schema (default `care_app`). The runner creates the schema if missing, revokes PUBLIC access, and revokes/alter-default-privileges for Supabase browser roles `anon` and `authenticated` when those roles exist. It does not touch `public`, `auth`, or `storage` objects. Supabase actual role/privilege behavior must be verified separately on the project database; local tests verify only the ACLs they can inspect.

## Prepare a local isolated PostgreSQL

Use a dedicated local PostgreSQL 17 instance (local service or Docker). On this macOS host, B01-A/B01-B were verified against disposable clusters made from Homebrew PostgreSQL 17.12 binaries; Docker was not required. The example below creates a fresh cluster in a temporary directory on a separate port and never uses the Homebrew default cluster or the earlier Farming project data:

```bash
PGBIN=/opt/homebrew/opt/postgresql@17/bin
PGROOT="$(mktemp -d /private/var/folders/cs/dn11w6ys0gd5r6vnbrj666d80000gn/T/opencode/b01-pg.XXXXXX)"
"$PGBIN/initdb" -D "$PGROOT/data" -U postgres --auth=trust --encoding=UTF8 --locale=en_US.UTF-8
"$PGBIN/pg_ctl" -D "$PGROOT/data" -l "$PGROOT/postgres.log" \
  -o "-p 55439 -k $PGROOT -c listen_addresses=127.0.0.1" start
"$PGBIN/createdb" -h 127.0.0.1 -p 55439 -U postgres b01_test
export TEST_DATABASE_URL='postgresql://postgres@127.0.0.1:55439/b01_test'
export MIGRATION_DATABASE_URL='postgresql://postgres@127.0.0.1:55439/b01_test'
export DATABASE_URL='postgresql://postgres@127.0.0.1:55439/b01_test'
# stop and remove the disposable cluster when finished:
# "$PGBIN/pg_ctl" -D "$PGROOT/data" stop
```

If port `55439` is occupied, choose another free port for both `pg_ctl` and the URLs. The connection has no password because it listens only on localhost and accepts trust auth for this disposable cluster.

Tests create a unique `test_<random>` schema per test, apply migrations there, and drop only that schema. Do not point `TEST_DATABASE_URL` at a shared or production database.

## Apply migrations

Default target schema is `care_app`; it creates 37 business tables plus management table `schema_migrations`.

```bash
cd server
source .venv/bin/activate
python -m app.core.migrate --schema care_app
```

`MIGRATION_DATABASE_URL` is preferred over `DATABASE_URL`; the command never prints the connection URL. Migration versions:

1. `001_init.sql` — 26 business tables
2. `002_workflow.sql` — 3 workflow tables
3. `003_rag.sql` — 3 RAG tables
4. `004_recommendation_workflow.sql` — 5 recommendation/location tables, `consents.scope` = `location`
5. `005_recommendation_guards.sql` — review/current-revision guards, consultation `service_links` duplicate guard (no new table)

Checksum behavior and locking:

- a session-level advisory lock serializes the whole run for the target schema;
- each SQL file runs in its own transaction together with its `schema_migrations` row;
- an applied file with a changed checksum is rejected before pending files run;
- rerunning unchanged files applies nothing and keeps existing `applied_at` values.

## Seed demo accounts and elders

After migrations, set the required environment variables and run:

```bash
export SECRET_KEY='<local-only-random-secret>'
export DEMO_PASSWORD='<local-demo-password>'
export DEVICE_KEYS='SL01-L:<left-key>,SL01-R:<right-key>'  # optional
python -m app.seed
```

Seed is idempotent: 7 accounts (`worker1`, `guardian1~3`, `elder1~2`, `admin1`), 9 elders (A~H virtual, 9 = demonstrator), guardian links, consent history and optional `SL01-L`/`SL01-R` hashes. It does not create steps, raw batches, profiles, scores, cases, consultations, recommendations, or any measurement data for the demonstrator. Existing consent history is preserved.

## Run the API locally

Use an empty dedicated local port, for example `127.0.0.1:8013`:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8013
```

Implemented B01-B endpoints under `/api/v1`:

- `GET /health` — no login; `{"ok": true, "db": true}`, 503 on DB failure
- `POST /auth/login` — `{username, password}` → `{token, role, user_id, elder_id}`
- `GET /me` — Bearer → `{user_id, role, display_name, elders: [{id, alias}]}`

Token expiry is 7 days. Wrong password and unknown username return the same 401 message. Role checks return 403. All errors use `{"error":{"code","message","detail"}}`; FastAPI 422 becomes 400 `VALIDATION`. `X-Device-Key` is handled separately from user Bearer tokens.

If `web/dist` exists, the server serves the built files and SPA routes while keeping unknown `/api/...` paths as JSON 404 and never serving repository root files, `docs/`, `data/`, `server/`, or dotfiles such as `.env`. Currently `web/dist` is not present, so only the API is served.

## Tests

```bash
cd server
source .venv/bin/activate
python -m pytest tests/test_database.py tests/test_auth.py -q
python -m compileall -q app
```

When `TEST_DATABASE_URL` is unset, PostgreSQL integration tests are reported as skipped, not passed. Real PostgreSQL verification is required.

## Coverage

- B01-A: 001 → 002 → 003 table counts `26 → 29 → 32`, reapply no-op, checksum tamper, rollback/retry, concurrent migration lock, constraints, concurrency, updated_at triggers, catalog, permissions, case facts guard (20 tests)
- B01-B: health/DB outage, 7 account logins, `/me` linked-elders boundary, identical 401 failures, token tamper/expiry/role mismatch, 403 role guard, `check_elder` + access logs, latest consent/tie-break, KST helpers, idempotent seed (passwords/device key hashes only, no measurements), `X-Device-Key` separation, job scheduler isolation/overlap, stub `NotImplementedError`, conditional SPA serving
