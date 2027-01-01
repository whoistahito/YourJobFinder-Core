"""Delivery tests for settings (digest pause) and resend-confirmation."""
from datetime import datetime
from unittest.mock import patch

import pytest

from db.database_service import SessionManager, SESSION_COOKIE_NAME, UserManager
from db.models import User
from domain.job_posting import JobPostingModel
from extension import db
from infrastructure import app_factory as af
from infrastructure.app_factory import create_app
import notifications


@pytest.fixture(autouse=True)
def _clear_throttles():
    af._resend_hits.clear()
    af._login_hits.clear()
    yield
    af._resend_hits.clear()
    af._login_hits.clear()


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed(app, uid="u-1", email="ada@x.dev", **fields):
    with app.app_context():
        user = User(
            id=uid, email=email, position="Dev", location="Berlin",
            job_type="full-time", created_at=datetime(2026, 1, 1),
            confirmation_token=fields.pop("confirmation_token", "tok-1"),
        )
        for key, value in fields.items():
            setattr(user, key, value)
        db.session.add(user)
        db.session.commit()
    return uid


def _client(app, email="ada@x.dev"):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def test_patch_settings_toggles_and_persists_digest_paused():
    app = _app()
    _seed(app)
    client = _client(app)

    paused = client.patch("/users/u-1/settings", json={"digest_paused": True})
    assert paused.status_code == 200
    assert paused.get_json() == {
        "user_id": "u-1",
        "email": "ada@x.dev",
        "is_confirmed": False,
        "is_active": True,
        "digest_paused": True,
    }
    with app.app_context():
        assert User.query.filter_by(id="u-1").one().digest_paused is True

    resumed = client.patch("/users/u-1/settings", json={"digest_paused": False})
    assert resumed.status_code == 200
    assert resumed.get_json()["digest_paused"] is False
    with app.app_context():
        assert User.query.filter_by(id="u-1").one().digest_paused is False


def test_patch_settings_rejects_non_bool_values():
    app = _app()
    _seed(app)
    client = _client(app)
    for payload in (
        {}, {"digest_paused": "true"}, {"digest_paused": 1},
        {"digest_paused": None}, {"other": True},
    ):
        response = client.patch("/users/u-1/settings", json=payload)
        assert response.status_code == 400, payload
        assert response.get_json() == {
            "message": "Invalid request",
            "errors": {"digest_paused": "Must be true or false"},
        }


def test_patch_settings_requires_auth_ownership_and_origin():
    app = _app()
    _seed(app)
    _seed(app, "u-2", "bob@x.dev")

    unauth = app.test_client().patch("/users/u-1/settings", json={"digest_paused": True})
    assert unauth.status_code == 401

    client = _client(app)
    unowned = client.patch("/users/u-2/settings", json={"digest_paused": True})
    assert unowned.status_code == 404

    evil = client.patch(
        "/users/u-1/settings", json={"digest_paused": True},
        headers={"Origin": "https://evil.example"},
    )
    assert evil.status_code == 403

    allowed = client.patch(
        "/users/u-1/settings", json={"digest_paused": True},
        headers={"Origin": "https://yourjobfinder.website"},
    )
    assert allowed.status_code == 200


def test_digest_paused_profile_is_excluded_from_notified_users():
    app = _app()
    _seed(app, "u-ok", "ok@x.dev", is_confirmed=True)
    _seed(app, "u-paused", "paused@x.dev", is_confirmed=True, digest_paused=True)
    _seed(app, "u-pending", "pending@x.dev", is_confirmed=False, digest_paused=True)

    with app.app_context():
        ids = {u.id for u in UserManager().get_notified_users()}
    assert ids == {"u-ok"}


def test_notify_user_direct_guard_skips_digest_paused():
    app = _app()
    _seed(app, "u-paused", "paused@x.dev", is_confirmed=True, digest_paused=True)
    job = JobPostingModel(
        title="Dev", company="Acme", link="https://x/1", location="Berlin",
        date_posted="2026-01-01", description="",
    )
    with app.app_context():
        user = UserManager().get_user("u-paused")
        with patch.object(notifications, "find_jobs", return_value=[job]) as find_jobs, \
                patch.object(notifications, "notify_jobs") as notify_jobs:
            notifications.notify_user(user)
        assert find_jobs.call_count == 0
        assert notify_jobs.call_count == 0


def test_admin_reactivation_does_not_clear_digest_pause():
    app = _app()
    _seed(app, "u-1", is_confirmed=True, is_active=False, digest_paused=True)
    with app.app_context():
        manager = UserManager()
        user = manager.set_user_active("u-1", True)
        assert user.is_active is True
        assert user.digest_paused is True
        assert "u-1" not in {u.id for u in manager.get_notified_users()}


def test_resend_confirmation_confirmed_user_returns_409():
    app = _app()
    _seed(app, is_confirmed=True)
    client = _client(app)
    with patch("infrastructure.app_factory.send_welcome_email") as send:
        response = client.post("/users/u-1/resend-confirmation")
    assert response.status_code == 409
    assert response.get_json() == {"message": "This email is already confirmed."}
    send.assert_not_called()


def test_resend_confirmation_sends_with_raise_on_error():
    app = _app()
    _seed(app, is_confirmed=False, confirmation_token="tok-9")
    client = _client(app)
    with patch("infrastructure.app_factory.send_welcome_email") as send:
        response = client.post("/users/u-1/resend-confirmation")
    assert response.status_code == 200
    assert response.get_json() == {
        "message": "Confirmation email sent. Check your inbox."
    }
    assert send.call_count == 1
    assert send.call_args.kwargs["raise_on_error"] is True
    sent_user = send.call_args.args[0]
    assert sent_user.id == "u-1"
    assert sent_user.confirmation_token == "tok-9"


def test_resend_confirmation_throttles_after_three_attempts():
    app = _app()
    _seed(app, is_confirmed=False)
    client = _client(app)
    with patch("infrastructure.app_factory.send_welcome_email"):
        for _ in range(3):
            assert client.post("/users/u-1/resend-confirmation").status_code == 200
        fourth = client.post("/users/u-1/resend-confirmation")
    assert fourth.status_code == 429
    assert fourth.get_json() == {
        "message": "Too many requests. Try again in a few minutes."
    }


def test_resend_confirmation_mail_failure_returns_500_without_leaking_text():
    app = _app()
    _seed(app, is_confirmed=False)
    client = _client(app)
    with patch("infrastructure.app_factory.send_welcome_email",
               side_effect=RuntimeError("smtp secret detail")):
        response = client.post("/users/u-1/resend-confirmation")
    assert response.status_code == 500
    assert response.get_json() == {
        "message": "Could not send the confirmation email. Try again."
    }
    assert "smtp secret detail" not in response.get_data(as_text=True)


def test_resend_confirmation_requires_auth_ownership_and_origin():
    app = _app()
    _seed(app, is_confirmed=False)
    _seed(app, "u-2", "bob@x.dev", is_confirmed=False)
    assert app.test_client().post("/users/u-1/resend-confirmation").status_code == 401

    client = _client(app)
    assert client.post("/users/u-2/resend-confirmation").status_code == 404
    evil = client.post(
        "/users/u-1/resend-confirmation",
        headers={"Origin": "https://evil.example"},
    )
    assert evil.status_code == 403
