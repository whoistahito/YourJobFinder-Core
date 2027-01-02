# AGENTS.md

## Big picture (what runs)
- Two entrypoints:
  - **API**: `app.py` (Flask, built by `infrastructure/app_factory.py`). Public routes: `POST/DELETE /user`, `POST /login`, `GET /auth/<token>`, `POST /auth/logout`, `GET /confirm/<token>`, `GET /users/_health/matches`, `GET /`. Session-gated Account dashboard routes: `GET /account`, `GET/PATCH /users/<id>/profile`, `GET /users/<id>/matches`, `PATCH /users/<id>/matches/<int:match_id>`, `PATCH /users/<id>/settings`, `POST /users/<id>/resend-confirmation`. Sends the confirmation email in-request on signup.
  - **Scheduled job**: `main.py` is a **one-shot** pass that scrapes, matches, and emails each eligible Search Profile (confirmed, active, not Digest-paused), then exits. A platform scheduler (Coolify Scheduled Task → `python main.py`, daily) drives the cadence; it is no longer a resident loop. Email/adapters and single-profile `notify_user()` live in `notifications.py`; the parallel daily orchestrator lives in `application/daily_digest.py`.
- DB is **Flask-SQLAlchemy** (`extension.py`) with migrations via **Flask-Migrate/Alembic** (`migrations/`).

## Repo map (start here)
- `app.py`: production entrypoint; calls `infrastructure/app_factory.create_app()` with the DB URI (gunicorn targets `app:app`).
- `infrastructure/app_factory.py`: app factory; configures the CORS allowlist, cookie security, session helpers, backoffice blueprint, write-origin guard, and all public plus session-gated Account dashboard routes.
- `main.py`: one-shot scheduled-job entrypoint — wraps `notifications.notify_all_confirmed_users()` in `app.app_context()` and exits.
- `application/daily_digest.py`: `DailyDigestPipeline` + `ProfileTask`/`ProfileOutcome` + matcher helpers. Runs one paced search producer, a bounded profile pool, and a shared bounded matcher pool; workers do no DB access, so the main thread snapshots profiles and persists outcomes.
- `notifications.py`: email composition/sending (`send_welcome_email`, `notify_jobs`), direct single-profile `notify_user()`, the daily entrypoint `notify_all_confirmed_users()` (snapshots eligible profiles, runs `DailyDigestPipeline`, persists outcomes), and backoffice test senders. No `app` import / no `app_context()` wrapping; callers supply the context (the Flask request for the signup welcome email; `main.py` for the daily batch).
- `db/models.py`: `User` (+ `digest_paused`, `Skill`/`Experience`/`Education`), `SentEmail` (composite PK unchanged), `UserSession`, `SearchProfileAlias`.
- `db/database_service.py`: thin managers (`UserManager`, `SessionManager`, `UserEmailManager`) around SQLAlchemy queries/commits, plus session token hashing, profile alias resolution, SentEmail re-keying.
- `domain/matched_job.py`: frozen `MatchedJob` entity (`status` defaults to `new`, valid `new|saved|archived`; `score` is 0-100 or `None`).
- `domain/job_match_repository.py`: `JobMatchRepository` port (`list_for_user`, `save`, `update_status`, `delete_for_user`).
- `infrastructure/job_match_repository.py`: `OrmMatchedJob` (`job_matches` table) and `SqlAlchemyJobMatchRepository`.
- `scrapers/google_scraper_service.py`: posts to an external Google scraping API using bearer token.
- `scrapers/google_scraper_models.py`: Pydantic models `GoogleJobPosting` and `GoogleScrapeResponse`; `to_job_posting()` maps into the unified domain `JobPostingModel`.
- `scrapers/linkedin/`: LinkedIn scraper package — renders LinkedIn's guest search URL through Cloudflare Browser Rendering. `linkedin_html.py` (URL builder + HTML parser), `models.py` (`LinkedInJobPosting`, maps to `JobPostingModel`), `scraper_service.py` (`scrape_linkedin`).
- `domain/job_posting.py`: unified `JobPostingModel` (frozen dataclass) — the posting shape the notification pipeline consumes.
- `job_matching/job_matching_service.py`: calls the external job-matching API; exposes `match(job_description, user_profile) -> float`.
- `job_matching/job_matching_models.py`: Pydantic models `UserProfile`, `Requirements`, `SimilarityScore`, `JobMatchingResponse`.
- `email_manager.py`: `send_email(body, subject, to, is_html=True, sender=None)` via Cloudflare Email Service. `sender` is the from-address (welcome@ for signup, notification@ for job updates); defaults to the welcome sender.
- `html_render.py`: HTML-heavy templates (welcome email, login nudge, daily Digest cards). Digest unsubscribe href uses the `unsubscribe_url` override when set, else `?sub=<user_id>` when a profile id is passed, else the legacy `email`/`position`/`location` query.

