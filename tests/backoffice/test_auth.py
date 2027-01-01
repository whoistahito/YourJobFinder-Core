"""Auth gate, login/logout, CSRF, origin checks and session hardening."""
from unittest.mock import patch

import pytest

from backoffice import service as backoffice_service
from infrastructure.app_factory import create_app
from tests.backoffice.utils import (
    HttpsClient,
    TEST_PASSWORD,
    do_login,
    extract_csrf,
    get_authed_csrf,
)


def test_unauthenticated_requests_redirect_to_login(client):
    for method, path in [
        ("GET", "/backoffice/emails"),
        ("GET", "/backoffice/analytics"),
        ("GET", "/backoffice"),
        ("POST", "/backoffice/emails/send"),
        ("POST", "/backoffice/logout"),
        ("POST", "/backoffice/analytics/users/x/active"),
        ("GET", "/backoffice/emails?next=https://evil.example"),
    ]:
        response = (
            client.get(path) if method == "GET" else client.post(path)
        )
        assert response.status_code == 302
        assert response.headers["Location"] == "/backoffice/login"


def test_login_page_renders_200_with_csrf(client):
    response = client.get("/backoffice/login")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    extract_csrf(html)
    assert 'name="password"' in html


def test_wrong_password_is_401_generic_and_does_not_authenticate(client):
    token = extract_csrf(
        client.get("/backoffice/login").get_data(as_text=True)
    )
    with patch("time.sleep") as sleep:
        response = client.post(
            "/backoffice/login",
            data={"password": "wrong-password", "csrf_token": token},
        )

    assert response.status_code == 401
    sleep.assert_called_once()
    assert 0.4 <= sleep.call_args.args[0] <= 0.6
    html = response.get_data(as_text=True)
    assert "Incorrect password" in html
    assert "wrong-password" not in html
    with client.session_transaction(base_url="https://localhost/backoffice/emails") as sess:
        assert sess.get("backoffice_auth") is not True
    assert client.get("/backoffice/emails").status_code == 302


def test_correct_password_303_emails_rotates_session_and_sets_cookie(client):
    with client.session_transaction(base_url="https://localhost/backoffice/emails") as sess:
        sess["pre_login_marker"] = "stale"
        sess["csrf_token"] = "old-csrf-token"
    token = extract_csrf(
        client.get("/backoffice/login").get_data(as_text=True)
    )
    assert token == "old-csrf-token"

    response = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
    )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/emails"
    cookie = response.headers.get("Set-Cookie", "")
    lowered = cookie.lower()
    assert "yjf_backoffice_session=" in cookie
    assert "httponly" in lowered
    assert "samesite=lax" in lowered
    assert "path=/backoffice" in lowered
    assert "secure" in lowered
    assert "wrong-password" not in response.get_data(as_text=True)

    with client.session_transaction(base_url="https://localhost/backoffice/emails") as sess:
        assert sess.get("backoffice_auth") is True
        assert sess.get("pre_login_marker") is None
        assert sess.get("csrf_token") not in (None, "", "old-csrf-token")
        assert sess.permanent is True

    assert client.get("/backoffice/emails").status_code == 200


def test_authenticated_login_and_root_redirect_to_emails(authed_client):
    login = authed_client.get("/backoffice/login")
    assert login.status_code == 302
    assert login.headers["Location"] == "/backoffice/emails"

    root = authed_client.get("/backoffice")
    assert root.status_code == 302
    assert root.headers["Location"] == "/backoffice/emails"


def test_no_open_redirect_on_login(client):
    token = extract_csrf(
        client.get("/backoffice/login?next=https://evil.example").get_data(as_text=True)
    )
    response = client.post(
        "/backoffice/login?next=https://evil.example",
        data={
            "password": TEST_PASSWORD,
            "csrf_token": token,
            "next": "https://evil.example",
        },
    )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/emails"


def test_logout_clears_session_and_redirects_303(authed_client):
    token = get_authed_csrf(authed_client)

    response = authed_client.post(
        "/backoffice/logout", data={"csrf_token": token}
    )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/login"
    with authed_client.session_transaction(base_url="https://localhost/backoffice/emails") as sess:
        assert sess.get("backoffice_auth") is None
    assert authed_client.get("/backoffice/emails").status_code == 302


def test_login_csrf_missing_or_bad_400(client):
    missing = client.post(
        "/backoffice/login", data={"password": TEST_PASSWORD}
    )
    assert missing.status_code == 400

    token = extract_csrf(
        client.get("/backoffice/login").get_data(as_text=True)
    )
    bad = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token + "x"},
    )
    assert bad.status_code == 400

    no_token_with_session = client.post(
        "/backoffice/login", data={"password": TEST_PASSWORD, "csrf_token": ""}
    )
    assert no_token_with_session.status_code == 400


