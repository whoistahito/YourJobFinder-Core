# Backoffice plan

Internal, password-gated admin area for Your Job Finder. Lives in the Core
Flask app and is served at `https://api.yourjobfinder.website/backoffice`
(server-rendered HTML + tiny inline/form CSS, no separate frontend build).
Everything here is internal: no public links, no indexing, no caching.

## Phase 1 — Password gate + test emails (implemented)

### Access / auth
- Password comes from the `BACKOFFICE_PASSWORD` Coolify env var mapped in
  `docker-compose.yml` `x-app-env` to lowercase `backoffice_password:
  ${BACKOFFICE_PASSWORD:-}` (same pattern as every other secret; add
  `backoffice_secret: ${BACKOFFICE_SECRET:-}` too). `BackofficeCredential`
  reads the lowercase container names (optionally falling back to uppercase
  for local dev). If the password is unset/blank, every `/backoffice*` route
  returns 404 (disabled, not exposed) — existing tests with no env stay green.
  Startup / `flask db upgrade` must keep working with no backoffice env.
- Optional `BACKOFFICE_SECRET` signs the Flask session cookie; when absent,
  derive a stable signing key from the password with PBKDF2-HMAC-SHA256 + a
  fixed app label so it survives restarts and works across both gunicorn
  workers. Prefer setting a random `BACKOFFICE_SECRET` in Coolify. Environment
  is read inside `create_app` so tests can inject config; `create_app` also
  accepts backoffice password/secret/cookie-secure overrides for tests.
- Add `ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)` so scheme/IP
  reflect the Coolify proxy (one trusted hop; not a security boundary).
- Scope CORS away from `/backoffice*`: non-backoffice routes use the
  `FRONTEND_ORIGINS` allowlist (default
  `https://yourjobfinder.website,https://www.yourjobfinder.website`, env
  override or `create_app(frontend_origins=...)`) with
  `supports_credentials=True`; no wildcard CORS anywhere. Mutating non-backoffice
  requests carrying a non-allowlisted `Origin` header get 403. Backoffice
  responses add: `Cache-Control: no-store`,
  `X-Robots-Tag: noindex, nofollow`, `X-Frame-Options: DENY`,
  `Referrer-Policy: same-origin`, `X-Content-Type-Options: nosniff`, and a CSP
  allowing only self/inline styles + the font origin, with
  `frame-ancestors 'none'; form-action 'self'; base-uri 'none'`.
- Gate and hardening apply only to `/backoffice*`. Public routes stay
  unauthenticated: `POST/DELETE /user`, `POST /login`, `GET /auth/<token>`,
  `POST /auth/logout`, `GET /confirm/<token>`, `GET /users/_health/matches`
  (compose healthcheck), and `GET /`. Account dashboard routes (`GET /account`,
  `GET/PATCH /users/<id>/profile`, `GET /users/<id>/matches`,
  `PATCH /users/<id>/matches/<int:match_id>`, `PATCH /users/<id>/settings`,
  `POST /users/<id>/resend-confirmation`) use a separate DB-backed subscriber
  session cookie (`yjf_session`) and are not backoffice-gated.
- `POST /backoffice/login` checks the password in constant time, clears any
  prior session (fixation), starts a new session (`HttpOnly`, `SameSite=Lax`,
  `Secure` by default, `Path=/backoffice`, ~12h absolute lifetime,
  `SESSION_REFRESH_EACH_REQUEST=False`) and redirects to `/backoffice/emails`
  (ignore any `next`). Cookie-secure can be overridden via `create_app` for
  tests. The password itself must be high-entropy.
- Failed logins sleep briefly (~0.5s) before showing the generic error — a
  non-locking speed bump, never a shared lockout (Coolify proxy + 2 gunicorn
  workers make per-IP state unreliable, and lockouts are attacker-triggerable
  admin DoS). No failure counter to reset; tests patch `time.sleep`.