## File notes
### `main.py` / `notifications.py` / `application/daily_digest.py`
- `main.py` is the **one-shot** scheduled-job entrypoint: `with app.app_context(): notify_all_confirmed_users()`, then exits. Run it on a schedule (Coolify Scheduled Task), not as a resident process.
- Confirmation emails are **event-driven**: `send_welcome_email(user, *, raise_on_error=False)` is called from the `POST /user` handler (`app_factory.py`) right after the user row commits; the resend-confirmation route calls it with `raise_on_error=True` so failures can return 500. No polling, no `is_new` sweep.
- Digest eligibility: `UserManager.get_notified_users()` returns profiles matching `is_confirmed=True, is_active=True, digest_paused=False` (confirmed AND not Admin-paused AND not Digest-paused). Admin pause (`is_active`) and per-profile user Digest pause (`digest_paused`) are independent; admin reactivation does not clear `digest_paused`.
- `JOB_MATCH_THRESHOLD = 0.35` (defined in `application/daily_digest.py`, re-exported by `notifications.py`) — jobs scoring below this are silently skipped. Set to `0.0` to disable filtering.
- Helper `get_user_profile(user) -> Optional[UserProfile]`: returns `None` when the profile has no skill, experience, or education rows; otherwise converts the SQLAlchemy relations into a `UserProfile` (skills → `skills`, experiences → `experiences`, educations → `qualifications`).
- Single-profile path (`notify_user(user, jobs_cache=None)`, used by tests/direct callers):
  1. Direct guard at entry: skip unconfirmed, Admin-paused, or Digest-paused profiles before scraping.
  2. `find_jobs(...)`: both scrapers return the unified `JobPostingModel`; Google results first, then LinkedIn appended, deduped by link per run (`_dedupe_by_link`). Cross-run dedupe is DB-backed via `SentEmail`.
  3. Build `UserProfile` once (only if `get_user_profile(user)` is not `None`).
  4. For each job: skip if already sent; if user has a profile **and** the job has a `description`, call `match()` and skip if score < threshold; fail-open on matcher errors.
  5. Send first, then record each sent job: `notify_jobs(..., user_id=user.id)` (keyword-only `user_id`), then `UserEmailManager.add_sent_email(...)` and `MatchedJob` (status `new`) via the repository.
- Daily batch path (`notify_all_confirmed_users()` → `DailyDigestPipeline.run()`):
  1. Main thread loads `UserManager.get_notified_users()`, snapshots each eligible profile into an immutable `ProfileTask` (including its `UserProfile` and preloaded `SentEmail` URLs via `UserEmailManager.get_sent_urls()`), and keeps all DB work on the main thread.
  2. A single search-producer thread groups profiles by `(position, location, country_code)` and calls `find_jobs()` once per unique search. The Google scraper's process-wide 60s throttle paces this producer; profiles sharing a search reuse the result.
  3. As each search returns, its profiles are submitted to a bounded profile pool (`DIGEST_PROFILE_WORKERS`, default 4). Each worker filters already-sent URLs, matches through one shared matcher pool (`JOB_MATCH_WORKERS`, default 4, capped at 16 total across all profiles), calls `notify_jobs(...)`, and returns a `ProfileOutcome`.
  4. The main thread persists each outcome as it completes (`SentEmail` + `MatchedJob`) and logs per-profile/total durations. Search, profile, and matcher pools are shut down before return. One profile/search failure is caught and logged without blocking the rest.
  5. Operational sizing: the Google pace (60s × number of distinct active search keys) is the hard floor; matching/emailing overlap that wait. Size the Coolify scheduled-task timeout above that estimate with headroom (e.g. 3600s), not just above the old 300/900s values. The start log prints profile count, unique search count, and worker counts.

