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
- Photo analysis: deterministic colour names (Pillow), local Tesseract OCR behind a privacy filter, optional CPU-only CLIP labels. Nothing is sent to a hosted AI service.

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
| `APP_ENV` | `development` or `production`. `production` makes the API refuse to start on development defaults (see Production deployment). Always treated as `production` on Render | `development` |
| `DATABASE_URL` | SQLAlchemy connection. `postgres://` and `postgresql://` URLs are read as `postgresql+psycopg://` | SQLite locally; Compose supplies PostgreSQL |
| `JWT_SECRET` | Signs login tokens | Local development fallback only; required in Compose |
| `POSTGRES_PASSWORD` | Database password | Required by Compose; `.env.example` leaves it blank |
| `UPLOAD_DIR` | Image storage directory (`STORAGE_BACKEND=local`) | `uploads`; Compose uses a persistent volume |
| `STORAGE_BACKEND` | Where photos are stored: `local` (`UPLOAD_DIR`) or `s3` (private S3-compatible bucket such as Cloudflare R2) | `local` |
| `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION` | Bucket settings for `STORAGE_BACKEND=s3`. R2 endpoint: `https://<account id>.r2.cloudflarestorage.com`, region `auto` | Empty; the API refuses to start with `s3` and no bucket or keys |
| `S3_PUBLIC_BASE_URL` | Only for a deliberately public bucket/domain: photo links become `{base}/{name}` and never expire | Empty: bucket stays private behind signed links |
| `STORAGE_SIGNED_URL_SECONDS` | Lifetime of signed photo links | `300` |
| `LEGACY_UPLOAD_LINKS` | `true`: `/uploads/<name>` also opens without sign-in (older clients). `false`: only signed links from `GET /api/items/{id}/image-url` work, which is all the web app uses; set `false` in production | `true` |
| `CORS_ORIGINS` | Allowed browser origins | `http://localhost:5173` |
| `VITE_API_URL` | API origin embedded in frontend build | `http://localhost:8000` |
| `AI_PROVIDER` | `offline`, compatibility alias `mock`, or `clip` | `offline` |
| `CLIP_MODEL` | Compatible 512-dimensional local CLIP model | `openai/clip-vit-base-patch32` |
| `ADMIN_EMAIL` | Account email granted admin role once that address is verified (admin of the college it registers into, only; recorded as `admin.auto_grant` in the audit log) | Empty unless configured |
| `OCR_BACKEND` | Photo text reading: `tesseract`, `none`, or `fake` (tests) | `tesseract` (installed in the API image; falls back to no text if missing) |
| `OCR_TIMEOUT_SECONDS` | Per-photo Tesseract time limit | `20` |
| `ATTRIBUTE_BACKEND` | Optional object/material labels: `none` or `clip` | `none`; `clip` via `docker-compose.clip.yml` |
| `IMAGE_IDENTIFIER_HASH_SECRET` | HMAC-SHA256 key for serial-number/asset-tag fingerprints (not derived from `JWT_SECRET`) | Empty: identifier-like text is discarded instead of fingerprinted |

For Compose, copy `.env.example` to `.env` and fill `POSTGRES_PASSWORD` and `JWT_SECRET` with strong random values. The example contains no working credentials, so Compose stops until they are supplied. Use an alphanumeric database password because Compose embeds it in the database URL. Never commit `.env` or paste secrets into issue reports.

## Docker Compose

With Docker Desktop/Engine and Compose installed:

```powershell
Copy-Item .env.example .env
# Edit .env and set POSTGRES_PASSWORD, JWT_SECRET, and ADMIN_EMAIL.
docker compose up --build
```

Compose builds PostgreSQL/PostGIS/pgvector, the API, and a production-built Nginx frontend. The API waits for the database health check, applies Alembic migrations, then starts; the frontend waits for API health. Database files and uploaded images use named volumes. The frontend API origin is a build argument, so set `VITE_API_URL` to an origin reachable by the user's browser when hosting outside localhost. The included HTTP setup is for local demos; use HTTPS and production secret management for deployment.

