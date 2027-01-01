"""Delivery tests for GET /account (Account overview across Search Profiles)."""
from datetime import datetime, timedelta

from db.database_service import SessionManager, SESSION_COOKIE_NAME
from db.models import User
from extension import db
from infrastructure.app_factory import create_app


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed(app, uid, email, position="Dev", location="Berlin", created=None, **flags):
    with app.app_context():
        user = User(
            id=uid, email=email, position=position, location=location,
            job_type=flags.pop("job_type", "full-time"),
            created_at=created or datetime(2026, 1, 1),
        )
        for key, value in flags.items():
            setattr(user, key, value)
        db.session.add(user)
        db.session.commit()


def _client(app, email):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def test_account_requires_session():
    app = _app()
    response = app.test_client().get("/account")
    assert response.status_code == 401
    assert response.get_json() == {"message": "Authentication required"}


def test_account_groups_by_email_case_insensitively_newest_first():
    app = _app()
    base = datetime(2026, 1, 1)
    _seed(app, "u-old", "Ada@Lovelace.dev", position="Dev", created=base)
    _seed(app, "u-new", "ada@lovelace.dev", position="PM", location="Paris",
          created=base + timedelta(days=2))
    _seed(app, "u-mid", "ADA@LOVELACE.DEV", position="QA", created=base + timedelta(days=1))
    _seed(app, "u-other", "bob@x.dev", position="Dev", created=base + timedelta(days=3))

    client = _client(app, "ada@lovelace.dev")
    response = client.get("/account")

    assert response.status_code == 200
    body = response.get_json()
    assert body["email"] == "ada@lovelace.dev"
    assert [p["user_id"] for p in body["profiles"]] == ["u-new", "u-mid", "u-old"]


def test_account_includes_unconfirmed_inactive_and_digest_paused_flags():
    app = _app()
    _seed(app, "u-1", "ada@x.dev", is_confirmed=False, is_active=False,
          digest_paused=True)
    _seed(app, "u-2", "ada@x.dev", position="PM", is_confirmed=True,
          is_active=True, digest_paused=False)

    body = _client(app, "ada@x.dev").get("/account").get_json()
    by_id = {p["user_id"]: p for p in body["profiles"]}
    assert by_id["u-1"]["is_confirmed"] is False
    assert by_id["u-1"]["is_active"] is False
    assert by_id["u-1"]["digest_paused"] is True
    assert by_id["u-2"]["is_confirmed"] is True
    assert by_id["u-2"]["is_active"] is True
    assert by_id["u-2"]["digest_paused"] is False
    for profile in body["profiles"]:
        assert set(profile) == {
            "user_id", "position", "location", "job_type",
            "is_confirmed", "is_active", "digest_paused", "created_at",
        }
        assert profile["created_at"]


def test_account_with_no_profiles_falls_back_to_session_email():
    app = _app()
    body = _client(app, "ghost@x.dev").get("/account").get_json()
    assert body == {"email": "ghost@x.dev", "profiles": []}
