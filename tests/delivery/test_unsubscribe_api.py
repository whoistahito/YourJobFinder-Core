"""Delivery tests for DELETE /user (unsubscribe by id or legacy triple)."""
from datetime import datetime, timezone
from unittest.mock import patch

from db.database_service import SessionManager, SESSION_COOKIE_NAME
from db.models import (
    Education, Experience, SearchProfileAlias, SentEmail, Skill, User, UserSession,
)
from domain.matched_job import MatchedJob
from extension import db
from infrastructure.app_factory import create_app
from infrastructure.job_match_repository import OrmMatchedJob, SqlAlchemyJobMatchRepository


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed(app, uid="u-1", email="ada@x.dev", position="Dev", location="Berlin",
          country_code="DE"):
    with app.app_context():
        user = User(
            id=uid, email=email, position=position, location=location,
            job_type="full-time", country_code=country_code,
            confirmation_token="tok", created_at=datetime(2026, 1, 1),
        )
        user.skills = [Skill(skill="Python")]
        user.experiences = [Experience(experience="3 years")]
        user.educations = [Education(education="BSc")]
        db.session.add(user)
        db.session.add(SentEmail(
            email=email, job_url="https://j/1", position=position,
            location=location, sent_at=datetime(2026, 1, 2),
        ))
        SqlAlchemyJobMatchRepository(db).save(MatchedJob(
            id=1 if uid == "u-1" else 2, user_id=uid, title="Role",
            company="Acme", location="Remote", job_url="https://j/1",
            date_posted="2026-01-01", score=80,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))
        db.session.commit()
    return uid


def _client(app, email="ada@x.dev"):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def _assert_profile_gone(app, uid, email="ada@x.dev"):
    with app.app_context():
        assert User.query.filter_by(id=uid).first() is None
        for model in (Skill, Experience, Education):
            assert model.query.filter_by(user_id=uid).count() == 0
        assert OrmMatchedJob.query.filter_by(user_id=uid).count() == 0
        assert SearchProfileAlias.query.filter_by(user_id=uid).count() == 0
        # SentEmail history is kept.
        assert SentEmail.query.filter_by(email=email).count() == 1


def test_unsubscribe_by_user_id_deletes_profile_children_matches_aliases_and_sessions():
    app = _app()
    _seed(app)
    # create an alias via profile edit
    client = _client(app)
    assert client.patch("/users/u-1/profile", json={"position": "Engineer"}).status_code == 200
    with app.app_context():
        assert SearchProfileAlias.query.count() == 1
        assert UserSession.query.count() == 1

    response = app.test_client().delete("/user", json={"user_id": "u-1"})

    assert response.status_code == 200
    assert response.get_json() == {"message": "Unsubscribed."}
    _assert_profile_gone(app, "u-1")
    with app.app_context():
        assert UserSession.query.count() == 0


def test_unsubscribe_legacy_live_triple_deletes_profile():
    app = _app()
    _seed(app)
    response = app.test_client().delete(
        "/user", json={"email": "ADA@X.DEV", "position": "Dev", "location": "Berlin"},
    )
    assert response.status_code == 200
    assert response.get_json() == {"message": "Unsubscribed."}
    _assert_profile_gone(app, "u-1")


def test_unsubscribe_legacy_alias_triple_deletes_the_edited_profile():
    app = _app()
    _seed(app)
    client = _client(app)
    assert client.patch("/users/u-1/profile", json={
        "position": "Engineer", "location": "Paris",
    }).status_code == 200

    response = app.test_client().delete(
        "/user", json={"email": "ada@x.dev", "position": "Dev", "location": "Berlin"},
    )
    assert response.status_code == 200
    assert response.get_json() == {"message": "Unsubscribed."}
    _assert_profile_gone(app, "u-1")


def test_unsubscribe_unknown_target_is_uniform_200():
    app = _app()
    _seed(app)
    for payload in (
        {"user_id": "does-not-exist"},
        {"email": "nobody@x.dev", "position": "Dev", "location": "Berlin"},
        {"email": "ada@x.dev", "position": "Other", "location": "Berlin"},
    ):
        response = app.test_client().delete("/user", json=payload)
        assert response.status_code == 200, payload
        assert response.get_json() == {"message": "Unsubscribed."}
    with app.app_context():
        assert User.query.count() == 1


def test_unsubscribe_keeps_sessions_when_another_profile_shares_the_email():
    app = _app()
    _seed(app, "u-1", "ada@x.dev", position="Dev")
    _seed(app, "u-2", "ada@x.dev", position="PM")
    _client(app)

    response = app.test_client().delete("/user", json={"user_id": "u-1"})
    assert response.status_code == 200

    with app.app_context():
        assert User.query.filter_by(id="u-1").first() is None
        assert User.query.filter_by(id="u-2").first() is not None
        assert UserSession.query.count() == 1
        assert OrmMatchedJob.query.filter_by(user_id="u-2").count() == 1
        assert OrmMatchedJob.query.filter_by(user_id="u-1").count() == 0


def test_unsubscribe_deletes_sessions_when_last_profile_is_removed():
    app = _app()
    _seed(app)
    _client(app, "ada@x.dev")

    assert app.test_client().delete("/user", json={"user_id": "u-1"}).status_code == 200
    with app.app_context():
        assert UserSession.query.count() == 0


def test_unsubscribe_invalid_body_returns_400():
    app = _app()
    _seed(app)
    for payload in (
        {},
        {"email": "ada@x.dev"},
        {"email": "ada@x.dev", "position": "Dev", "location": 5},
        {"user_id": None},
        {"user_id": 123},
        {"user_id": ""},
    ):
        response = app.test_client().delete("/user", json=payload)
        assert response.status_code == 400, payload
        assert response.get_json() == {"message": "Invalid request"}
    non_json = app.test_client().delete("/user", data="nope")
    assert non_json.status_code == 400
    with app.app_context():
        assert User.query.count() == 1


def test_unsubscribe_never_leaks_exception_text():
    app = _app()
    _seed(app)
    with patch("infrastructure.app_factory.UserManager.resolve_profile",
               side_effect=RuntimeError("secret stack detail")):
        response = app.test_client().delete(
            "/user", json={"email": "ada@x.dev", "position": "Dev", "location": "Berlin"},
        )
    assert response.status_code == 500
    assert "secret stack detail" not in response.get_data(as_text=True)
    assert response.get_json() == {
        "message": "Could not complete the request. Try again."
    }


def test_unsubscribe_is_origin_checked():
    app = _app()
    _seed(app)
    evil = app.test_client().delete(
        "/user", json={"user_id": "u-1"},
        headers={"Origin": "https://evil.example"},
    )
    assert evil.status_code == 403
    assert evil.get_json() == {"message": "Forbidden origin"}
    with app.app_context():
        assert User.query.count() == 1