### Account dashboard, sessions, and profile edits (`infrastructure/app_factory.py`, `db/database_service.py`)
- **Signup**: `POST /user` creates a Search Profile (Account = all `users` rows sharing one lowercased email). It returns 201 `{"message": "User added successfully!"}` for new and duplicate submissions; no session cookie and no `user_id` in the response. The welcome/confirmation email is sent only for a newly created row.
- **Confirmation**: `GET /confirm/<token>` sets `is_confirmed=True`, clears the token, creates an Account session, and redirects to `${FRONTEND_BASE}/confirm-email/success?uid=<profile id>`; an invalid token redirects to `${FRONTEND_BASE}/confirm-email/error`.
- **Magic link**: `POST /login` sends a single-use link (30-minute expiry) for a confirmed Account, or a signup nudge/confirmation resend for unknown/unconfirmed emails; known and unknown emails return the same 200 message (3 attempts per 15 minutes per email, then 429). `GET /auth/<token>` consumes the token, creates an Account session, and redirects to `${FRONTEND_BASE}/dashboard/<newest confirmed profile id>`; invalid or expired tokens redirect to `${FRONTEND_BASE}/login?state=expired`.
- **Sessions**: `SessionManager` stores an opaque `secrets.token_urlsafe(32)` token only as its SHA-256 hex in `user_sessions.token_hash`, with a fixed 30-day expiry. Cookie `yjf_session`: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age=2592000`, host-only, `Secure` defaults true and is configurable via `create_app(user_cookie_secure=...)` or env `user_cookie_secure`. Subscriber sessions are DB-backed; Flask `SECRET_KEY` and `SESSION_COOKIE_*` remain backoffice-only.
- **Account dashboard routes**: missing or invalid cookie returns 401 `{"message":"Authentication required"}`; unknown profile or one whose lowercased email does not match the session email returns 404 `{"message":"Unknown user"}` (auth checked first). Unconfirmed and Admin-paused profiles remain accessible. `GET /account` lists all Account profiles newest-first (`user_id`, `position`, `location`, `job_type`, `is_confirmed`, `is_active`, `digest_paused`, `created_at`). `GET /users/<id>/matches` includes each Match's `status` and defaults to the last 30 days (`?older=1` returns full history). `PATCH /users/<id>/matches/<int:match_id>` accepts `{"status": "new"|"saved"|"archived"}`. `PATCH /users/<id>/settings` accepts `{"digest_paused": bool}` (per-profile Digest pause; `is_active` is admin-only Admin pause). `POST /users/<id>/resend-confirmation` returns 409 if confirmed, 429 after 3 requests per 15 minutes per profile, 500 on mail failure, 200 on success. `GET /users/_health/matches` is public for the compose healthcheck.
- **Profile edit**: `PATCH /users/<id>/profile` accepts `position`, `job_type`, `location`, `country_code`, `skills` (1-10), `experiences` (1-3), `educations` (1-3); `email` is read-only; line/control characters are rejected; validation errors return 400 `{"message","errors"}`; a collision with another live profile of the same Account/role/location returns 409. Existing `job_matches` are kept and the next daily scan uses the edits (no on-demand scan). When `position` or `location` changes, `SentEmail` rows for the old triple are re-keyed collision-safely to the new triple and the old triple is recorded in `search_profile_aliases`; skills/job_type-only edits do not re-key or record an alias.
- **Unsubscribe/delete**: `DELETE /user` is public and accepts `{"user_id": "<profile id>"}` or the legacy `{"email","position","location"}` triple (resolved against live profiles first, then `search_profile_aliases`). Valid bodies always return 200 `{"message":"Unsubscribed."}`. It deletes the profile, its children, `job_matches`, and aliases, keeps `SentEmail`, and revokes all sessions for the Account email when the last profile is removed. Session-gated routes require auth before ownership lookup, so missing cookie on an unknown profile is 401.
- **CORS/origin**: CORS for non-`/backoffice` routes uses `FRONTEND_ORIGINS` with `supports_credentials=True` (no wildcard). Mutating non-`/backoffice` requests carrying a present, non-allowlisted `Origin` header get 403. `FRONTEND_BASE_URL` sets the frontend redirect base.

### `scrapers/google_scraper_service.py`
- Thin client for the external Google scraping API.
- `scrape_google(title, location, limit=10)`:
  - Builds query string: `"{title} jobs in {location}"`.
  - **Throttles calls**: at least 60s elapse between any two requests (`_throttle()` in the service, process-wide, applies to every caller including the daily per-user loop); the interval also counts failed calls because a failed call still hits the scraper API.
  - `POST`s to `google_scraper_url` with JSON `{query, limit}` and `Authorization: Bearer <google_scraper_token>`.
  - Raises on non-2xx (`response.raise_for_status()`), parses the JSON into `GoogleScrapeResponse`, then maps its jobs to the unified model → returns `list[JobPostingModel]`; on any error logs and returns `[]`.
- Expectation: this module does **not** scrape directly; it delegates to a separate service behind `google_scraper_url`.

### `scrapers/linkedin/` (Cloudflare Browser Rendering)
- Adapted from the standalone experiment repo `linkedin_scraper` (`cloudflare_scrape.py`).
- `linkedin_html.build_search_url(keyword, location, start=0)`: builds LinkedIn's guest (logged-out) search fragment URL: `https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=&location=&start=` (blank parts omitted).
- `linkedin_html.parse_search_html(html)`: parses the rendered fragment (each job is a `div.base-card`); strips tracking params from links (stable dedupe key); skips cards with missing title/company/link via warning, never raises.
- `scraper_service.scrape_linkedin(keyword, location, limit=10)`:
  - `POST`s to `https://api.cloudflare.com/client/v4/accounts/{account_id}/browser-rendering/content` with `{url, rejectResourceTypes: ["image", "script"]}` and `Authorization: Bearer <cloudflare_browser_token>`.
  - Response `result` field is the HTML; parse → `LinkedInJobPosting` cards, mapped via `to_job_posting()`, sliced to `limit` → returns `list[JobPostingModel]`.
  - Fail-open contract like the Google scraper: HTTP errors / bad responses → logged, returns `[]`.
