# CampusPulse — Lost & Found AI

CampusPulse helps a campus community report lost and found property, find likely matches, and return items through a private claim and owner-review flow. It is a college/resume MVP with a local-first matching path and an optional local CLIP model.

## Architecture and stack

```text
React + TypeScript + Vite (Nginx in Compose)
                 │ HTTP/JSON + JWT
                 ▼
FastAPI ─ SQLAlchemy ─ Alembic
    │             │
    │             ├─ PostgreSQL + PostGIS + pgvector
    │             └─ SQLite for local development/tests
    ├─ validated/re-encoded image files in uploads storage
    └─ offline visual/text provider, or optional local CLIP
```

- Frontend: React, TypeScript, Vite, Leaflet/OpenStreetMap.
- API: Python 3.12, FastAPI, Pydantic, SQLAlchemy 2, Alembic, JWT.
- Production database: PostgreSQL with PostGIS geography and pgvector vectors.
- Local/test database: SQLite with JSON embedding columns and no spatial SQL.
- Images: Pillow validation, EXIF orientation, resize/re-encode, and local volume storage.

## Local development

The default provider is `offline`; no AI API key is needed. From the repository root, set up and start the backend:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

In another terminal:

```powershell
cd frontend
npm ci
npm run dev
```

The frontend is at <http://localhost:5173>, the API docs at <http://localhost:8000/docs>, and health at <http://localhost:8000/health>. SQLite is the local default. `alembic upgrade head` creates the local schema; the API does not silently create production tables at startup.

The API reads a `.env` file from its working directory and standard environment variables. For a local PostgreSQL server, set `DATABASE_URL` to a `postgresql+psycopg://...` URL and install the required PostGIS and pgvector extensions before applying migrations. Keep URL credentials out of source control.

## Environment variables

| Variable | Purpose | Local default / Docker behavior |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy connection | SQLite locally; Compose supplies PostgreSQL |
| `JWT_SECRET` | Signs login tokens | Local development fallback only; required in Compose |
| `POSTGRES_PASSWORD` | Database password | Required by Compose; `.env.example` leaves it blank |
| `UPLOAD_DIR` | Image storage directory | `uploads`; Compose uses a persistent volume |
| `CORS_ORIGINS` | Allowed browser origins | `http://localhost:5173` |
| `VITE_API_URL` | API origin embedded in frontend build | `http://localhost:8000` |
| `AI_PROVIDER` | `offline`, compatibility alias `mock`, or `clip` | `offline` |
| `CLIP_MODEL` | Compatible 512-dimensional local CLIP model | `openai/clip-vit-base-patch32` |
| `ADMIN_EMAIL` | Account email granted admin role (admin of the college it registers into, only) | Empty unless configured |

For Compose, copy `.env.example` to `.env` and fill `POSTGRES_PASSWORD` and `JWT_SECRET` with strong random values. The example contains no working credentials, so Compose stops until they are supplied. Use an alphanumeric database password because Compose embeds it in the database URL. Never commit `.env` or paste secrets into issue reports.

## Docker Compose

With Docker Desktop/Engine and Compose installed:

```powershell
Copy-Item .env.example .env
# Edit .env and set POSTGRES_PASSWORD, JWT_SECRET, and ADMIN_EMAIL.
docker compose up --build
```

Compose builds PostgreSQL/PostGIS/pgvector, the API, and a production-built Nginx frontend. The API waits for the database health check, applies Alembic migrations, then starts; the frontend waits for API health. Database files and uploaded images use named volumes. The frontend API origin is a build argument, so set `VITE_API_URL` to an origin reachable by the user's browser when hosting outside localhost. The included HTTP setup is for local demos; use HTTPS and production secret management for deployment.

## Migrations and database notes

Apply the current schema from `backend/` with `alembic upgrade head`. To inspect history, use `alembic history`; to revert a revision, use `alembic downgrade <revision>` after backing up the database.

1. `20260929_0001`: users, items, claims, feedback; PostgreSQL enables vector/PostGIS and adds geography/location index. Existing supported pre-Alembic schemas are adopted and marked; downgrading such a database preserves its pre-existing tables and rows.
2. `20260929_0002`: hashes item verification answers and removes legacy plaintext claim answers. Downgrade cannot restore discarded answers.
3. `20260929_0003`: nullable text vector and HNSW cosine indexes for image and text vectors.
4. `20260929_0004`: maps `Item.location`, ensures the GiST index, and backfills geography points from stored coordinates.
5. `20260929_0005`: records embedding-provider identities; old image provenance is read from metadata, and unverified legacy text vectors use lexical text matching.
6. `20261001_0006`: multi-college tenancy. Creates `colleges` and adds `college_id` to users, items and claims. If data already exists it creates one placeholder college (`default`, "Default College", registration **closed**, centred on the configured campus coordinates) and backfills every row into it, then makes `college_id` required and adds foreign keys, same-college composite keys and indexes. A fresh database gets no college. Downgrade refuses to run while more than one college exists, because removing `college_id` would merge tenants.
7. `20261002_0007`: server-backed notifications. Adds a `notifications` table (same-college composite foreign keys to recipient, item and claim; `UNIQUE(recipient_user_id, dedupe_key)`; read-state indexes) and `UNIQUE(id, college_id)` on claims. Additions only; no rows are rewritten and nothing is backfilled.

