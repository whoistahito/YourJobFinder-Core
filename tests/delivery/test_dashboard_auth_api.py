"""Dashboard session auth, CORS allowlist, write-origin guard and logout."""
from datetime import timedelta
from unittest.mock import patch

from db.database_service import SessionManager, SESSION_COOKIE_NAME, _utcnow
from db.models import User, UserSession
from domain.job_match_repository import JobMatchRepository
from extension import db
from infrastructure.app_factory import create_app

ALLOWED = "https://yourjobfinder.website"
USER = {"email": "ada@lovelace.dev", "position": "Dev", "location": "Berlin",
        "jobType": "full-time"}


def _app(**kwargs):
    app = create_app(db_uri="sqlite:///:memory:", **kwargs)
    with app.app_context():
        db.create_all()
    return app


def _seed(app, uid="u-1", email="ada@lovelace.dev", **fields):
    with app.app_context():
        user = User(id=uid, email=email, position=fields.get("position", "Dev"),
                    location=fields.get("location", "Berlin"),
                    job_type=fields.get("job_type", "full-time"))
        for key in ("is_confirmed", "is_active", "digest_paused"):
            if key in fields:
                setattr(user, key, fields[key])
        db.session.add(user)
        db.session.commit()
    return uid


def _client_with_session(app, email):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client, raw


def _create_tables(app):
    with app.app_context():
        db.create_all()


def test_missing_cookie_returns_401_without_touching_the_db():
    app = create_app(db_uri="sqlite:///:memory:")  # no tables created
    client = app.test_client()

    for method, path in (
        ("GET", "/account"),
        ("GET", "/users/u-1/profile"),
        ("GET", "/users/u-1/matches"),
        ("PATCH", "/users/u-1/profile"),
        ("PATCH", "/users/u-1/settings"),
    ):
        response = client.open(path, method=method)
        assert response.status_code == 401, (method, path)
        assert response.get_json() == {"message": "Authentication required"}


def test_invalid_and_expired_cookies_return_401():
    app = _app()
    _seed(app)
    client, raw = _client_with_session(app, "ada@lovelace.dev")

    with app.app_context():
        row = UserSession.query.first()
        row.expires_at = _utcnow() - timedelta(minutes=1)
        db.session.commit()
    expired = client.get("/account")
    assert expired.status_code == 401

    bad = app.test_client()
    bad.set_cookie(SESSION_COOKIE_NAME, "bogus")
    assert bad.get("/account").status_code == 401


def test_unknown_and_unowned_profiles_are_404_but_owner_is_allowed():
    app = _app()
    _seed(app, "u-1", "ada@lovelace.dev")
    client, _ = _client_with_session(app, "ada@lovelace.dev")

    assert client.get("/users/u-1/profile").status_code == 200
    assert client.get("/users/does-not-exist/profile").status_code == 404
    assert client.get("/users/does-not-exist/matches").status_code == 404

    _seed(app, "u-2", "bob@lovelace.dev", position="PM", location="Paris")
    mixed = client.get("/users/u-2/profile")
    assert mixed.status_code == 404
    assert mixed.get_json() == {"message": "Unknown user"}


def test_owner_email_comparison_is_case_insensitive():
    app = _app()
    _seed(app, "u-1", "Ada@Lovelace.dev")
    client, _ = _client_with_session(app, "ada@lovelace.dev")
    assert client.get("/users/u-1/profile").status_code == 200


def test_inactive_and_unconfirmed_owner_is_still_reachable():
    app = _app()
    _seed(app, "u-1", "ada@lovelace.dev", is_confirmed=False, is_active=False)
    client, _ = _client_with_session(app, "ada@lovelace.dev")
    assert client.get("/users/u-1/profile").status_code == 200
    assert client.get("/users/u-1/matches").status_code == 200


def test_health_matches_route_is_public():
    app = _app()
    client = app.test_client()
    response = client.get("/users/_health/matches")
    assert response.status_code == 200
    assert response.get_json() == {"user_id": "_health", "email": None, "matches": []}


def test_health_matches_route_still_fails_500_when_db_query_fails():
    class BrokenRepo(JobMatchRepository):
        def list_for_user(self, user_id, since=None):
            raise RuntimeError("db down")
        def save(self, matched_job):
            raise RuntimeError("db down")
        def update_status(self, user_id, match_id, status):
            raise RuntimeError("db down")
        def delete_for_user(self, user_id):
            raise RuntimeError("db down")

    app = create_app(db_uri="sqlite:///:memory:", job_match_repo=BrokenRepo())
    response = app.test_client().get("/users/_health/matches")
    assert response.status_code == 500


