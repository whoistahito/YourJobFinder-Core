"""Unit tests for the new UserManager/SessionManager dashboard helpers."""
from datetime import datetime, timedelta

from db.database_service import SessionManager, UserManager, SESSION_MAX_AGE
from db.models import (
    Education, Experience, SearchProfileAlias, SentEmail, Skill, User, UserSession,
)
from extension import db
from infrastructure.app_factory import create_app


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def test_session_cookie_constants():
    from db.database_service import SESSION_COOKIE_NAME, SESSION_TTL_DAYS
    assert SESSION_COOKIE_NAME == "yjf_session"
    assert SESSION_TTL_DAYS == 30
    assert SESSION_MAX_AGE == 30 * 24 * 60 * 60


def test_set_digest_paused_persists_and_returns_none_for_missing():
    app = _app()
    with app.app_context():
        manager = UserManager()
        user = manager.add_user("ada@x.dev", "Dev", "Berlin", "full-time")
        uid = user.id

        paused = manager.set_digest_paused(uid, True)
        assert paused is not None and paused.id == uid
        assert paused.digest_paused is True
        assert manager.get_user(uid).digest_paused is True

        again = manager.set_digest_paused(uid, True)
        assert again.digest_paused is True

        resumed = manager.set_digest_paused(uid, False)
        assert resumed.digest_paused is False
        assert manager.set_digest_paused("missing", True) is None


def test_get_account_profiles_case_insensitive_newest_first():
    app = _app()
    base = datetime(2026, 1, 1)
    with app.app_context():
        db.session.add_all([
            User(id="a", email="Ada@X.dev", position="Dev", location="Berlin",
                 job_type="full-time", created_at=base),
            User(id="b", email="ada@x.dev", position="PM", location="Berlin",
                 job_type="full-time", created_at=base + timedelta(days=1)),
            User(id="c", email="other@x.dev", position="Dev", location="Berlin",
                 job_type="full-time", created_at=base),
        ])
        db.session.commit()
        profiles = UserManager().get_account_profiles("ADA@X.DEV")
        assert [p.id for p in profiles] == ["b", "a"]


def test_resolve_profile_prefers_live_row_then_alias():
    app = _app()
    with app.app_context():
        manager = UserManager()
        user = manager.add_user("ada@x.dev", "Dev", "Berlin", "full-time")
        uid = user.id
        assert manager.resolve_profile("ADA@X.DEV", "Dev", "Berlin").id == uid
        assert manager.resolve_profile("ada@x.dev", "PM", "Berlin") is None

        db.session.add(SearchProfileAlias(
            user_id=uid, email="ada@x.dev", position="OldRole",
            location="Berlin", created_at=datetime(2026, 1, 1),
        ))
        db.session.commit()
        assert manager.resolve_profile("Ada@X.dev", "OldRole", "Berlin").id == uid
        assert manager.resolve_profile("ada@x.dev", "OldRole", "Paris") is None


def test_delete_profile_removes_children_and_aliases_and_returns_email():
    app = _app()
    with app.app_context():
        manager = UserManager()
        user = manager.add_user(
            "ada@x.dev", "Dev", "Berlin", "full-time", skills=["Python"],
            experience=["3y"], education=["BSc"],
        )
        user.aliases.append(SearchProfileAlias(
            email="ada@x.dev", position="Old", location="Berlin",
            created_at=datetime(2026, 1, 1),
        ))
        db.session.add(SentEmail(
            email="ada@x.dev", job_url="https://j/1", position="Dev",
            location="Berlin", sent_at=datetime(2026, 1, 2),
        ))
        db.session.commit()
        uid = user.id

        email = manager.delete_profile(uid)
        assert email == "ada@x.dev"
        assert manager.get_user(uid) is None
        for model in (Skill, Experience, Education, SearchProfileAlias):
            assert model.query.count() == 0
        assert SentEmail.query.count() == 1
        assert manager.delete_profile("missing") is None