- LinkedIn list results have **no description** → matcher is skipped for them (all included), consistent with the "no description" rule below.

### `job_matching/job_matching_service.py`
- Thin client for the external job-matching/scoring API.
- `match(job_description: str, user_profile: UserProfile) -> float`:
  - `POST`s to `job_matcher_url` with `Authorization: Bearer <job_matcher_token>`.
  - Payload includes `modelId` (extractor model), an `extractionPipeline` dict (extractor + judge model IDs), `inputText` (job description), and `userProfile` (serialized via `.model_dump()`).
  - Parses response into `JobMatchingResponse` and returns `similarityScore.score` (0.0–1.0).
  - Raises on HTTP errors; callers should handle exceptions and fail-open.

## Key data flows (follow the call chain)
- **Create Search Profile**: `POST /user` → `UserManager.add_user(...)` (returns the new `User`, or `None` if a duplicate) → inserts `users` row with `is_confirmed=False`, `confirmation_token=<uuid>` and optional related rows. On a new row the handler calls `notifications.send_welcome_email(user)` in-request (failure is logged, signup still 201). Duplicate submissions also return 201 with the same message, no welcome email. Response never sets a session cookie or returns `user_id`.
- **Confirm Search Profile**: `GET /confirm/<token>` → `UserManager.confirm_user(token)` sets `is_confirmed=True` and clears token, `SessionManager.create_session(user.email)` creates a session, then redirects to `${FRONTEND_BASE}/confirm-email/success?uid=<user.id>` and sets the session cookie. Invalid token redirects to `${FRONTEND_BASE}/confirm-email/error`.
- **Magic-link sign-in**: `GET /auth/<token>` → `UserManager.consume_login_token(token)` (single use) → creates session for the profile's email, redirects to `${FRONTEND_BASE}/dashboard/<user.id>` and sets the cookie; invalid token redirects to `${FRONTEND_BASE}/login?state=expired`.
- **Account dashboard read/edit**: session cookie → `SessionManager.get_session` (hashes token) → lowercased email ownership check across `users` rows → `GET /account`, `GET/PATCH /users/<id>/profile`, `GET /users/<id>/matches`, `PATCH /users/<id>/matches/<int:match_id>`, `PATCH /users/<id>/settings`, `POST /users/<id>/resend-confirmation`. Missing/invalid session = 401; unknown/unowned profile = 404.
- **Unsubscribe**: `DELETE /user` with `user_id` or legacy triple → `resolve_profile` (live first, then alias) → `repo.delete_for_user` → `UserManager.delete_profile` (children + aliases cascade) → if no profiles remain for the email, `SessionManager.delete_sessions_for_email`. `SentEmail` rows are kept. Always 200 for valid bodies.
- **Scheduled daily notify**: `python main.py` → `notify_all_confirmed_users()` → `UserManager.get_notified_users()` (confirmed AND active AND not digest_paused) → main thread snapshots `ProfileTask`s with preloaded sent URLs → `DailyDigestPipeline` runs a single paced search producer (one `find_jobs(...)` per unique `(position, location, country_code)`), a bounded profile pool, and one shared bounded matcher pool:
  1. Search producer calls `find_jobs(...)`: `scrape_google(position, location, 10)` + `scrape_linkedin(position, location, 10)` (both → unified `JobPostingModel`) merged/deduped; Google's global 60s throttle paces this thread.
  2. Each profile worker filters preloaded sent URLs, builds the profile from its snapshot, and submits matchable jobs (description present, profile non-empty) to the shared matcher pool; failures fail-open.
  3. `notify_jobs(..., user_id=user.id)` → `create_job_card(job)` × N → `get_html_template(..., user_id=user.id)` (unsubscribe link `?sub=<profile_id>`) → `send_email(...)`.
  4. Main thread receives each `ProfileOutcome` and writes `SentEmail` + `MatchedJob` (status `new`); workers never touch the DB.