def test_optimistic_preflight_bypasses_auth_and_sets_cors():
    app = _app()
    client = app.test_client()
    response = client.options(
        "/users/u-1/profile",
        headers={
            "Origin": ALLOWED,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert response.status_code != 401
    assert response.headers["Access-Control-Allow-Origin"] == ALLOWED
    assert response.headers["Access-Control-Allow-Credentials"] == "true"

    blocked = client.options(
        "/users/u-1/profile",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert "Access-Control-Allow-Origin" not in blocked.headers


def test_cors_headers_for_allowlisted_origin_only():
    app = _app()
    client = app.test_client()
    allowed = client.get("/account", headers={"Origin": ALLOWED})
    assert allowed.headers["Access-Control-Allow-Origin"] == ALLOWED
    assert allowed.headers["Access-Control-Allow-Credentials"] == "true"

    for origin in ("https://evil.example", "null", "https://yourjobfinder.website.evil.example"):
        blocked = client.get("/account", headers={"Origin": origin})
        assert "Access-Control-Allow-Origin" not in blocked.headers


def test_mutating_request_with_disallowed_origin_is_403_and_absent_origin_is_allowed():
    app = _app()
    client = app.test_client()
    with patch("infrastructure.app_factory.send_welcome_email"):
        allowed = client.post("/user", json=USER, headers={"Origin": ALLOWED})
        assert allowed.status_code == 201

        evil = client.post("/user", json=USER, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
        assert evil.get_json() == {"message": "Forbidden origin"}

        null_origin = client.post("/user", json=USER, headers={"Origin": "null"})
        assert null_origin.status_code == 403

        absent = client.post("/user", json=USER)
        assert absent.status_code == 201


def test_origin_guard_applies_to_authenticated_mutations():
    app = _app()
    _seed(app)
    client, _ = _client_with_session(app, "ada@lovelace.dev")
    response = client.patch(
        "/users/u-1/settings",
        json={"digest_paused": True},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.get_json() == {"message": "Forbidden origin"}


def test_origin_guard_excludes_backoffice_paths():
    app = create_app(db_uri="sqlite:///:memory:")  # backoffice disabled
    response = app.test_client().post(
        "/backoffice/login",
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 404
    assert response.get_json() is None or response.get_json() != {"message": "Forbidden origin"}


def test_frontend_origins_and_base_are_configurable_via_args_and_env(monkeypatch):
    app = create_app(
        db_uri="sqlite:///:memory:",
        frontend_origins=["https://app.example/", " https://extra.example "],
        frontend_base="https://app.example/",
    )
    assert app.config["FRONTEND_ORIGINS"] == [
        "https://app.example", "https://extra.example",
    ]
    assert app.config["FRONTEND_BASE"] == "https://app.example"
    loc = app.test_client().get("/").headers["Location"]
    assert loc == "https://app.example"

    monkeypatch.setenv("FRONTEND_ORIGINS", "https://env1.example/, https://env2.example")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://envbase.example/")
    monkeypatch.setenv("user_cookie_secure", "false")
    app2 = create_app(db_uri="sqlite:///:memory:")
    assert app2.config["FRONTEND_ORIGINS"] == [
        "https://env1.example", "https://env2.example",
    ]
    assert app2.config["FRONTEND_BASE"] == "https://envbase.example"
    assert app2.config["USER_COOKIE_SECURE"] is False


def test_default_frontend_config_preserves_existing_redirects():
    app = create_app(db_uri="sqlite:///:memory:")
    assert app.config["FRONTEND_ORIGINS"] == [
        "https://yourjobfinder.website", "https://www.yourjobfinder.website",
    ]
    assert app.config["FRONTEND_BASE"] == "https://yourjobfinder.website"
    assert app.config["USER_COOKIE_SECURE"] is True


def test_logout_revokes_session_and_clears_cookie():
    app = _app()
    _seed(app)
    client, raw = _client_with_session(app, "ada@lovelace.dev")
    assert client.get("/account").status_code == 200

    response = client.post("/auth/logout")
    assert response.status_code == 200
    assert response.get_json() == {"message": "Signed out."}
    cookie = response.headers.get("Set-Cookie", "")
    assert cookie.startswith("yjf_session=;")
    for attr in ("Expires=Thu, 01 Jan 1970", "Max-Age=0", "Path=/", "Secure",
                 "HttpOnly", "SameSite=Lax"):
        assert attr.lower() in cookie.lower(), f"missing {attr} in {cookie}"

    replay = app.test_client()
    replay.set_cookie(SESSION_COOKIE_NAME, raw)
    assert replay.get("/account").status_code == 401


def test_logout_without_cookie_is_idempotent_200():
    app = _app()
    response = app.test_client().post("/auth/logout")
    assert response.status_code == 200
    assert response.get_json() == {"message": "Signed out."}


def test_logout_is_origin_checked():
    app = _app()
    _seed(app)
    client, raw = _client_with_session(app, "ada@lovelace.dev")

    response = client.post("/auth/logout", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403

    still_valid = app.test_client()
    still_valid.set_cookie(SESSION_COOKIE_NAME, raw)
    assert still_valid.get("/account").status_code == 200


def test_cookie_secure_flag_honors_explicit_false():
    app = _app(user_cookie_secure=False)
    _seed(app)
    client = app.test_client()
    with app.app_context():
        token = User(
            id="id2", email="b@x.dev", position="Dev", location="Berlin",
            job_type="full-time", confirmation_token="tok",
        )
        db.session.add(token)
        db.session.commit()
    response = client.get("/confirm/tok")
    cookie = response.headers.get("Set-Cookie", "")
    assert "Secure" not in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