Vector columns are nullable to preserve existing reports. SQLite stores vectors as JSON and uses a text placeholder for `location`; spatial SQL runs only on PostgreSQL. PostgreSQL migrations and PostGIS operations must be exercised against a real server before deployment.

## Matching and AI providers

Each candidate gets component scores for image, text, category, location, and time. Configured base weights are 32%, 18%, 18%, 17%, and 15%, respectively. If a signal is unavailable, it is omitted and the remaining weights are renormalized. The API returns component scores and effective weights alongside the final deterministic weighted score and confidence label.

Candidate retrieval considers the opposite report type, pgvector nearest neighbors, PostGIS proximity, and a recent-report fallback. SQLite uses a bounded portable candidate pool. Vectors are compared only when their provider identities are compatible; text falls back to lexical overlap when vector provenance is unavailable or incompatible.

`AI_PROVIDER=offline` uses a deterministic, handcrafted image descriptor based on color, coarse layout, and edge features, plus a local feature-hashed text vector with common item synonyms. **The offline descriptor is not a trained AI vision model.** It supports a no-key demo path, but its scores should be tuned against labeled campus examples.

`AI_PROVIDER=clip` enables optional local CLIP image and text embeddings. Install `backend/requirements-ai.txt`; the first use may download the configured model. No hosted AI key is used. If CLIP import, load, or inference fails, the provider falls back to the offline implementation. The stored provider identity prevents an offline vector from being compared as if it were in CLIP's vector space. Actual CLIP execution depends on model availability and was not verified in this environment.

## Claim and privacy flow

An item owner may set a private question and answer. The API stores only a salted slow hash for the expected answer. A claimant receives the question, submits an answer in an authenticated request body, and sees only the verification outcome and claim status. The submitted answer is not stored. Failed attempts are limited to five per claimant/item. Duplicate pending claims are rejected; only the owner or an admin may review. Approval records reviewer/time, resolves the found report, and closes remaining pending claims. Rejection leaves the report open for another claim. Public item and match responses exclude answer hashes and embeddings; claimant contact details are visible only to the item owner/admin.

## Colleges (multi-tenancy)