- All POSTs (login, logout, send test email, future toggle) require the
  session CSRF token (`hmac.compare_digest`) and verify same-origin
  Origin/Referer when the browser sends it. The login GET seeds the session
  CSRF token; successful login rotates it after `session.clear()`.
- `POST /backoffice/logout` clears the session and redirects to login.
- The test-email send has a short in-memory cooldown (a couple of seconds,
  injectable clock) to avoid mail-bombing from a leaked session.
- Backoffice responses (including 404 when disabled) send `X-Robots-Tag:
  noindex, nofollow`, `Cache-Control: no-store`, `X-Frame-Options: DENY`,
  `Referrer-Policy: same-origin`, `X-Content-Type-Options: nosniff`, and the
  CSP described above (`same-origin`, not `no-referrer`: Chromium turns form
  POST `Origin` into `null` under `no-referrer`, which trips the same-origin
  check; `same-origin` still sends no referrer to other origins).
  Unauthenticated requests to internal pages redirect to `/backoffice/login`.

### Test emails
- `GET /backoffice` redirects to `/backoffice/emails` when authenticated.
- `GET /backoffice/emails` renders the Email tester: one recipient email field
  and a template choice of **Welcome** or **Found jobs**.
- `POST /backoffice/emails/send`:
  - validates the recipient email and template;
  - builds the requested template and sends it with the matching production
    sender (`welcome@…` for welcome, `notification@…` for found jobs);
  - does **not** write `SentEmail` or `MatchedJob` rows and does not touch any
    user account;
  - shows a success or failure notice on the same page (PRG + flash).
- **Welcome test**: uses `get_welcome_message("https://yourjobfinder.website/#test-email")` —
  a harmless fragment on the marketing site, never a `/confirm/<token>` URL —
  sends via welcome@ with subject `[TEST] Confirm your email · Your Job Finder`
  (share a subject constant with production so they cannot drift).
- **Found jobs test**: a dedicated `send_test_found_jobs(email)` in
  `notifications.py` composes 3 fixed sample `JobPostingModel` cards (fictional
  companies Northwind Labs / Acme Robotics / Contoso Logistics, `example.com`
  links, `datetime.date` posted dates, roles Senior Backend Engineer / Backend
  Engineer (Python) / Platform Engineer, Berlin/Remote/Amsterdam) with
  `create_job_card` + `get_html_template`, sample role "Senior Backend
  Engineer" / "Berlin, Germany", and sends via notification@ with subject
  `[TEST] 3 new matches for Senior Backend Engineer`. Never calls `notify_jobs`
  or touches `SentEmail`/`MatchedJob`.
- Recipient input is validated with the existing `_EMAIL_RE` (rejects newlines
  / multiple addresses); errors are generic in the UI, details only in logs.
  Success copy says "accepted for sending" (not "delivered").
- Test subjects are prefixed `[TEST]` so they are recognisable in the inbox;
  the body stays visually identical to production (no test banner).
  `get_html_template` accepts `unsubscribe_url` (override, used by the
  backoffice with a safe placeholder URL so test digests never carry a live
  `/unsubscribe/process` link) and `user_id` (keyword-only; production Digest
  links use `?sub=<profile_id>`). When neither is set it still emits the
  legacy `email` + `position` + `location` link, which `DELETE /user` still
  accepts via live lookup or `search_profile_aliases`. `get_welcome_message`
  keeps its signature. `get_html_template` preheader should escape `position`
  while touching it (existing behavior left in place otherwise).
- `send_email(body, subject, receiver_email, is_html=True, sender=None, *,
  raise_on_error=False) -> bool`: existing fail-soft callers keep the default
  (log, return bool); when `raise_on_error=True` exceptions re-raise and a
  response indicating non-acceptance (permanent bounces / suppressed;
  `delivered`/`queued` considered accepted) raises an email delivery error.
  Backoffice catches it and flashes a generic failure; details go to logs.
- `notifications.py` holds shared `WELCOME_SUBJECT` constant, the safe test
  URL constant, sample jobs, and test send functions (`send_test_welcome`,
  `send_test_found_jobs`) so production and test subjects/paths cannot drift.