## Configuration / env vars (see `credential.py`)
- DB: `db_host`, `db_port`, `db_name`, `db_username`, `db_password` (`credential.get_db_uri()` builds the URI). In prod `db_host=ssh-tunnel` — the app connects to the **autossh sidecar** (`docker-compose.yml`), which forwards to the remote Postgres. The app has no SSH code; the sidecar's tunnel is configured via `SSH_HOST`, `SSH_USER`, `SSH_PORT`, `SSH_DB_HOST`, `SSH_DB_PORT`. The private key is **not** an env var — it lives on the backend host at `/data/jobfinder/id_ed25519` (chmod 600) and is mounted read-only into the sidecar as `/keys` (a **directory** mount; override the host dir with `SSH_KEY_DIR`). Env-injected keys were abandoned: Coolify truncates long env values and flattens multi-line ones, and its single-*file* bind mounts are created as directories — only a directory mount is reliable. The matching public key is in the DB server's root `authorized_keys`.
- Cloudflare (single `CloudflareCredential` in `credential.py`): `cloudflare_email_token`, `cloudflare_account_id` (**required** — its hardcoded fallback was removed, set `CLOUDFLARE_ACCOUNT_ID` in Coolify), `cloudflare_browser_token` (**required**, Browser Rendering for LinkedIn), `cloudflare_email_welcome_from`, `cloudflare_email_notification_from`. `docker-compose.yml` maps them from `CLOUDFLARE_*` Coolify vars.
- Scraper API: `google_scraper_url`, `google_scraper_token`.
- Job Matcher API: `job_matcher_url`, `job_matcher_token`, `extractor_model`, `judge_model`.
- Digest concurrency: `DIGEST_PROFILE_WORKERS` (default 4, max 16) and `JOB_MATCH_WORKERS` (default 4, max 16), mapped through `docker-compose.yml`; worker threads share one matcher pool.
- Cloudflare Browser Rendering: `cloudflare_browser_rendering_base_url` is an optional local/test override for the Browser Rendering API base URL; it defaults to `https://api.cloudflare.com/client/v4`.
- Account dashboard/session (all optional, in-code defaults, no new required env vars): `FRONTEND_BASE_URL` default `https://yourjobfinder.website` (frontend redirect base); `FRONTEND_ORIGINS` comma-separated allowlist default `https://yourjobfinder.website,https://www.yourjobfinder.website` (CORS with `supports_credentials=True`); `user_cookie_secure` default true. `create_app` also accepts `frontend_base`, `frontend_origins`, and `user_cookie_secure` overrides for tests.