def test_logout_csrf_missing_or_bad_400(authed_client):
    assert authed_client.post("/backoffice/logout").status_code == 400

    token = get_authed_csrf(authed_client)
    response = authed_client.post(
        "/backoffice/logout", data={"csrf_token": token + "bad"}
    )
    assert response.status_code == 400
    assert authed_client.get("/backoffice/emails").status_code == 200


def test_email_send_csrf_missing_or_bad_400(authed_client):
    data = {"email": "tester@example.com", "template": "welcome"}
    assert authed_client.post("/backoffice/emails/send", data=data).status_code == 400

    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email") as mail:
        response = authed_client.post(
            "/backoffice/emails/send",
            data={**data, "csrf_token": token + "bad"},
        )
    assert response.status_code == 400
    mail.assert_not_called()


def test_login_origin_and_referer_mismatch_400(client):
    token = extract_csrf(
        client.get("/backoffice/login").get_data(as_text=True)
    )
    evil_origin = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
        headers={"Origin": "https://evil.example"},
    )
    assert evil_origin.status_code == 400

    evil_referer = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
        headers={"Referer": "https://evil.example/backoffice/login"},
    )
    assert evil_referer.status_code == 400

    null_origin = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
        headers={"Origin": "null"},
    )
    assert null_origin.status_code == 400

    ok = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
        headers={"Origin": "https://localhost"},
    )
    assert ok.status_code == 303


def test_proxy_fix_uses_forwarded_host_for_origin_check(client):
    token = extract_csrf(
        client.get("/backoffice/login").get_data(as_text=True)
    )
    response = client.post(
        "/backoffice/login",
        data={"password": TEST_PASSWORD, "csrf_token": token},
        headers={
            "Origin": "https://api.yourjobfinder.website",
            "X-Forwarded-Host": "api.yourjobfinder.website",
            "X-Forwarded-Proto": "https",
        },
    )

    assert response.status_code == 303


def test_logout_and_send_reject_cross_origin(authed_client):
    token = get_authed_csrf(authed_client)

    logout = authed_client.post(
        "/backoffice/logout",
        data={"csrf_token": token},
        headers={"Origin": "https://evil.example"},
    )
    assert logout.status_code == 400
    assert authed_client.get("/backoffice/emails").status_code == 200

    with patch("notifications.send_email") as mail:
        send = authed_client.post(
            "/backoffice/emails/send",
            data={
                "email": "tester@example.com",
                "template": "welcome",
                "csrf_token": token,
            },
            headers={"Origin": "https://evil.example"},
        )
    assert send.status_code == 400
    mail.assert_not_called()


def test_cookie_secure_can_be_disabled_with_factory_arg(make_app):
    app = make_app(backoffice_cookie_secure=False)
    client = HttpsClient(app)

    response = do_login(client)

    assert response.status_code == 303
    cookie = response.headers.get("Set-Cookie", "")
    assert "secure" not in cookie.lower()
    assert app.config["SESSION_COOKIE_SECURE"] is False


def test_cookie_secure_env_override(monkeypatch, _clean_backoffice_env):
    monkeypatch.setenv("backoffice_cookie_secure", "false")
    app = create_app(
        db_uri="sqlite:///:memory:",
        backoffice_password=TEST_PASSWORD,
        backoffice_secret="s",
    )

    assert app.config["SESSION_COOKIE_SECURE"] is False


def test_session_config_defaults(make_app):
    app = make_app()

    assert app.config["SESSION_COOKIE_NAME"] == "yjf_backoffice_session"
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"
    assert app.config["SESSION_COOKIE_PATH"] == "/backoffice"
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["SESSION_REFRESH_EACH_REQUEST"] is False
    assert app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 12 * 3600


def test_derived_secret_is_stable_for_same_password(_clean_backoffice_env):
    first = create_app(
        db_uri="sqlite:///:memory:", backoffice_password="same-password"
    )
    second = create_app(
        db_uri="sqlite:///:memory:", backoffice_password="same-password"
    )
    other = create_app(
        db_uri="sqlite:///:memory:", backoffice_password="different-password"
    )

    key = first.config["SECRET_KEY"]
    assert key == second.config["SECRET_KEY"]
    assert key != other.config["SECRET_KEY"]
    assert len(key) == 64


def test_explicit_secret_and_env_secret_override_derivation(
    monkeypatch, _clean_backoffice_env
):
    explicit = create_app(
        db_uri="sqlite:///:memory:",
        backoffice_password="pw",
        backoffice_secret="explicit-secret",
    )
    assert explicit.config["SECRET_KEY"] == "explicit-secret"

    monkeypatch.setenv("backoffice_secret", "env-secret")
    from_env = create_app(
        db_uri="sqlite:///:memory:", backoffice_password="pw"
    )
    assert from_env.config["SECRET_KEY"] == "env-secret"


def test_password_check_uses_compare_digest():
    with patch("backoffice.service.hmac.compare_digest", return_value=True) as compare:
        assert backoffice_service.check_password("a", "b") is True
    compare.assert_called_once()
    assert backoffice_service.check_password("a", "") is False