### UI
- Server-rendered Jinja templates matching the website's neo-brutalist design:
  warm off-white surfaces, 2px ink borders, zero radius, hard offset shadows,
  precision blue `#006BD2`, Geist font, brand mark tile. One `backoffice`
  blueprint (`url_prefix="/backoffice"`, own `templates/` folder, one inline
  `<style>` in `base.html`; no static route). Templates: `base.html`,
  `login.html`, `emails.html`, and `analytics.html`.
- Base layout: skip link, header brand + nav tabs (Email tester, Analytics),
  logout POST form, `<main>`, flash region.
- Login page: brand mark, "Backoffice", password field (`autocomplete=
  "current-password"`, autofocus, required), submit; generic error via
  `role="alert"`, no throttle-state leakage.
- Email page: form in a `<section aria-labelledby>` with a labelled recipient
  email input (`type="email"`, `required`, `autocomplete="off"`) and a
  `<fieldset><legend>Template</legend>` radio group (Welcome / Found jobs),
  helper text explaining `[TEST]` prefix and no account/DB changes, submit
  button. Success flash `role="status"`, error `role="alert"`; PRG redirects.
- Visible `:focus-visible` outline, ≥24px targets, no blue for small helper
  text, reduced-motion respected. No JS required for phase 1 (no dead tabs or
  custom dialogs).

## Phase 2 — Analytics + active/inactive users (implemented)

### Data model
- `users.is_active` boolean, not null, default `true`, added via migration
  `k1l2m3n4o5p6` (revises `j0k1l2m3n4o5`): `batch_alter_table('users')` adds
  `sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true())`
  (server default backfills existing rows atomically; matches existing
  migration style). Model has Python-side `default=True`. The server default
  stays like `is_new` does. Postgres-native partial/composite indexes can wait
  until analytics volume justifies them; low-selectivity boolean index not now.
- Two independent pauses: **Admin pause** is `users.is_active` (admin-set);
  **Digest pause** is `users.digest_paused` (per-Search-Profile, user-set via
  `PATCH /users/<id>/settings`). Digest eligibility is confirmed AND
  `is_active` AND NOT `digest_paused`. `notify_all_confirmed_users()` reads
  `UserManager.get_notified_users()` (same filter); `notify_user()` repeats the
  guard at entry and skips unconfirmed, Admin-paused, or Digest-paused profiles
  before scraping. Confirmation remains governed only by `is_confirmed`.
  Admin-paused profiles can still sign in (magic links) and view/edit the
  Account dashboard, profiles, and matches; sessions and ownership ignore
  `is_active`. Reactivating an Admin-paused profile resumes the daily scan only
  if the user has not set Digest pause on that profile; admin reactivation does
  not clear `digest_paused`. Public re-signup of an Admin-paused Search Profile
  leaves `is_active` and `digest_paused` unchanged (admin/user decisions win;
  duplicate signup flow unchanged, no new message).
  `UserManager.get_confirmed_users()` remains for compatibility.
- `UserManager.set_digest_paused(user_id, paused)` mirrors
  `set_user_active(user_id, active)`: returns the profile or `None`, idempotent,
  commits only on change.
- Migration `l2m3n4o5p6q7` (revises `k1l2m3n4o5p6`) adds
  `users.digest_paused` (default false), `job_matches.status` (default `new`;
  valid `new`, `saved`, `archived`), and the `user_sessions` and
  `search_profile_aliases` tables (indexes plus unique
  `email`/`position`/`location` alias constraint). `SentEmail`'s composite
  primary key remains `email + job_url + position + location`.
- `UserManager.set_user_active(user_id, active)` returns the user or `None`,
  idempotent (commits only when the value changes); admin toggle posts an
  explicit target value (not flip), CSRF-protected, PRG, logs an audit line
  only when the value changes.