## Production deployment (Vercel + Render + R2)

The frontend is a static Vercel site, the API is a Render Docker web service, the database is managed PostgreSQL with the PostGIS and pgvector extensions, and photos live in a private Cloudflare R2 bucket. Set every value below in the platform's dashboard. Never commit them, and never put a secret in a `VITE_*` variable (those are compiled into the public JavaScript).

**Vercel (frontend).** Root Directory `frontend`; the Vite preset supplies `npm run build` and `dist`. `frontend/vercel.json` sends app routes to `index.html` and leaves `/assets`, `/icons`, `sw.js`, `offline.html` and the manifest as real files.

| Variable | Value |
|---|---|
| `VITE_API_URL` | `https://<your-api>.onrender.com` (origin only). A Vercel build fails if it is missing, not `https://`, or localhost |

**Render (API).** Web service, runtime Docker, Root Directory `backend`, health check path `/health`, one instance. Leave the Docker command empty: the image applies `alembic upgrade head` and then serves on Render's `PORT`. If a migration fails, the new version does not start and the previous deploy keeps serving.

| Variable | Value |
|---|---|
| `DATABASE_URL` | The database's internal connection URL. `postgresql://` is accepted and read as `postgresql+psycopg://` |
| `JWT_SECRET` | New random value, 32+ characters (for example `python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `CORS_ORIGINS` | Exact Vercel origin, e.g. `https://campuspulse.vercel.app`; comma-separate several. No wildcard, no path |
| `FRONTEND_URL` | Same origin; used in verification emails |
| `EMAIL_BACKEND` | `smtp` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY` | Your mail provider. `SMTP_SECURITY`: `starttls` (port 587) or `ssl` (port 465) |
| `EMAIL_FROM` (alias `SMTP_FROM`) | Sender, e.g. `CampusPulse <no-reply@your-domain>` |
| `STORAGE_BACKEND` | `s3` |
| `S3_ENDPOINT_URL` | `https://<account id>.r2.cloudflarestorage.com` |
| `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Bucket name and an R2 API token limited to object read/write on that bucket |
| `S3_REGION` | `auto` |
| `S3_PUBLIC_BASE_URL` | Leave empty (private bucket, signed links) |
| `STORAGE_SIGNED_URL_SECONDS` | `300` |
| `LEGACY_UPLOAD_LINKS` | `false` |
| `ADMIN_EMAIL` | Optional: the address that becomes its college's admin once verified |
| `IMAGE_IDENTIFIER_HASH_SECRET` | Optional: separate random value, enables serial-number fingerprints |

Leave `AI_PROVIDER=offline` and `ATTRIBUTE_BACKEND=none` (the defaults): the CLIP build does not fit small instances. `APP_ENV` need not be set on Render; elsewhere set `APP_ENV=production`.

**Startup check.** In production the API (and `alembic`, and the CLI) exits with a list of what is wrong, without printing any value, if it finds the default or a short `JWT_SECRET`, a non-PostgreSQL `DATABASE_URL`, a `CORS_ORIGINS` or `FRONTEND_URL` that is not a public `https://` address or that do not agree, `STORAGE_BACKEND` other than `s3` or missing bucket settings, or email that is not SMTP with a real sender.

**Database.** PostgreSQL 16 with `postgis` and `vector` (pgvector 0.5 or newer for the HNSW indexes) available to the application role; the migrations run `CREATE EXTENSION IF NOT EXISTS` for both.

**First deploy.** A new database has no colleges, so nobody can register until one exists. Create it with the CLI (Render shell, or locally with `DATABASE_URL` set to the database's external URL): `python -m app.cli colleges create --help`. Photos from an earlier local install keep working if their files are copied into the bucket root under the same names.

## Migrations and database notes

Apply the current schema from `backend/` with `alembic upgrade head`. To inspect history, use `alembic history`; to revert a revision, use `alembic downgrade <revision>` after backing up the database.

1. `20260929_0001`: users, items, claims, feedback; PostgreSQL enables vector/PostGIS and adds geography/location index. Existing supported pre-Alembic schemas are adopted and marked; downgrading such a database preserves its pre-existing tables and rows.
2. `20260929_0002`: hashes item verification answers and removes legacy plaintext claim answers. Downgrade cannot restore discarded answers.
3. `20260929_0003`: nullable text vector and HNSW cosine indexes for image and text vectors.
4. `20260929_0004`: maps `Item.location`, ensures the GiST index, and backfills geography points from stored coordinates.
5. `20260929_0005`: records embedding-provider identities; old image provenance is read from metadata, and unverified legacy text vectors use lexical text matching.
6. `20261001_0006`: multi-college tenancy. Creates `colleges` and adds `college_id` to users, items and claims. If data already exists it creates one placeholder college (`default`, "Default College", registration **closed**, centred on the configured campus coordinates) and backfills every row into it, then makes `college_id` required and adds foreign keys, same-college composite keys and indexes. A fresh database gets no college. Downgrade refuses to run while more than one college exists, because removing `college_id` would merge tenants.
7. `20261002_0007`: server-backed notifications. Adds a `notifications` table (same-college composite foreign keys to recipient, item and claim; `UNIQUE(recipient_user_id, dedupe_key)`; read-state indexes) and `UNIQUE(id, college_id)` on claims. Additions only; no rows are rewritten and nothing is backfilled.
8. `20261003_0008`: college email verification. Adds nullable `users.email_verified_at` and an `email_verification_tokens` table (SHA-256 token hashes only, same-college composite foreign key, unique hash, `(user_id, created_at)` index and a partial unique index allowing one active token per user). Additions only: **no existing user is marked verified**, because no stored data proves email ownership.
9. `20261004_0009`: photo analysis. Adds an `item_image_analyses` table (one row per item via `UNIQUE(item_id)`, same-college composite foreign key to `items(id, college_id)`, status check). There is no column for raw OCR text. Additions only, and nothing is backfilled: analyse existing photos afterwards with `python -m app.cli images analyze`.

Vector columns are nullable to preserve existing reports. SQLite stores vectors as JSON and uses a text placeholder for `location`; spatial SQL runs only on PostgreSQL. PostgreSQL migrations and PostGIS operations must be exercised against a real server before deployment.

## Matching and AI providers

The score has two explainable groups (`backend/app/matching.py`):

```text
FINAL = 0.65 × ITEM SIMILARITY + 0.35 × CONTEXT
ITEM SIMILARITY: photo 0.35 · description 0.25 · brand/model text (OCR) 0.15 · colour 0.10 · object type (CLIP) 0.05
CONTEXT:         category 0.40 · location 0.35 · time 0.25
```

**These are initial heuristic weights**, chosen by reasoning about each signal. They are not trained, calibrated or statistically validated: there is no labelled evaluation data yet (see Known limitations).

- A signal that cannot be measured is `None` and is left out; weights are renormalised **within its group only**. Missing information is never scored as a mismatch. Description, category, location and time always exist; photo, brand text, colour and object type need photos and finished analyses.
- *Category*: equal categories score 1.0, but **"Other" vs "Other" scores 0.5**, because it says little about the item.
- *Colour*: weighted overlap Σmin(a,b)·w / Σmax(a,b)·w of the stored colour shares, with partial credit for neighbouring colours (navy↔blue 0.7; gray↔white, beige↔brown, beige↔white, pink↔red, teal↔blue, teal↔green 0.5; gray↔black 0.4). White and gray count half (usually background), and agreement made only of white/gray is capped at 0.5.
- *Brand/model text*: weighted overlap of safe OCR terms (brand words and model codes 1.0, general words 0.3), both photo-to-photo and photo-to-the-other-report's own safe words ("Milton steel bottle" vs a photo reading MILTON Thermosteel 750ml). A report that names no brand is not evidence against one.
- *Object type*: CLIP labels only when both photos have labels from the same provider; materials count only at ≥ 0.45 confidence on both sides.
- *Identifier fingerprints* are not a weighted signal: an exact match of keyed fingerprints on two finished, current-photo analyses in the same college lifts item similarity to at least 0.90. Different or one-sided fingerprints change nothing; a fingerprint found on 3+ items in a college is treated as a shared code and ignored; part numbers (`P/N`, `Model No`) are model text, not identifiers. Comparison is server-side only; fingerprints are never returned or logged.
- **Confidence**: high needs score ≥ 0.72 **and** (item similarity ≥ 0.60 or an exact identifier match), so category, place and time alone can never make a strong match. Medium is ≥ 0.48. Matches are listed from 0.18, ranked by score, then distance, then id (top 10).

Candidate retrieval (always the same college, opposite open status): pgvector nearest neighbours for photo and text vectors, PostGIS proximity (50 km), the 100 newest reports, **exact fingerprint candidates** and **brand/model-word candidates** (report text or a current photo's safe search text). With pgvector ≥ 0.8 each query runs with `SET LOCAL hnsw.ef_search = 100` and `hnsw.iterative_scan = relaxed_order`, so the HNSW index keeps scanning until enough rows pass the college/status/provider filters (without it, only about 40 global neighbours are examined before filtering and valid candidates can be missed); older pgvector keeps the plain query. SQLite uses the 500 newest reports plus the fingerprint (checked in Python) and brand-word sources. Vectors are compared only when their provider identities are compatible; text falls back to lexical overlap when vector provenance is unavailable or incompatible.

The match API returns the score, `item_similarity`, `context_similarity`, every signal with a label, effective weight and strength (strong ≥ 0.75, moderate ≥ 0.50, weak), `exact_identifier_match` (a boolean) and plain evidence such as "Strong visual similarity", "Both photos are mostly black", "Brand text matches the report", "Both photos show the same identifying code", "About 180 m apart" and "Reported about 2 days apart". Evidence never quotes OCR words, serials, fingerprints or the private verification question.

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

## College email verification

Every account must prove it owns its email address before using CampusPulse, in every college. Domain or join-code rules still decide **membership**; verification is an extra **ownership** check.

- Registration creates the account (signed in, but unverified) and emails a verification link. The account can only use `GET /api/auth/me` and the resend endpoint until it is verified; every campus endpoint (reports, photos, matches, claims, notifications, stats, dashboard) returns `403`. The server enforces this; the web app's redirect to `/verify-email` is only for convenience.
- Links look like `FRONTEND_URL/verify-email#token=…`. The token is in the URL fragment, so it never reaches a server or its logs. The page removes it from the address bar and only sends it after the person presses **Verify my email**, so mail scanners that open links cannot use it up.
- Tokens are `secrets.token_urlsafe(32)` (256 bits); only SHA-256(token) is stored. Each link works once, expires after **24 hours**, and requesting a new link revokes the previous one. Invalid, expired, used and revoked links all get the same `400 "This link is invalid or has expired"`. Confirming returns no account data and signs nobody in.
- Resend limits (per user, counted from the token history, no Redis): at least **60 seconds** between emails, at most **5 per hour** and **10 per day**; over a limit the API returns `429` with `Retry-After`, and `/api/auth/me` reports `verification_resend_available_at` for the countdown.
- Admins must be verified: the dashboard requires a verified admin, and `python -m app.cli admins grant` refuses unverified accounts. There is no command or endpoint that marks an email verified without the emailed link.
- Existing accounts created before this feature start unverified. Accounts whose address is not on the college's domain (for example older personal addresses) cannot verify until an email-change feature exists; their existing reports and claims stay as they are.

**Email delivery** (`EMAIL_BACKEND`): `console` (default; prints the email, including the link, to the API's output — local development only), `smtp` (real delivery with Python's standard `smtplib`; works with any provider that offers SMTP), or `memory` (tests). Emails are sent after the database commit; a failed send never fails registration and is logged without the token, link or credentials.

To deliver real email with Docker Compose, add these to your own `.env` (they are not set for you): `EMAIL_BACKEND=smtp`, `EMAIL_FROM` (a sender address your provider allows), `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY` (`starttls` on 587 or `ssl` on 465) and `FRONTEND_URL` (the address people open in their browser). Then rebuild/restart the API. See `.env.example`.

## Photo analysis (image intelligence)

After a photo is uploaded, the API cleans it as before (format check, size/pixel limits, EXIF rotation, resize, re-encode, metadata stripped), stores it, computes the existing match vector, and responds. **Then**, in a background task, it analyses the stored cleaned photo. The upload never waits for or fails because of this step; a failure is recorded as `failed` with an error code and the photo, its vector and the report stay as they are.

Each analysis (`item_image_analyses`, one row per item, tied to the exact photo file) holds:

- **Colours**: named colours (black, white, gray, brown, beige, red, orange, yellow, green, teal, blue, navy, purple, pink) with approximate shares, from a 64 px thumbnail with the centre weighted up to 5x more than the corners. Deterministic, Pillow only. It is a centre weighting, not object segmentation.
- **Visible text** (Tesseract 5, English, `--psm 11`, CPU, 20 s limit per photo). **Raw OCR text is never stored, returned or logged.** It is classified in memory:
  - *safe terms*: brand, product, material and colour words from a fixed vocabulary, plus short model codes such as `750ml` or `510bt`. Every other word is dropped, which is what keeps names on ID cards and notebooks out of the database;
  - *identifier-like strings* (labelled serial numbers, service/asset tags, IMEIs, long letter+digit codes): stored **only** as HMAC-SHA256 fingerprints keyed by `IMAGE_IDENTIFIER_HASH_SECRET` and scoped to the college. With no secret configured they are discarded;
  - *sensitive personal information* (emails, phone numbers, Aadhaar-style 12-digit and card-like digit runs, roll/student/registration numbers, ID-card fields): discarded; only a `sensitive_text_detected` flag is kept.
- **Labels** (optional, `ATTRIBUTE_BACKEND=clip`): probable object type and material from CLIP zero-shot classification over fixed lists, kept only above a confidence floor. These are probabilities, not detections.
- `status` (`pending`, `done`, `failed`, `skipped`), `analyzer_version` and `error_code` (`ocr_unavailable`, `ocr_failed`, `attributes_unavailable`, `image_unreadable`, `image_missing`, `analysis_error`).

Who sees what:

- **Owner and college admins**: `GET /api/items/{id}/image-analysis` and the "What we detected" panel on the report page: colours, labels, safe brand/model words, whether text or an identifying code was found (as a count), and a warning to crop the photo when sensitive text was detected. Never raw text, identifier values or fingerprints.
- **Other members**: nothing from OCR directly. Search (`GET /api/items?q=`) also matches colour names, labels and safe brand/model words, always within the member's own college; fingerprints are never searchable. Matches carry an `evidence` list such as "Both photos are mostly black", "Both photos show matching visible text" or "Both photos show the same identifying code", which says *that* something agrees, never what it is.
- `ItemOut` and `image_metadata` are unchanged; analysis data is never added to them.

Lifecycle: a new or replaced photo resets the row to `pending` in the same transaction, and a late result for an older photo is discarded. When a claim is approved and the item is resolved, its OCR terms, fingerprints, text count and sensitive flag are deleted and search text is rebuilt from colours and labels only; re-analysing a resolved item never stores text again. Old photo files are still not deleted when replaced.

Matching uses this evidence (colour, brand text, object type and fingerprints; see Matching and AI providers). Match notifications for a newly uploaded photo wait until its analysis has finished (done, failed or skipped) and then run once. BackgroundTasks run inside the API process, so a restart while a photo is pending leaves its row `pending` (and its notifications unsent); `images analyze --missing-only` is the recovery step.

Analyse photos uploaded before this feature (or re-run after changing OCR/labels):

```powershell
docker compose exec api python -m app.cli images analyze                  # every college, one item at a time
docker compose exec api python -m app.cli images analyze --missing-only   # only photos without a finished analysis
docker compose exec api python -m app.cli images analyze --college default
```

The command is safe to repeat (one row per item, upserted), prints only ids, statuses and counts, and never crosses colleges. It sends **no** match notifications unless `--notify` is given (the pair key still prevents duplicates).

**Optional CLIP labels.** The normal API image has no torch. To add CPU-only CLIP (about 1.4 GB more image, about 1.5 GB RAM when loaded; the CUDA build is never installed and the build fails if it is):

```powershell
docker compose -f docker-compose.yml -f docker-compose.clip.yml build api
docker compose -f docker-compose.yml -f docker-compose.clip.yml run --rm api python -m app.cli images clip-check   # downloads weights once (about 600 MB, needs internet)
docker compose -f docker-compose.yml -f docker-compose.clip.yml up -d
```

Weights live in the `clip-models` volume; normal startup never downloads them (CLIP loads on the first photo). `clip-check` runs one real inference and fails unless the model actually produced a vector. The override sets only `ATTRIBUTE_BACKEND=clip`: `AI_PROVIDER` (the vector used for matching) is not changed. Without the build or the weights, analysis continues with colours and OCR and records `attributes_unavailable`.

## Notifications

Notifications are created only by the server (`backend/app/notifications.py`), stored per recipient, and scoped to the recipient's college:

| Type | When | Recipient |
|---|---|---|
| `MATCH_FOUND` | A new report, or a new photo once its analysis has finished, gives a high-confidence match: score ≥ 0.72 **and** item similarity ≥ 0.60 or an exact identifier match. Nothing is sent while the photo's analysis is pending. | Owner of the existing counterpart report (never the new report's owner, never a self-match) |
| `CLAIM_SUBMITTED` | A claim is left pending (correct answer, or no private question). Wrong answers do not notify. | Item owner (not college admins) |
| `CLAIM_APPROVED` | A claim is approved | Claimant |
| `CLAIM_REJECTED` | A claim is declined, or closed because another claim was approved | Claimant |
| `ITEM_RECOVERED` | A college admin (not the owner) approves a claim | Item owner |

Each (recipient, dedupe key) can exist only once, so retries and repeated match scans never duplicate a notification. Claim notifications commit atomically with the claim change; match notifications are written after the report is saved and can never fail the report or upload. Messages never contain private questions or answers, emails or scores. The web app polls the unread count about once a minute while the tab is visible. Email delivery is not implemented. Historical events from before this feature were not backfilled; My Activity still shows the full claim history.

## API overview

- `GET /api/colleges` (public: colleges open for sign-up, with domain hints; never join-code hashes)
- `POST /api/auth/register` (requires `college_id`, plus `join_code` when the policy needs it; sends the first verification link), `POST /api/auth/login`, `GET /api/auth/me` (includes the user's college, map centre and `email_verified`, `email_verified_at`, `verification_resend_available_at`)
- `POST /api/auth/verify-email/send` (signed in, unverified allowed; `202`, or `429` + `Retry-After`), `POST /api/auth/verify-email/confirm` (public; body `{"token": "…"}`)
- `GET /api/items?status=&category=&q=` (`q` also searches safe photo details), `GET /api/items/{id}`, `POST /api/items`, `POST /api/items/{id}/image` (members only, college-scoped; photo analysis runs after the response)
- `GET /api/items/{id}/image-analysis` (report owner or college admin only; safe fields only)
- `GET /api/items/{id}/matches` (score, item/context similarity, labelled signals, effective weights, `exact_identifier_match` and plain `evidence`), `GET /api/stats` (members only, college-scoped)
- `GET /api/items/{id}/claim-question`, `POST /api/items/{id}/claims`
- `GET /api/claims`, `PATCH /api/claims/{id}` (owner/admin review)
- `GET /api/dashboard` (admin of the user's own college), `GET /health`
- `GET /api/notifications?unread_only=&limit=&before_id=` (newest first, at most 100 per page), `GET /api/notifications/unread-count`, `PATCH /api/notifications/{id}/read`, `POST /api/notifications/read-all` with optional `{"up_to_id": n}` (own notifications only; others' return 404)

## Demo walkthrough

No demo account or personal-looking seed data is inserted automatically. First create a college with the CLI (above). For a clean walkthrough, register two accounts in that college in separate browser sessions: use the first to report a lost item with a photo; use the second to report a found counterpart with a photo and private verification question; open the lost report to view the match explanation; claim the found report using the first account; then review and approve it as the found-item owner. The API tests use disposable synthetic fixture accounts and images.

## Verification status

### Automated checks

- Python compilation (`compileall`): passed.
- Backend test suite (Windows, no Tesseract): **161 passed, 8 skipped** (including 27 two-college isolation tests, 23 notification tests, 28 email-verification tests, 22 photo-analysis tests, 18 Phase 9 matching tests and 18 migration tests). Skipped: the 6 PostgreSQL tests (need `TEST_POSTGRES_ADMIN_URL`), the real-Tesseract test (needs the binary) and the CLIP test (needs `RUN_CLIP_TESTS=1` and the weights).
- Same suite inside the API Docker image against the Compose PostgreSQL: **168 passed, 1 skipped** (CLIP), including the real-Tesseract OCR test and **6 PostgreSQL tests** (notifications, email verification, photo analysis, and iterative HNSW retrieval proving that a same-college neighbour hidden behind 300 closer rows of another college is missed without `hnsw.iterative_scan` and found with it). They create and drop their own `campuspulse_test_*` database.
- Optional CLIP build: `images clip-check` and the CLIP integration test ran real CPU inference in Docker (torch 2.14.1+cpu, no CUDA, 512-dimensional vector). Label quality on real campus photos has not been evaluated.
- Matching tests: the original 6 plus 18 Phase 9 tests (formula, groups, identifiers, colour, OCR, CLIP, missing data, retrieval, ranking, thresholds, notification timing and privacy). Eight deliberate mutations of key guards (gate, shared fingerprints, pending skip, college filter, backfill notify, "Other", background cap, identifier lift) were each caught.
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
- CLIP inference was verified in the optional Docker build (CPU, weights downloaded once). Matching with `AI_PROVIDER=clip` embeddings has not been evaluated, and the default stack does not include CLIP.

This verification describes a college/resume MVP and does not certify the application as production-ready.

## Known limitations

- Matching weights (0.65/0.35 and the per-signal shares) are initial heuristics, not trained or calibrated: there is no labelled evaluation data yet (the live data has 6 items and one usable positive pair). A future evaluation set could pair approved claims with the claimant's own lost report, add "This is mine / Not mine" feedback on match cards, and photograph a few dozen real objects twice; weights should only change after measuring precision at the top results and at the notification threshold.
- Notifications are sent once per pair: a pair whose score later rises is not re-notified. Different fingerprints are not used as negative evidence (OCR misreads are common). A restart while a photo is pending delays its notifications until `images analyze --missing-only` runs.
- Offline image features are lightweight similarity signals and do not recognize item semantics like a trained image model.
- Campus coordinates in the form are examples; map-based location selection/geocoding is not included.
- Email ownership is verified by link, but there is no email-change flow, no cleanup of unverified accounts that claim someone else's address, and no OTP alternative. Join codes have no rate limiting beyond slow hashing, and registration still reports when an email is already registered.
- Uploaded photos are served from `/uploads` by unguessable file names without an authentication check, so a leaked photo URL can be opened by anyone.
- Moving a user (and their reports and claims) to another college is not supported by the CLI.
- Photo analysis: colours are centre-weighted, not segmented; Tesseract reads flat, high-contrast labels well and curved or small text (bottles, device engravings) poorly; the safe-word vocabulary is a fixed list, so unlisted brands are dropped; the sensitive-text rules are pattern-based and can miss or over-flag. Analysis evidence does not affect scores yet. Replaced photo files are not deleted. The API container runs as root, as before.
- Notifications arrive by polling (about once a minute while the tab is visible), not push. There is no email delivery and no retention/cleanup job yet.
- Production use needs HTTPS, operational secret management, backup/retention policy, monitoring, and deployment tests against actual PostgreSQL/PostGIS and Docker.
