# Job Scraper

## Overview

Job Scraper (Your Job Finder) is an automated job search assistant. An Account (all Search Profiles sharing one email address) tracks one or more Search Profiles (role, job type, location, and matching inputs). A daily scan scrapes job listings from Google Jobs and LinkedIn, filters Matches, records them for each Search Profile, and delivers new Matches in a daily Digest email. Users sign in with a magic link to manage their Search Profiles, Matches, and Digest pause from the dashboard.

## Features

- **Multi-platform scraping**: collects job listings from Google Jobs and LinkedIn
- **Accounts and Search Profiles**: one Account per email address, with one or more Search Profiles (role, location, job type, skills, experience, education)
- **Daily Digest**: delivers new Matches for each eligible Search Profile (confirmed, not Admin-paused, not Digest-paused)
- **Digest pause**: user-set pause per Search Profile, separate from Admin pause
- **Match tracking**: dashboard lists Matches with status New, Saved, or Archived
- **Magic-link sign-in**: single-use email link starts a 30-day session cookie
- **Smart filtering**: external matching API scores jobs against a Search Profile's inputs
- **Duplicate prevention**: tracks previously sent jobs per email, role, and location
- **Automated scheduling**: runs the daily scan as a one-shot scheduled task
- **Welcome and confirmation emails**: sent on signup and resendable from the dashboard

## Technology Stack

- **Python**: >=3.13 (see `pyproject.toml`)
- **Flask**: web framework for the API endpoints
- **SQLAlchemy**: ORM via Flask-SQLAlchemy, migrations via Flask-Migrate/Alembic
- **Cloudflare Email Service**: transactional email (welcome and Digest)
- **Cloudflare Browser Rendering**: LinkedIn job scraping
- **External APIs**: Google scraping and job matching services

## Getting Started

### Prerequisites

- Python >=3.13
- PostgreSQL or other compatible database
- Cloudflare credentials for email delivery and Browser Rendering, plus external Google scraping and job matching APIs (see `credential.py` and `docker-compose.yml`)

### Installation

1. Clone the repository:
   ```
   git clone https://github.com/whoistahito/Job-Scraper.git
   cd Job-Scraper
   ```

2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

3. Set up your database:
   - Create a PostgreSQL database
   - Update the `credential.py` file with your database connection details

4. Initialize the database:
   ```
   flask db init
   flask db migrate
   flask db upgrade
   ```

### Configuration

Create a `credential.py` file with the following structure:

```python
class Credential:
    def __init__(self):
        self.db_username = "your_db_username"
        self.db_password = "your_db_password"
        self.db_host = "your_db_host"
        self.db_name = "your_db_name"
        self.email_username = "your_email"
        self.email_password = "your_email_password"
        self.email_smtp = "smtp.example.com"
        
    def get_db_uri(self):
        return f"postgresql://{self.db_username}:{self.db_password}@{self.db_host}/{self.db_name}"
```

### Dashboard and session configuration

Subscriber dashboard routes use a DB-backed session cookie (`yjf_session`, `HttpOnly`, `Secure` by default, `SameSite=Lax`, `Path=/`, host-only, 30-day expiry). The following environment variables are optional and have in-code defaults:

- `FRONTEND_BASE_URL`: frontend base URL for redirects, default `https://yourjobfinder.website`
- `FRONTEND_ORIGINS`: comma-separated CORS allowlist, default `https://yourjobfinder.website,https://www.yourjobfinder.website`. CORS uses `supports_credentials=True`, and mutating non-backoffice requests with a non-allowlisted `Origin` return 403
- `user_cookie_secure`: `true` by default; set false only for local HTTP development

Flask `SECRET_KEY` and `SESSION_COOKIE_*` settings are used only by the backoffice; subscriber sessions are stored in `user_sessions` as SHA-256 token hashes.

## Usage

### Running the Application

Start the Flask server:
```
python app.py
```

Start the job scraper service:
```
python main.py
```

### API Endpoints

