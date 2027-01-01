"""Tests for application/backoffice_analytics.py (summary + users listing)."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import event

from application.backoffice_analytics import (
    PAGE_SIZE,
    VALID_STATES,
    AnalyticsSummary,
    AnalyticsUser,
    UsersPage,
    get_summary,
    list_users,
)
from db.models import Education, Experience, Skill, User
from extension import db
from infrastructure.app_factory import create_app

NOW = datetime(2026, 1, 15, 12, 0, 0)


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _add_user(app, *, email, position="Dev", location="Berlin", job_type="full-time",
              country_code=None, created_at=NOW, is_confirmed=True, is_active=True,
              skills=(), experiences=(), educations=(), user_id=None):
    with app.app_context():
        kwargs = dict(
            email=email, position=position, location=location, job_type=job_type,
            country_code=country_code, created_at=created_at,
            is_confirmed=is_confirmed, is_active=is_active,
        )
        if user_id is not None:
            kwargs["id"] = user_id
        user = User(**kwargs)
        for skill in skills:
            user.skills.append(Skill(skill=skill))
        for experience in experiences:
            user.experiences.append(Experience(experience=experience))
        for education in educations:
            user.educations.append(Education(education=education))
        db.session.add(user)
        db.session.commit()
        return user.id


def _seed_summary(app):
    # A: boundary 7d inclusive, all three, 2 skills (user counted once)
    _add_user(app, email="Ada@Example.com", created_at=NOW - timedelta(days=7),
              is_confirmed=True, is_active=True,
              skills=["Python", "SQL"], experiences=["3y"], educations=["BSc"])
    # B: 1s outside 7d, basic only, same lower email as A
    _add_user(app, email="ada@example.com", position="PM",
              created_at=NOW - timedelta(days=7, seconds=1),
              is_confirmed=False, is_active=True)
    # C: boundary 30d inclusive, skills only
    _add_user(app, email="bob@example.com", created_at=NOW - timedelta(days=30),
              is_confirmed=True, is_active=False, skills=["Go"])
    # D: 1s outside 30d, experience only
    _add_user(app, email="cy@example.com",
              created_at=NOW - timedelta(days=30, seconds=1),
              is_confirmed=True, is_active=True, experiences=["5y"])
    # E: old, education only
    _add_user(app, email="dee@example.com", created_at=NOW - timedelta(days=40),
              is_confirmed=False, is_active=False, educations=["MSc"])
    # F: recent, skills + experience
    _add_user(app, email="eve@example.com", created_at=NOW - timedelta(days=1),
              is_confirmed=True, is_active=True,
              skills=["Rust"], experiences=["2y"])
    # G: recent, skills + education
    _add_user(app, email="fay@example.com", created_at=NOW - timedelta(days=2),
              is_confirmed=False, is_active=True,
              skills=["C"], educations=["BA"])


def _fetch_selects(fn):
    engine = db.engine
    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", before)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    return result, selects


def test_empty_db_summary_is_all_zeros_and_page_is_empty():
    app = _app()
    with app.app_context():
        assert get_summary(NOW) == AnalyticsSummary(
            total_subscriptions=0, unique_emails=0, confirmed=0, unconfirmed=0,
            active=0, inactive=0, new_last_7_days=0, new_last_30_days=0,
            basic_only=0, with_skills=0, with_experience=0, with_education=0,
            with_any_extended=0, with_all_three=0,
        )
        assert list_users() == UsersPage(
            items=[], total=0, page=1, per_page=PAGE_SIZE, total_pages=1,
            q="", state="all",
        )


def test_summary_covers_every_field_and_completeness_combo():
    app = _app()
    _seed_summary(app)
    with app.app_context():
        assert get_summary(NOW) == AnalyticsSummary(
            total_subscriptions=7,
            unique_emails=6,
            confirmed=4,
            unconfirmed=3,
            active=5,
            inactive=2,
            new_last_7_days=3,
            new_last_30_days=5,
            basic_only=1,
            with_skills=4,
            with_experience=3,
            with_education=3,
            with_any_extended=6,
            with_all_three=1,
        )


def test_summary_boundaries_and_aware_now_conversion():
    app = _app()
    _add_user(app, email="in-both@x.dev", created_at=NOW - timedelta(days=7))
    _add_user(app, email="only-30@x.dev", created_at=NOW - timedelta(days=7, seconds=1))
    _add_user(app, email="at-30@x.dev", created_at=NOW - timedelta(days=30))
    _add_user(app, email="too-old@x.dev", created_at=NOW - timedelta(days=30, seconds=1))

    with app.app_context():
        expected_7 = 1
        expected_30 = 3
        summary = get_summary(NOW)
        assert summary.new_last_7_days == expected_7
        assert summary.new_last_30_days == expected_30

        utc_aware = NOW.replace(tzinfo=timezone.utc)
        assert get_summary(utc_aware) == summary
        plus_five = utc_aware.astimezone(timezone(timedelta(hours=5)))
        assert get_summary(plus_five) == summary


def test_search_is_trimmed_case_insensitive_and_literal_escaped():
    app = _app()
    emails = [
        "ada@example.com",
        "ada_100@example.com",
        "ada%percent@example.com",
        "ada\\slash@example.com",
    ]
    for email in emails:
        _add_user(app, email=email)

    with app.app_context():
        def found(query):
            return [u.email for u in list_users(q=query).items]

        assert set(found("ADA")) == set(emails)
        assert found("_") == ["ada_100@example.com"]
        assert found("%") == ["ada%percent@example.com"]
        assert found("\\") == ["ada\\slash@example.com"]
        assert found("  %PERCENT  ") == ["ada%percent@example.com"]

        non_str = list_users(q=None)
        assert non_str.q == ""
        assert non_str.total == 4


def test_state_filters_and_unknown_state_fallback():
    app = _app()
    _add_user(app, email="ca@x.dev", is_confirmed=True, is_active=True)
    _add_user(app, email="ci@x.dev", is_confirmed=True, is_active=False)
    _add_user(app, email="ua@x.dev", is_confirmed=False, is_active=True)
    _add_user(app, email="ui@x.dev", is_confirmed=False, is_active=False)

    with app.app_context():
        def emails(state):
            return {u.email for u in list_users(state=state).items}

        assert VALID_STATES == ("all", "active", "inactive", "confirmed", "unconfirmed")
        assert emails("all") == {"ca@x.dev", "ci@x.dev", "ua@x.dev", "ui@x.dev"}
        assert emails("active") == {"ca@x.dev", "ua@x.dev"}
        assert emails("inactive") == {"ci@x.dev", "ui@x.dev"}
        assert emails("confirmed") == {"ca@x.dev", "ci@x.dev"}
        assert emails("unconfirmed") == {"ua@x.dev", "ui@x.dev"}

        fallback = list_users(state="nonsense")
        assert fallback.state == "all"
        assert fallback.total == 4
        assert list_users(state=None).state == "all"


def test_ordering_created_at_desc_then_id_desc():
    app = _app()
    base = datetime(2026, 1, 1, 0, 0, 0)
    _add_user(app, email="a@x.dev", created_at=base, user_id="id-a")
    _add_user(app, email="b@x.dev", created_at=base, user_id="id-b")
    _add_user(app, email="c@x.dev", created_at=base, user_id="id-c")
    _add_user(app, email="n@x.dev", created_at=base + timedelta(seconds=1),
              user_id="id-new")

    with app.app_context():
        items = list_users().items
        assert [u.id for u in items] == ["id-new", "id-c", "id-b", "id-a"]


def test_user_row_fields_and_correlated_counts():
    app = _app()
    _add_user(
        app, email="a@x.dev", position="Backend", location="Remote",
        job_type="contract", country_code="DE", created_at=NOW,
        is_confirmed=True, is_active=False,
        skills=["Python", "SQL", "Go"], experiences=["5y"],
        educations=["BSc", "MSc"], user_id="u1",
    )
    with app.app_context():
        items = list_users().items
        assert items == [AnalyticsUser(
            id="u1", email="a@x.dev", position="Backend", location="Remote",
            job_type="contract", country_code="DE", created_at=NOW,
            is_confirmed=True, is_active=False,
            skills_count=3, experiences_count=1, educations_count=2,
        )]


def test_pagination_clamps_and_counts_total_pages():
    app = _app()
    base = datetime(2026, 1, 1, 0, 0, 0)
    for i in range(5):
        _add_user(app, email=f"u{i}@x.dev",
                  created_at=base + timedelta(minutes=i), user_id=f"u{i}")

    with app.app_context():
        first = list_users(page=1, per_page=2)
        assert (first.total, first.total_pages, first.per_page, first.page) == (5, 3, 2, 1)
        assert [u.id for u in first.items] == ["u4", "u3"]

        last = list_users(page=3, per_page=2)
        assert last.page == 3
        assert [u.id for u in last.items] == ["u0"]

        clamped_hi = list_users(page=99, per_page=2)
        assert clamped_hi.page == 3
        assert [u.id for u in clamped_hi.items] == ["u0"]

        for bad_page in (0, -3, "abc", None):
            clamped = list_users(page=bad_page, per_page=2)
            assert clamped.page == 1
            assert [u.id for u in clamped.items] == ["u4", "u3"]

        assert list_users(page="2", per_page=2).page == 2

        capped = list_users(per_page=500)
        assert capped.per_page == 100
        assert len(capped.items) == 5

        floored = list_users(per_page=0)
        assert floored.per_page == 1
        assert len(floored.items) == 1


def test_query_counts_are_constant():
    app = _app()
    with app.app_context():
        summary, summary_selects = _fetch_selects(lambda: get_summary(NOW))
        assert summary.total_subscriptions == 0
        assert len(summary_selects) == 1

        page, list_selects = _fetch_selects(list_users)
        assert page.total == 0
        assert len(list_selects) == 2

    for i in range(6):
        _add_user(app, email=f"q{i}@x.dev", created_at=NOW - timedelta(days=i))

    with app.app_context():
        _, summary_selects = _fetch_selects(lambda: get_summary(NOW))
        assert len(summary_selects) == 1

        page, list_selects = _fetch_selects(lambda: list_users(per_page=2))
        assert page.total == 6
        assert len(list_selects) == 2

        _, filtered_selects = _fetch_selects(
            lambda: list_users(q="Q1", state="active", per_page=2)
        )
        assert len(filtered_selects) == 2
