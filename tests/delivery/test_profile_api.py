"""Delivery tests for GET /users/<user_id>/profile (dashboard profile drawer).

The response mirrors the signup form: role, job type, location, plus the
optional boost data (skills / experiences / educations). Requires a session
cookie belonging to the profile's Account.
Run: pytest tests/delivery/test_profile_api.py
"""
from unittest.mock import patch

from db.database_service import SessionManager, SESSION_COOKIE_NAME, UserManager
from db.models import User
from extension import db
from infrastructure.app_factory import create_app

SIGNUP = {"email": "ada@lovelace.dev", "position": "Dev", "location": "Berlin",
          "jobType": "full-time", "skills": ["Python", "SQL"],
          "experience": ["3 years Backend"], "education": ["BSc CS"]}


def _signup(app, payload=SIGNUP):
    with app.app_context():
        with patch("infrastructure.app_factory.send_welcome_email"):
            resp = app.test_client().post("/user", json=payload)
        assert resp.status_code == 201
        return UserManager().find_users_by_email(payload["email"])[0].id


def _client_for(app, email):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def test_profile_returns_exactly_what_the_user_signed_up_with():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    uid = _signup(app)
    client = _client_for(app, "ada@lovelace.dev")

    resp = client.get(f"/users/{uid}/profile")

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["email"] == "ada@lovelace.dev"
    assert body["position"] == "Dev"
    assert body["location"] == "Berlin"
    assert body["job_type"] == "full-time"
    assert body["skills"] == ["Python", "SQL"]
    assert body["experiences"] == ["3 years Backend"]
    assert body["educations"] == ["BSc CS"]
    assert body["is_confirmed"] is False
    assert body["is_active"] is True
    assert body["digest_paused"] is False
    assert body["country_code"] is None
    assert body["created_at"]


def test_profile_without_boost_data_has_empty_lists():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    uid = _signup(app, {"email": "plain@x.dev", "position": "PM", "location": "Paris", "jobType": "internship"})
    client = _client_for(app, "plain@x.dev")

    body = client.get(f"/users/{uid}/profile").get_json()
    assert body["skills"] == []
    assert body["experiences"] == []
    assert body["educations"] == []


def test_unknown_user_profile_is_404_with_session_for_another_email():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    client = _client_for(app, "ada@lovelace.dev")
    assert client.get("/users/does-not-exist/profile").status_code == 404


def test_profile_requires_a_session():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    uid = _signup(app)

    resp = app.test_client().get(f"/users/{uid}/profile")
    assert resp.status_code == 401
    assert resp.get_json() == {"message": "Authentication required"}


def test_profile_owned_by_another_email_is_404():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    uid = _signup(app)
    client = _client_for(app, "other@lovelace.dev")

    resp = client.get(f"/users/{uid}/profile")
    assert resp.status_code == 404
    assert resp.get_json() == {"message": "Unknown user"}


def test_profile_email_match_is_case_insensitive():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
        user = User(id="u-1", email="Ada@Lovelace.dev", position="Dev",
                    location="Berlin", job_type="full-time")
        db.session.add(user)
        db.session.commit()
    client = _client_for(app, "ada@lovelace.dev")

    assert client.get("/users/u-1/profile").status_code == 200