Public endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/user` | Create a Search Profile with `{"email", "position", "location", "jobType"}` and optional `countryCode`, `skills`, `experience`, `education`. Sends the welcome/confirmation email. Returns 201 `{"message": "User added successfully!"}` for new or duplicate submissions; no session cookie and no `user_id` in the response. |
| `DELETE` | `/user` | Unsubscribe a Search Profile. Body is `{"user_id": "<profile id>"}` or legacy `{"email", "position", "location"}` (resolved against live profiles first, then `search_profile_aliases`). Valid bodies return 200 `{"message": "Unsubscribed."}`. Deletes the profile, its children, Matches, and aliases; keeps `SentEmail`; revokes Account sessions when the last Search Profile is removed. |
| `POST` | `/login` | Request a magic sign-in link for `{"email"}`. Returns the same 200 message for known and unknown emails; 400 for an invalid email; 429 after 3 attempts per 15 minutes. |
| `GET` | `/auth/<token>` | Consume the magic link, set the session cookie, and redirect to `${FRONTEND_BASE_URL}/dashboard/<newest-confirmed-profile-id>`. Invalid tokens redirect to `${FRONTEND_BASE_URL}/login?state=expired`. |
| `POST` | `/auth/logout` | Revoke the current session and clear the cookie. Idempotent 200. |
| `GET` | `/confirm/<token>` | Confirm a Search Profile, set the session cookie, and redirect to `${FRONTEND_BASE_URL}/confirm-email/success?uid=<id>`. Invalid tokens redirect to `${FRONTEND_BASE_URL}/confirm-email/error`. |
| `GET` | `/users/_health/matches` | Public database health check used by the compose healthcheck. |
| `GET` | `/` | Redirect to `FRONTEND_BASE_URL`. |

Session-gated endpoints use the subscriber session cookie. Missing or invalid cookie returns 401 `{"message": "Authentication required"}`; unknown or unowned profile returns 404 `{"message": "Unknown user"}`. Unconfirmed and Admin-paused profiles remain accessible.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/account` | Account email and Search Profiles newest-first (`user_id`, `position`, `location`, `job_type`, `is_confirmed`, `is_active`, `digest_paused`, `created_at`). |
| `GET` | `/users/<id>/profile` | Full Search Profile including `email`, `country_code`, `skills`, `experiences`, `educations`, `is_confirmed`, `is_active`, `digest_paused`, `created_at`. |
| `PATCH` | `/users/<id>/profile` | Edit `position`, `job_type`, `location`, `country_code`, `skills` (1-10), `experiences` (1-3), `educations` (1-3); email is read-only. Validation errors return 400 `{"message", "errors"}`; a collision with another live profile of the same Account/role/location returns 409. Keeps existing Matches; the next daily scan uses the edits (no on-demand scan). Changing `position` or `location` re-keys old `SentEmail` rows and records the old triple in `search_profile_aliases`; skills/job_type-only edits do not. |
| `GET` | `/users/<id>/matches` | Matches for the Search Profile, each including `status`; defaults to the last 30 days, `?older=1` returns full history. |
| `PATCH` | `/users/<id>/matches/<int:match_id>` | Update Match status: body `{"status": "new"|"saved"|"archived"}`. Unknown Match returns 404. |
| `PATCH` | `/users/<id>/settings` | Set per-profile Digest pause: body `{"digest_paused": true|false}` (exact boolean). Separate from Admin pause (`is_active`). |
| `POST` | `/users/<id>/resend-confirmation` | Resend the confirmation email for an unconfirmed profile. 409 if already confirmed; 429 after 3 requests per 15 minutes per profile; 500 on email failure; 200 on success. |

Digest emails link to the unsubscribe endpoint with `?sub=<profile_id>`; legacy `email`/`position`/`location` unsubscribe links still resolve through the profile alias table.

### Special Search Features

- For remote positions, set location as "remote"
- Valid job types: `full-time`, `part-time`, `working-student`, `internship`

## How It Works

1. Users create an Account by signing up with an email and one or more Search Profiles through the API or frontend
2. A daily one-shot scheduled scan processes each eligible Search Profile (confirmed, not Admin-paused, not Digest-paused). Unique searches are scraped in one paced producer (Google requires 60s between requests) while matching and emailing for completed profiles overlap with later searches in bounded worker pools
3. Job listings are scraped from Google Jobs and LinkedIn and filtered for relevance, with the matching API scoring jobs against skills, experience, and education when provided
4. New, relevant jobs become Matches and are formatted into HTML email cards
5. Users receive the daily Digest with their new Matches
6. Users can sign in with a magic link to manage Search Profiles, Matches (New, Saved, Archived), and Digest pause
7. `SentEmail` tracks which jobs were sent per email, role, and location to prevent duplicates

### Scheduled scan sizing

The external Google scraper is globally paced at 60s between requests, so a run has a hard floor of roughly `60s × distinct active search profiles`. The daily scan overlaps matching and email sending for completed profiles with the next profile's search wait, and shares one bounded matcher pool across profiles (`JOB_MATCH_WORKERS`, default 4; `DIGEST_PROFILE_WORKERS`, default 4). Set the scheduler's task timeout comfortably above that estimate (for example 3600s on Coolify) rather than just above the old fixed values.

## Contributing

Contributions, issues, and feature requests are welcome! Feel free to check the [issues page](https://github.com/whoistahito/Job-Scraper/issues).

## License

This project is licensed under the MIT License - see the LICENSE file for details.