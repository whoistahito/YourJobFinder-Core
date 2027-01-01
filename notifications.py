"""Notification pipeline — scrape, match, email, record.

No `app` import and no `app_context()` wrapping in here: callers provide the
context (a Flask request for the per-signup welcome email; main.py's one-shot
for the daily batch). That keeps this importable from app_factory without a
circular import.
"""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from db.database_service import UserManager, UserEmailManager
from email_manager import send_email
from credential import CloudflareCredential
from html_render import create_job_card, get_html_template, get_welcome_message
from logger_utils import create_logger
from scrapers.google_scraper_service import scrape_google
from scrapers.linkedin.scraper_service import scrape_linkedin
from job_matching.job_matching_service import match
from job_matching.job_matching_models import UserProfile
from domain.matched_job import MatchedJob
from domain.job_posting import JobPostingModel
from infrastructure.job_match_repository import SqlAlchemyJobMatchRepository
from extension import db

logger = create_logger("notifications")

JOB_MATCH_THRESHOLD = 0.35
DEFAULT_JOB_MATCH_WORKERS = 4
WELCOME_SUBJECT = "Confirm your email · Your Job Finder"
TEST_EMAIL_PLACEHOLDER_URL = "https://yourjobfinder.website/#test-email"
TEST_SAMPLE_POSITION = "Senior Backend Engineer"
TEST_SAMPLE_LOCATION = "Berlin, Germany"


def _job_match_workers() -> int:
    """Bounded matcher concurrency (env override, default 4)."""
    raw = os.environ.get("JOB_MATCH_WORKERS")
    try:
        value = int(raw) if raw else DEFAULT_JOB_MATCH_WORKERS
    except ValueError:
        value = DEFAULT_JOB_MATCH_WORKERS
    return max(1, min(16, value))


def send_welcome_email(user, *, raise_on_error=False) -> None:
    """Confirmation/welcome email, sent in-request when a user signs up."""
    confirm_url = f"https://api.yourjobfinder.website/confirm/{user.confirmation_token}"
    send_email(
        get_welcome_message(confirm_url),
        WELCOME_SUBJECT,
        user.email,
        is_html=True,
        sender=CloudflareCredential.get_welcome_from(),
        raise_on_error=raise_on_error,
    )


def _sample_test_jobs() -> list[JobPostingModel]:
    today = date.today()
    return [
        JobPostingModel(
            title="Senior Backend Engineer",
            company="Northwind Labs",
            link="https://example.com/jobs/northwind-labs-senior-backend-engineer",
            location="Berlin, Germany",
            date_posted=today - timedelta(days=1),
        ),
        JobPostingModel(
            title="Backend Engineer (Python)",
            company="Acme Robotics",
            link="https://example.com/jobs/acme-robotics-backend-engineer-python",
            location="Remote",
            date_posted=today,
        ),
        JobPostingModel(
            title="Platform Engineer",
            company="Contoso Logistics",
            link="https://example.com/jobs/contoso-logistics-platform-engineer",
            location="Amsterdam, Netherlands",
            date_posted=today - timedelta(days=2),
        ),
    ]


def send_test_welcome(email: str) -> bool:
    """Backoffice test: welcome email with a safe placeholder confirm URL."""
    return send_email(
        get_welcome_message(TEST_EMAIL_PLACEHOLDER_URL),
        f"[TEST] {WELCOME_SUBJECT}",
        email,
        is_html=True,
        sender=CloudflareCredential.get_welcome_from(),
        raise_on_error=True,
    )