## Project-specific conventions / gotchas
- The worker does DB work only inside `with app.app_context():` blocks (see `main.py`). If you add DB access elsewhere in the worker, keep this pattern.
- Duplicate prevention is **DB-backed** (`SentEmail` composite primary key: `email + job_url + position + location`, unchanged by the Account dashboard work). This is why `UserEmailManager.is_sent(...)` requires all 4 fields. Editing a profile's `position` or `location` re-keys its old `SentEmail` rows collision-safely to the new triple and records the old triple in `search_profile_aliases`; `skills`/`job_type`-only edits do not re-key. Legacy unsubscribe links resolve live profiles first, then aliases.
- Admin pause (`users.is_active`) and per-profile user Digest pause (`users.digest_paused`) are independent. Digest eligibility is confirmed AND `is_active` AND NOT `digest_paused`, and `notify_user()` repeats the guard. Reactivating an Admin-paused profile does not clear `digest_paused`; unconfirmed or Admin-paused profiles can still sign in and use the Account dashboard.
- Subscriber sessions are DB-backed in `user_sessions` (SHA-256 token hashes, 30-day fixed expiry) and must not use Flask `SECRET_KEY`/`SESSION_COOKIE_*`, which are backoffice-only. `FRONTEND_BASE_URL`, `FRONTEND_ORIGINS`, and `user_cookie_secure` are optional with in-code defaults.
- `GET /users/<id>/matches` is session-gated (it is no longer public); only `GET /users/_health/matches` stays public for the compose healthcheck.
- Job cards expect the unified `JobPostingModel` (see `html_render.create_job_card`); fields accessed: `title`, `company`, `location`, `date_posted`, `link`.
- `scrapers/` and `job_matching/` are proper Python packages (each has an `__init__.py`). Always import them with their full package path (e.g. `from scrapers.google_scraper_service import scrape_google`); the LinkedIn one is the `scrapers.linkedin` subpackage (`from scrapers.linkedin.scraper_service import scrape_linkedin`).
- Job matching is **opt-in per user**: users without any skills/experiences/educations skip the matcher entirely and receive all scraped jobs. Users with a profile but whose scraped jobs lack a `description` field also skip matching for those jobs.
- The matcher is **fail-open**: if the external matching API errors, the job is included anyway to avoid users missing opportunities. Log the error and move on.
- Deployment URLs are embedded in code/templates (`yourjobfinder.website`, `api.yourjobfinder.website`); frontend redirects use `FRONTEND_BASE_URL` (default `https://yourjobfinder.website`). If you change domains, search across `infrastructure/app_factory.py`, `notifications.py`, `html_render.py`, and `credential.py`.

## Developer workflows (verified from repo files)
- Dependencies are defined in `pyproject.toml` (requires Python `>=3.13`) and there is a `uv.lock` → prefer `uv`.
- Migration head is `l2m3n4o5p6q7` (`migrations/versions/l2m3n4o5p6q7_add_account_dashboard_schema.py`, revises `k1l2m3n4o5p6`): adds `users.digest_paused`, `job_matches.status`, `user_sessions`, and `search_profile_aliases`.
- Common commands:
  - `uv venv && uv sync`
  - Tests include local-HTTP integration tests for the daily Digest pipeline: `pytest -o addopts="" -q tests/integration/test_daily_digest_integration.py` (local stub servers stand in for Google scraper, Cloudflare Browser Rendering, and matcher; Cloudflare email SDK is recorded in-memory).
  - Run API locally: `uv run python app.py` (Flask dev server on `:5000`)
  - Run the daily job once (unbuffered logs): `uv run python -u main.py`
  - Coolify scheduled task sizing: Google pacing gives a minimum wall time of ~60s × distinct active search keys; matching/emailing now overlap that pace. Set the Coolify task timeout comfortably above that (e.g. 3600s) and remember a task timeout that fires leaves the remote `docker exec` command running while Coolify marks the run failed.
  - Apply migrations: `uv run flask db upgrade`
- Deployment: Docker (`Dockerfile` + `docker-compose.yml`) on Coolify. The `web` service runs `gunicorn app:app -c gunicorn_config.py` (binds `0.0.0.0:8080`); a `migrate` service applies migrations on each deploy; the daily `python main.py` runs via a Coolify Scheduled Task. See `credential.py` and `docker-compose.yml` for env vars; dashboard env vars are optional (`FRONTEND_BASE_URL`, `FRONTEND_ORIGINS`, `user_cookie_secure`).