Each user, report and claim belongs to exactly one college. The API derives the college from the signed-in user on every request and ignores any client-supplied `college_id` (registration is the only place a college is chosen, and the choice must satisfy that college's policy). Reports, matches, claims, the dashboard, statistics and map data are all scoped to the user's college; another college's report or claim answers `404`. Matching candidates are filtered by college in every retrieval query and again before the response. The database also enforces that a claim's item, claimant and reviewer, and an item's owner, share the row's college.

Membership policies (phase 1, **no email verification yet**): `closed`, `email_domain`, `join_code`, `email_domain_or_join_code`, `email_domain_and_join_code`. Email-domain matching accepts the domain and its subdomains. Join codes are stored only as salted hashes.

Manage colleges and admins from `backend/` (or `docker compose exec api python -m app.cli ...`). No real college names or domains are built in; supply your own:

```powershell
python -m app.cli colleges list
python -m app.cli colleges create --slug <slug> --name "<official name>" --lat <lat> --lng <lng> --policy email_domain --domain <domain>
python -m app.cli colleges create --slug <slug> --name "<official name>" --lat <lat> --lng <lng> --policy join_code --generate-join-code
python -m app.cli colleges update <slug> --policy email_domain_or_join_code --domain <domain> --join-code-prompt
python -m app.cli colleges update default --name "<official name>" --policy join_code --generate-join-code   # open the backfilled college
python -m app.cli colleges update <slug> --deactivate
python -m app.cli admins grant <email>      # admin of that user's own college only
python -m app.cli admins revoke <email>
python -m app.cli admins list [--college <slug>]
```

## Notifications

Notifications are created only by the server (`backend/app/notifications.py`), stored per recipient, and scoped to the recipient's college:

| Type | When | Recipient |
|---|---|---|
| `MATCH_FOUND` | A new report, or a new photo on a report, gives a match scored ≥ 0.72 (the existing "high" confidence) | Owner of the existing counterpart report (never the new report's owner, never a self-match) |
| `CLAIM_SUBMITTED` | A claim is left pending (correct answer, or no private question). Wrong answers do not notify. | Item owner (not college admins) |
| `CLAIM_APPROVED` | A claim is approved | Claimant |
| `CLAIM_REJECTED` | A claim is declined, or closed because another claim was approved | Claimant |
| `ITEM_RECOVERED` | A college admin (not the owner) approves a claim | Item owner |

Each (recipient, dedupe key) can exist only once, so retries and repeated match scans never duplicate a notification. Claim notifications commit atomically with the claim change; match notifications are written after the report is saved and can never fail the report or upload. Messages never contain private questions or answers, emails or scores. The web app polls the unread count about once a minute while the tab is visible. Email delivery is not implemented. Historical events from before this feature were not backfilled; My Activity still shows the full claim history.

## API overview

- `GET /api/colleges` (public: colleges open for sign-up, with domain hints; never join-code hashes)
- `POST /api/auth/register` (requires `college_id`, plus `join_code` when the policy needs it), `POST /api/auth/login`, `GET /api/auth/me` (includes the user's college and map centre)
- `GET /api/items`, `GET /api/items/{id}`, `POST /api/items`, `POST /api/items/{id}/image` (members only, college-scoped)
- `GET /api/items/{id}/matches`, `GET /api/stats` (members only, college-scoped)
- `GET /api/items/{id}/claim-question`, `POST /api/items/{id}/claims`
- `GET /api/claims`, `PATCH /api/claims/{id}` (owner/admin review)
- `GET /api/dashboard` (admin of the user's own college), `GET /health`
- `GET /api/notifications?unread_only=&limit=&before_id=` (newest first, at most 100 per page), `GET /api/notifications/unread-count`, `PATCH /api/notifications/{id}/read`, `POST /api/notifications/read-all` with optional `{"up_to_id": n}` (own notifications only; others' return 404)

## Demo walkthrough

No demo account or personal-looking seed data is inserted automatically. First create a college with the CLI (above). For a clean walkthrough, register two accounts in that college in separate browser sessions: use the first to report a lost item with a photo; use the second to report a found counterpart with a photo and private verification question; open the lost report to view the match explanation; claim the found report using the first account; then review and approve it as the found-item owner. The API tests use disposable synthetic fixture accounts and images.

## Verification status

### Automated checks

- Python compilation (`compileall`): passed.
- Backend test suite: **89 passed** (including 27 two-college isolation tests, 23 notification tests and 14 migration tests); the 3 PostgreSQL tests skip unless `TEST_POSTGRES_ADMIN_URL` is set.
- PostgreSQL/PostGIS/pgvector tests (`tests/test_postgres_tenancy.py`, run inside the Compose network): **3 passed**, including notifications on PostgreSQL. They create and drop their own `campuspulse_test_*` database.
- Matching tests: **6 passed**.
- TypeScript check (`npm exec -- tsc --noEmit`): passed.
- Docker Compose configuration validation: passed.
- SQLite migrations and PostgreSQL DDL compilation checks cover the migration chain, geography, vector columns, and HNSW index definitions.

### Live runtime verification

The project owner verified the Docker runtime workflow:

- API health returned HTTP 200 and Alembic reached `20260929_0005` (head).
- Authenticated matching returned HTTP 200 and the UI displayed a 91% possible match.
- A claim was submitted, reviewed and approved by the owner, and the item was resolved.
- The production frontend Docker image had previously built successfully and the frontend ran in the verified Compose stack.

### AI and frontend build notes

- The default offline visual descriptor is handcrafted and lightweight; it is not a trained vision model. The offline provider works without an external API key, and the optional CLIP provider falls back to offline matching if it cannot run.
- Claim verification and privacy are implemented: answers are stored as hashes, submitted answers are not persisted, and review is restricted to the owner or an admin.
- A later Windows-local frontend production build attempt was blocked by esbuild `spawn EPERM`. This local attempt did not pass; it is separate from the previously successful Docker frontend build.
- CLIP inference with downloaded model weights has not been verified.

This verification describes a college/resume MVP and does not certify the application as production-ready.

## Known limitations

- Matching weights are initial heuristics and need evaluation with labeled, campus-specific examples.
- Offline image features are lightweight similarity signals and do not recognize item semantics like a trained image model.
- Campus coordinates in the form are examples; map-based location selection/geocoding is not included.
- College membership is checked by email domain and/or join code only. Email ownership is not verified yet, so a domain-only policy trusts the address the person types. Join codes have no rate limiting beyond slow hashing.
- Uploaded photos are served from `/uploads` by unguessable file names without an authentication check, so a leaked photo URL can be opened by anyone.
- Moving a user (and their reports and claims) to another college is not supported by the CLI.
- Notifications arrive by polling (about once a minute while the tab is visible), not push. There is no email delivery and no retention/cleanup job yet.
- Production use needs HTTPS, operational secret management, backup/retention policy, monitoring, and deployment tests against actual PostgreSQL/PostGIS and Docker.
