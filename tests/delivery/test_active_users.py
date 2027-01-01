"""Delivery tests for inactive-user behaviour on public auth/signup routes."""
from unittest.mock import patch
import re

from db.database_service import UserManager
from db.models import User
from extension import db
from infrastructure import app_factory as af
from infrastructure.app_factory import create_app

SIGNUP = {
    "email": "ada@lovelace.dev",
    "position": "Dev",
    "location": "Berlin",
    "jobType": "full-time",
}


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    af._login_hits.clear()
    return app


def _signup(app):
    with patch("infrastructure.app_factory.send_welcome_email"):
        resp = app.test_client().post("/user", json=SIGNUP)
    assert resp.status_code == 201
    with app.app_context():
        return UserManager().find_users_by_email(SIGNUP["email"])[0].id


def _update(app, uid, *, confirmed=None, active=None):
    with app.app_context():
        user = UserManager().get_user(uid)
        if confirmed is not None:
            user.is_confirmed = confirmed
        if active is not None:
            user.is_active = active
        db.session.commit()


def test_duplicate_signup_of_inactive_user_does_not_expose_id_or_reactivate():
    app = _app()
    uid = _signup(app)
    with app.app_context():
        UserManager().set_user_active(uid, False)

    with patch("infrastructure.app_factory.send_welcome_email") as welcome:
        resp = app.test_client().post("/user", json=SIGNUP)

    assert resp.status_code == 201
    assert resp.get_json() == {"message": "User added successfully!"}
    assert "user_id" not in resp.get_json()
    assert welcome.call_count == 0
    with app.app_context():
        user = UserManager().get_user(uid)
        assert user.is_active is False
        assert User.query.count() == 1


def test_inactive_confirmed_user_can_login_and_reach_dashboard_endpoints():
    app = _app()
    uid = _signup(app)
    _update(app, uid, confirmed=True, active=False)
    client = app.test_client()

    with patch("infrastructure.app_factory.send_welcome_email"), \
            patch("infrastructure.app_factory.send_email") as mail:
        resp = client.post("/login", json={"email": SIGNUP["email"]})

    assert resp.status_code == 200
    assert mail.call_count == 1
    body, _subject, to = mail.call_args.args
    assert to == SIGNUP["email"]
    href = re.search(r'href="(https://api\.yourjobfinder\.website/auth/[^"]+)"', body)
    assert href, "login email did not contain a magic link"
    token = href.group(1).rsplit("/", 1)[-1]

    auth = client.get(f"/auth/{token}")
    assert auth.status_code == 302
    assert auth.headers["Location"] == f"https://yourjobfinder.website/dashboard/{uid}"
    assert "yjf_session=" in auth.headers.get("Set-Cookie", "")

    profile = client.get(f"/users/{uid}/profile")
    assert profile.status_code == 200
    assert profile.get_json()["email"] == SIGNUP["email"]

    matches = client.get(f"/users/{uid}/matches")
    assert matches.status_code == 200
    assert matches.get_json()["user_id"] == uid
    assert isinstance(matches.get_json()["matches"], list)


def test_confirming_inactive_user_keeps_it_inactive_and_out_of_digest():
    app = _app()
    with app.app_context():
        user = UserManager().add_user(
            "paused@x.dev", "Dev", "Berlin", "full-time"
        )
        uid, token = user.id, user.confirmation_token
        assert UserManager().set_user_active(uid, False).is_active is False

    resp = app.test_client().get(f"/confirm/{token}")
    assert resp.status_code == 302
    assert "yjf_session=" in resp.headers.get("Set-Cookie", "")

    with app.app_context():
        um = UserManager()
        user = um.get_user(uid)
        assert user.is_confirmed is True
        assert user.is_active is False
        notified_ids = {u.id for u in um.get_notified_users()}
        assert uid not in notified_ids
        assert uid in {u.id for u in um.get_confirmed_users()}
