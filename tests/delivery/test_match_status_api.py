"""Delivery tests for match status updates and status in GET matches."""
from datetime import datetime, timezone

from db.database_service import SessionManager, SESSION_COOKIE_NAME
from db.models import User
from domain.matched_job import MatchedJob
from extension import db
from infrastructure.app_factory import create_app
from infrastructure.job_match_repository import SqlAlchemyJobMatchRepository


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed_user(app, uid="u-1", email="ada@x.dev"):
    with app.app_context():
        db.session.add(User(id=uid, email=email, position="Dev",
                            location="Berlin", job_type="full-time"))
        db.session.commit()


def _seed_match(app, mid, user_id="u-1"):
    with app.app_context():
        SqlAlchemyJobMatchRepository(db).save(MatchedJob(
            id=mid, user_id=user_id, title=f"Role {mid}", company="Acme",
            location="Remote", job_url=f"https://j/{mid}", date_posted="2026-01-01",
            score=80, created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))


def _client(app, email="ada@x.dev"):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def test_patch_match_transitions_through_all_statuses():
    app = _app()
    _seed_user(app)
    _seed_match(app, 1)
    client = _client(app)

    for status in ("saved", "archived", "new"):
        response = client.patch(
            "/users/u-1/matches/1", json={"status": status},
        )
        assert response.status_code == 200
        match = response.get_json()["match"]
        assert match["status"] == status
        assert match["id"] == 1
        assert match["title"] == "Role 1"
        assert set(match) == {
            "id", "title", "company", "location", "job_url",
            "date_posted", "score", "created_at", "status",
        }

    listed = client.get("/users/u-1/matches").get_json()["matches"]
    assert listed[0]["status"] == "new"


def test_patch_match_invalid_status_returns_400_envelope():
    app = _app()
    _seed_user(app)
    _seed_match(app, 1)
    client = _client(app)

    for payload in ({"status": "deleted"}, {}, {"status": 1}, None):
        response = client.patch("/users/u-1/matches/1", json=payload)
        assert response.status_code == 400, payload
        assert response.get_json() == {
            "message": "Invalid status",
            "errors": {"status": "Status must be new, saved, or archived"},
        }


def test_patch_match_unknown_or_other_users_match_returns_404():
    app = _app()
    _seed_user(app)
    _seed_user(app, "u-2", "bob@x.dev")
    _seed_match(app, 1, user_id="u-2")
    client = _client(app)

    unknown = client.patch("/users/u-1/matches/999", json={"status": "saved"})
    assert unknown.status_code == 404
    assert unknown.get_json() == {"message": "Unknown match"}

    other = client.patch("/users/u-1/matches/1", json={"status": "saved"})
    assert other.status_code == 404
    assert other.get_json() == {"message": "Unknown match"}


def test_patch_match_requires_auth_and_ownership():
    app = _app()
    _seed_user(app)
    _seed_match(app, 1)

    unauth = app.test_client().patch("/users/u-1/matches/1", json={"status": "saved"})
    assert unauth.status_code == 401

    other_email = _client(app, "bob@x.dev")
    denied = other_email.patch("/users/u-1/matches/1", json={"status": "saved"})
    assert denied.status_code == 404
    assert denied.get_json() == {"message": "Unknown user"}


def test_patch_match_is_origin_checked():
    app = _app()
    _seed_user(app)
    _seed_match(app, 1)
    client = _client(app)
    response = client.patch(
        "/users/u-1/matches/1", json={"status": "saved"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.get_json() == {"message": "Forbidden origin"}