def send_test_found_jobs(email: str) -> bool:
    """Backoffice test: 3 fixed sample job cards; no DB writes."""
    jobs = _sample_test_jobs()
    html_content = "".join(
        create_job_card(job, index=i) for i, job in enumerate(jobs, start=1)
    )
    html_template = get_html_template(
        html_content,
        email,
        TEST_SAMPLE_POSITION,
        TEST_SAMPLE_LOCATION,
        unsubscribe_url=TEST_EMAIL_PLACEHOLDER_URL,
    )
    return send_email(
        html_template,
        f"[TEST] 3 new matches for {TEST_SAMPLE_POSITION}",
        email,
        is_html=True,
        sender=CloudflareCredential.get_notification_from(),
        raise_on_error=True,
    )


def _safe_scrape(scraper, *args, **kwargs) -> list[JobPostingModel]:
    """Run a scraper call; any failure fails open to an empty list."""
    try:
        return scraper(*args, **kwargs)
    except Exception as e:
        logger.error(f"Scraper {getattr(scraper, '__name__', scraper)} failed: {e}")
        return []


def find_jobs(
        search_term: str,
        location: str,
        job_type: Optional[str],
        country_code: Optional[str] = None,
        cache: Optional[dict] = None,
) -> list[JobPostingModel]:
    # Google first, then LinkedIn on top; both scrapers fail-open to [] (unified JobPostingModel).
    # Identical searches (same user criteria) are scraped once per run via `cache`.
    cache_key = (search_term, location, country_code)
    if cache is not None and cache_key in cache:
        return cache[cache_key]

    # Google is externally throttled (60s) while LinkedIn is not: overlap them.
    with ThreadPoolExecutor(max_workers=2) as pool:
        google_future = pool.submit(
            _safe_scrape, scrape_google, search_term, location, 10,
            country_code=country_code,
        )
        linkedin_future = pool.submit(
            _safe_scrape, scrape_linkedin, search_term, location, 10,
        )
        jobs = _dedupe_by_link(google_future.result() + linkedin_future.result())

    if cache is not None:
        cache[cache_key] = jobs
    return jobs


def _dedupe_by_link(jobs) -> list:
    # Per-run dedupe: the same job can surface on both Google and LinkedIn.
    # Cross-run dedupe stays DB-backed via the SentEmail key.
    seen = set()
    unique = []
    for job in jobs:
        link = str(job.link)
        if link in seen:
            continue
        seen.add(link)
        unique.append(job)
    return unique


def _safe_str(value: Optional[str]) -> str:
    return value or ""


def get_user_profile(user) -> Optional[UserProfile]:
    """Convert the SQLAlchemy User relations into a UserProfile Pydantic model."""
    if not (user.skills or user.experiences or user.educations):
        return None

    return UserProfile(
        skills=[s.skill for s in user.skills],
        experiences=[e.experience for e in user.experiences],
        qualifications=[e.education for e in user.educations],
    )


def notify_jobs(
        jobs: list[JobPostingModel],
        email: str,
        position: str,
        location: str,
        *,
        user_id: Optional[str] = None,
):
    """
    Send notification email if there are filtered jobs based on refined criteria.
    """
    if not jobs:
        raise Exception("No jobs found based on the criteria.")

    sorted_jobs = sorted(
        jobs,
        key=lambda job: _safe_str(job.date_posted),
        reverse=True,
    )

    html_content = ''.join(
        create_job_card(job, index=i) for i, job in enumerate(sorted_jobs, start=1)
    )
    html_template = get_html_template(
        html_content, email, position, location, user_id=user_id
    )
    count = len(sorted_jobs)
    target = (position or "").strip() or "your search profile"
    subject = f"{count} new match{'es' if count != 1 else ''} for {target}"
    send_email(
        html_template,
        subject,
        email,
        is_html=True,
        sender=CloudflareCredential.get_notification_from(),
    )