- Analytics queries live in `application/backoffice_analytics.py` (not
  `UserManager`), exposing frozen dataclasses `AnalyticsSummary`,
  `AnalyticsUser`, `UsersPage` and `get_summary(now=None)` /
  `list_users(q="", state="all", page=1, per_page=50)`:
  - summary: Search Profiles (one row per `users` row; field
    `total_subscriptions`, UI label "Total subscriptions", recommended rename
    to "Search Profiles"), Accounts (unique emails via
    `count(distinct lower(email))`; UI label "Unique emails", recommended
    "Accounts"), confirmed/unconfirmed, active/Admin-paused (`is_active`), new
    in 7/30 days;
  - profile completeness: basic-only = no skill/experience/education rows;
    with skills / experience / education / any extended / all three;
  - `EXISTS` predicates inside `coalesce(sum(case(...)))` aggregates; one
    summary SELECT and exactly two SELECTs per users page (count + page with
    correlated scalar subqueries for per-user counts; no relationship N+1;
    SQLite + Postgres compatible);
  - users table query: `created_at desc, id desc`, escaped `.ilike` email
    search, state filter, separate count, pagination (50/page, page clamped
    to `[1, total_pages]`, `total_pages >= 1`).

### Analytics page (`/backoffice/analytics`)
- `GET /backoffice/analytics` (authenticated, nav tab Analytics) renders
  summary cards:
  - total Search Profiles (rendered label currently "Total subscriptions",
    see Decisions), unique Accounts (rendered label currently "Unique
    emails"), confirmed, unconfirmed, active, Admin-paused;
  - new users in the last 7 and 30 days;
  - profile completeness: basic info only (no skills/experience/education),
    with skills, with experience, with education, with any extended info,
    with all three (counts; basic fields are email/position/location/job_type).
- Users table (paginated, 50/page, semantic `<caption>` + `scope` headers,
  responsive horizontal-scroll region with its own focus outline):
  - email, position, location, job type, country, joined date (`created_at`),
    confirmed, active (text chips, not color alone), counts of
    skills/experience/education;
  - search/filter by email (`q`) or state (all/active/inactive/confirmed/
    unconfirmed), preserving query args across pagination/toggle via a
    validated relative-only same-origin `next` path (`safe_analytics_next`,
    exact `/backoffice/analytics` path, no open redirect);
  - active/inactive toggle per row: `POST
    /backoffice/analytics/users/<user_id>/active` with CSRF + same-origin
    check, hidden explicit `active=true|false` target and `next`; reversible
    button currently labelled "Pause alerts for <email>" / "Resume alerts for
    <email>" (ambiguous with the user-set Digest pause; recommended wording
    "Pause digest for {email}" / "Resume digest for {email}", doc-only change);
    PRG with success/info/error flashes (same alert wording); audit log line
    only on actual change (currently `alerts_active=<bool>`); unknown user →
    flash + 303; invalid target/CSRF/origin → 400;
  - empty state: "No users match these filters."
- Server-rendered forms; no JS required. Optional later: CSV export,
  per-Search-Profile sent-email/Match counts (`job_matches.user_id` exists;
  `SentEmail` remains keyed by `email + job_url + position + location` with no
  `user_id`, and profile edits re-key its rows while recording old triples in
  `search_profile_aliases`), Digest stats.

### Tests / rollout
- `tests/backoffice/` fixtures: monkeypatched env at fixture time,
  `create_app`, `db.create_all`, in-memory cooldown reset, HTTPS
  `base_url="https://localhost"` so Secure cookies round-trip, CSRF extractor.
- Route tests: gate (unconfigured → 404 including analytics/toggle,
  unauthenticated → redirect), login/logout/session hardening, CSRF/origin
  rejection, headers (`X-Robots-Tag: noindex`, no-store), email tester
  (templates, invalid input, sender, `[TEST]`, placeholders, no DB changes,
  cooldown, failures), `send_email` fail-soft contract unchanged, analytics
  helpers/render/search/filter/pagination/toggle/audit/XSS escaping.
