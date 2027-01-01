# ADR 0001: Account-Scoped Dashboard with Session Sign-In

## Context

Per `GLOSSARY.md`, an **Account** is the set of **Search Profiles** sharing one email address, and the unit of sign-in. The API previously exposed `GET /users/<id>/profile` and `GET /users/<id>/matches` unauthenticated with wildcard CORS, so anyone holding a profile UUID could read its data. UUIDs travel in links and browser URLs, so they are not a read secret. The dashboard also needs one signed-in view over an Account's profiles; unauthenticated visits to `/dashboard...` should land on `/login?state=signin`.

## Decision

Accounts are identified by lowercased email; ownership is email equality. `SessionManager` (`db/database_service.py`) issues an opaque `secrets.token_urlsafe(32)` token, stores only its SHA-256 hash in `user_sessions` (`db/models.py`, migration `l2m3n4o5p6q7`), and enforces a fixed 30-day expiry. The `yjf_session` cookie is `HttpOnly`, `SameSite=Lax`, `Path=/`, host-only, with `Secure` configurable via `USER_COOKIE_SECURE` for local/e2e. `GET /auth/<token>` and `GET /confirm/<token>` set the cookie; signup `POST /user` creates no session. `POST /auth/logout` deletes the current session row and clears the cookie idempotently.

Dashboard routes (`GET /account`, `GET/PATCH /users/<id>/profile`, `GET/PATCH /users/<id>/matches/<match_id>`, `PATCH /users/<id>/settings`, `POST /users/<id>/resend-confirmation`) resolve the Account server-side from the session: missing/invalid session gives 401, unknown/unowned profile gives 404, with auth checked first. `/users/<id>/*` is session-gated, not removed. The magic link selects the newest confirmed profile. `GET /users/_health/matches` stays public for the compose healthcheck. CORS is narrowed to `FRONTEND_ORIGINS` (default `https://yourjobfinder.website`, `https://www.yourjobfinder.website`) with `supports_credentials=True` and no wildcard; mutating non-backoffice requests with a non-allowlisted `Origin` get 403. The backoffice session is untouched and separate.

Rejected: a UUID-readable dashboard plus an edit token (reads stay open; UUIDs are not secret); wildcard CORS with credentials (unsafe); Flask signed-cookie sessions via `SECRET_KEY` (set only when backoffice is enabled, and no server-side revocation).

## Consequences

The `user_sessions` table and migration are added, cookie flags become configurable, and CORS narrows. Signup returns no `user_id`; confirming an email starts a signed-in session. Clients distinguish 401 from 404. Unconfirmed or inactive Account members can still sign in and read, since Digest and Admin pauses are not access controls. Logout ends only the current session.
