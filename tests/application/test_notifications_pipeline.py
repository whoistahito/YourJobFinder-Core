"""Pipeline tests for the daily notify pass (notifications.py).

Covers the two behaviours that keep the daily Coolify task inside its timeout:
  - identical searches are scraped once per run (scrape cache)
  - job matching runs concurrently while staying fail-open and order-preserving
"""
import threading
from unittest.mock import patch

from db.database_service import UserManager
from db.models import SentEmail
from domain.job_posting import JobPostingModel
from extension import db
from infrastructure.app_factory import create_app
from infrastructure.job_match_repository import OrmMatchedJob
import notifications


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _add_confirmed_user(app, email, position="Developer", location="Berlin",
                        country_code="DE"):
    with app.app_context():
        user = UserManager().add_user(
            email, position, location, "full-time", country_code,
            skills=["Python"], experience=["3 years"], education=["BSc"],
        )
        user.is_confirmed = True
        db.session.commit()
        return user.id


def _job(title, link, description):
    return JobPostingModel(
        title=title, company="Acme", link=link, location="Berlin",
        date_posted="2026-11-08", description=description,
    )


def test_identical_searches_are_scraped_once_per_run():
    app = _app()
    _add_confirmed_user(app, "ada@x.dev")
    _add_confirmed_user(app, "bob@x.dev")
    google_jobs = [_job("Python Dev", "https://x/1", "We need Python and SQL")]
    linkedin_jobs = [_job("Backend Dev", "https://x/2", "")]

    with app.app_context(), \
            patch.object(notifications, "scrape_google", return_value=google_jobs) as g, \
            patch.object(notifications, "scrape_linkedin", return_value=linkedin_jobs) as li, \
            patch.object(notifications, "match", return_value=0.9) as m, \
            patch.object(notifications, "send_email") as mail:
        notifications.notify_all_confirmed_users()

    assert g.call_count == 1
    assert li.call_count == 1
    # 2 jobs (1 matchable) × 2 users
    assert m.call_count == 2
    assert mail.call_count == 2


def test_matching_is_concurrent_fail_open_and_order_preserving():
    app = _app()
    _add_confirmed_user(app, "ada@x.dev", position="Dev", location="Berlin")
    jobs = [
        _job("Good A", "https://x/a", "good-a"),
        _job("Low", "https://x/low", "low"),
        _job("Bad", "https://x/bad", "bad"),
        _job("Good C", "https://x/c", "good-c"),
    ]

    barrier = threading.Barrier(2, timeout=5)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    def fake_match(description, user_profile):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        try:
            barrier.wait()
            if description == "bad":
                raise RuntimeError("matcher down")
            return 0.1 if description == "low" else 0.9
        finally:
            with lock:
                state["active"] -= 1

    with app.app_context(), \
            patch.object(notifications, "scrape_google", return_value=jobs), \
            patch.object(notifications, "scrape_linkedin", return_value=[]), \
            patch.object(notifications, "match", side_effect=fake_match), \
            patch.object(notifications, "send_email") as mail:
        notifications.notify_all_confirmed_users()

        assert state["peak"] >= 2, "matcher calls did not run concurrently"
        assert mail.call_count == 1
        rows = OrmMatchedJob.query.order_by(OrmMatchedJob.id).all()
        assert [r.title for r in rows] == ["Good A", "Bad", "Good C"]
        assert [r.score for r in rows] == [90, None, 90]
        assert SentEmail.query.count() == 3