def notify_all_confirmed_users() -> None:
    """One pass over every confirmed, active user. Caller supplies the app context."""
    started = time.monotonic()
    users = UserManager().get_notified_users()
    # Per-run cache: users with identical search criteria share scrape results
    # instead of paying the Google 60s throttle + browser renders once each.
    jobs_cache: dict = {}
    for user in users:
        user_started = time.monotonic()
        try:
            notify_user(user, jobs_cache=jobs_cache)
        except Exception as e:
            logger.exception(f"notify_user failed for {user.email}: {e}")
        finally:
            logger.info(
                f"notify_user finished for {user.email} in {time.monotonic() - user_started:.1f}s"
            )
    logger.info(
        f"notify_all_confirmed_users processed {len(users)} confirmed active user(s) "
        f"in {time.monotonic() - started:.1f}s"
    )


def _match_jobs_concurrently(candidates, user_profile) -> dict:
    """Score matchable jobs in parallel, preserving fail-open semantics.

    Returns {candidate_index: float | Exception}. Only jobs with a description
    and a non-empty user profile are submitted.
    """
    if not user_profile:
        return {}
    matchable = [(i, job) for i, job in enumerate(candidates) if job.description]
    if not matchable:
        return {}

    results: dict = {}
    workers = min(_job_match_workers(), len(matchable))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(match, job.description, user_profile): (i, job)
            for i, job in matchable
        }
        for future in futures:
            i, job = futures[future]
            try:
                logger.info(f"Matching: {job.title}")
                results[i] = future.result()
            except Exception as e:
                results[i] = e
    return results


def notify_user(user, jobs_cache: Optional[dict] = None):
    digest_paused = bool(getattr(user, "digest_paused", False))
    if not user.is_confirmed or not user.is_active or digest_paused:
        logger.info(
            f"Skipping notify_user for {user.email}: "
            f"confirmed={bool(user.is_confirmed)}, active={bool(user.is_active)}, "
            f"digest_paused={digest_paused}"
        )
        return
    found_jobs = find_jobs(
        user.position, user.location, user.job_type,
        country_code=getattr(user, 'country_code', None),
        cache=jobs_cache,
    )
    if not found_jobs:
        logger.error("No jobs found based on the criteria.")
        return

    user_profile = get_user_profile(user)
    job_match_repo = SqlAlchemyJobMatchRepository(db)

    candidates = [
        job for job in found_jobs
        if not UserEmailManager().is_sent(
            user.email, job.link, user.position, user.location
        )
    ]
    scores = _match_jobs_concurrently(candidates, user_profile)

    matched = []  # (job, score_value) — persisted only after the email is sent
    for i, job in enumerate(candidates):
        # job matching if user has profile and job has description
        score_value = None
        if i in scores:
            result = scores[i]
            if isinstance(result, Exception):
                logger.exception(
                    f"Job matching failed for '{job.title}': {result} — including job anyway"
                )
            elif result < JOB_MATCH_THRESHOLD:
                logger.info(
                    f"Skipping '{job.title}' for {user.email} "
                    f"— match score {result:.2f} < threshold {JOB_MATCH_THRESHOLD}"
                )
                continue
            else:
                logger.info(
                    f"'{job.title}' passed match filter for {user.email} "
                    f"— score {result:.2f}"
                )
                score_value = int(round(result * 100))

        matched.append((job, score_value))

    if not matched:
        return

    # Send first; only record (sent-email + dashboard match) once the send succeeds,
    # so a failed send doesn't leave dashboard rows for an email the user never got.
    # ponytail: the two writes below commit per-job, not in one txn — a crash between
    # them can drop a dashboard row (job still marked sent). Wrap in a single txn if
    # that matters; the costly duplicate-on-send-failure case is already gone.
    notify_jobs(
        [job for job, _ in matched], user.email, user.position, user.location,
        user_id=user.id,
    )
    for job, score_value in matched:
        UserEmailManager().add_sent_email(
            user.email, job.link, user.position, user.location
        )
        job_match_repo.save(MatchedJob(
            id=None, user_id=user.id, title=job.title, company=job.company,
            location=job.location, job_url=job.link, date_posted=job.date_posted,
            score=score_value, created_at=datetime.now(timezone.utc),
        ))