- Data tests: analytics summary/page counts + query bounds + boundaries;
  active-user manager + direct `notify_user` guard + pipeline exclusion;
  inactive sign-in/dashboard/profile/matches + duplicate signup + confirm
  behavior; migration test verifies upgrade backfills `true`, keeps server
  default/rows/child rows, and downgrade preserves rows on seeded SQLite DB.
  Account dashboard tests cover sessions, sign-in/confirmation, `/account`,
  profile edit (validation, 409 collision, alias re-key), Match status,
  Digest pause settings, resend confirmation, public health route, and
  unsubscribe (`user_id` + legacy/alias), plus migration `l2m3n4o5p6q7`.
  Analytics UI tests still assert the current "Total subscriptions" label;
  renaming it is a docs-only recommendation until code and tests change.
- Coolify: add `BACKOFFICE_PASSWORD` (and optional `BACKOFFICE_SECRET`) to the
  core app env; redeploy. The current Coolify token is read-only, so the env
  var must be added manually in Coolify before the gate is reachable.
  Migration runs automatically via the compose `migrate` service on deploy.
  No new required env vars for the Account dashboard; optional
  `FRONTEND_BASE_URL`, `FRONTEND_ORIGINS`, and `user_cookie_secure` have
  in-code defaults.
- Existing tests stay passing unchanged: env read inside `create_app`,
  `send_email` default remains fail-soft, `create_app` new args optional.

## Module layout (implementation)

```
backoffice/
  __init__.py      # blueprint + create_backoffice_blueprint()
  routes.py        # gate, login/logout, emails tester, analytics + active toggle
  service.py       # auth/CSRF/origin, test-email validation/cooldown,
                   # analytics query/state/page/target/next helpers
  templates/backoffice/{base.html, login.html, emails.html, analytics.html}
application/backoffice_analytics.py  # summary + paginated users queries
migrations/versions/k1l2m3n4o5p6_add_is_active_to_users.py
migrations/versions/l2m3n4o5p6q7_add_account_dashboard_schema.py  # digest_paused, job_matches.status, sessions, aliases
```

- Blueprint owns its root and `template_folder="templates"` (Flask's app root
  is `infrastructure/`, so app-level templates would land there); CSS is one
  inline `<style>` in `base.html` (no unauthenticated static route; CSP allows
  inline style).
- `credential.py` gains `BackofficeCredential`; `app_factory.create_app` gains
  optional backoffice password/secret/cookie-secure args, registers the
  blueprint, sets session config when configured, and adds response headers.
- Templates use relative `url_for("backoffice.…")`; auth guard redirects to
  login; unset password → 404 before touching `session`.

## Phase 2 decisions (confirmed)

- Admin-paused profiles keep sign-in and Account dashboard access; only the
  daily scan/Digest is muted. Digest eligibility is confirmed AND `is_active`
  AND NOT `digest_paused`; Admin pause and per-profile user Digest pause are
  independent, so reactivating an Admin pause does not resume a profile the
  user has Digest-paused. Public re-signup leaves `is_active` and
  `digest_paused` unchanged.
- Analytics counts Search Profiles (user rows) as primary and Accounts
  (unique emails, case-insensitive distinct) separately; current UI labels
  remain "Total subscriptions" and "Unique emails" and existing tests assert
  "Total subscriptions" (wording-only recommendation: "Search Profiles" and
  "Accounts"). "basic" = signup fields only, "extended" =
  skills/experience/education. Pagination clamps out-of-range pages and
  `total_pages` is at least 1.
- `SentEmail` remains keyed by `email + job_url + position + location` with no
  `user_id`; profile edits re-key its rows collision-safely and record old
  triples in `search_profile_aliases` for legacy unsubscribe links.
  Per-profile send stats remain out of scope until needed.
- Admin toggle labels are ambiguous with Digest pause; documentation
  recommends "Pause digest for {email}" / "Resume digest for {email}" (no code
  change here).

