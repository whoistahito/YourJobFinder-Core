"""Gate: unset/blank backoffice password disables every /backoffice* route."""
import pytest

from infrastructure.app_factory import create_app
from tests.backoffice.utils import HttpsClient


DISABLED_ROUTES = [
    ("GET", "/backoffice"),
    ("GET", "/backoffice/login"),
    ("GET", "/backoffice/emails"),
    ("GET", "/backoffice/analytics"),
    ("POST", "/backoffice/login"),
    ("POST", "/backoffice/logout"),
    ("POST", "/backoffice/emails/send"),
    ("POST", "/backoffice/analytics/users/x/active"),
    ("GET", "/backoffice/unknown"),
]


def _request(client, method, path):
    if method == "GET":
        return client.get(path)
    return client.post(path)


@pytest.mark.parametrize("method,path", DISABLED_ROUTES)
def test_blank_password_returns_404_without_session(make_app, method, path):
    app = make_app(backoffice_password="   ", create_tables=False)
    client = HttpsClient(app)

    response = _request(client, method, path)

    assert response.status_code == 404
    assert "Set-Cookie" not in response.headers


@pytest.mark.parametrize("method,path", DISABLED_ROUTES)
def test_no_env_password_returns_404_without_session(_clean_backoffice_env, method, path):
    app = create_app(db_uri="sqlite:///:memory:")
    assert app.config["BACKOFFICE_ENABLED"] is False
    client = HttpsClient(app)

    response = _request(client, method, path)

    assert response.status_code == 404
    assert "Set-Cookie" not in response.headers


def test_whitespace_only_env_password_is_disabled(monkeypatch):
    monkeypatch.setenv("backoffice_password", "  \t ")
    app = create_app(db_uri="sqlite:///:memory:")
    client = HttpsClient(app)

    response = client.get("/backoffice/login")

    assert response.status_code == 404
    assert "Set-Cookie" not in response.headers


def test_environment_password_enables_backoffice(monkeypatch):
    monkeypatch.setenv("backoffice_password", "env-secret-password")
    app = create_app(db_uri="sqlite:///:memory:", backoffice_secret="s")
    client = HttpsClient(app)

    response = client.get("/backoffice/login")

    assert response.status_code == 200
    assert app.config["SESSION_COOKIE_NAME"] == "yjf_backoffice_session"


def test_public_routes_work_when_backoffice_disabled(make_app):
    app = make_app(backoffice_password="")
    client = HttpsClient(app)

    health = client.get("/users/_health/matches")
    assert health.status_code == 200
    assert health.get_json() == {
        "user_id": "_health", "email": None, "matches": [],
    }

    gated = client.get("/users/missing/profile")
    assert gated.status_code == 401
    assert gated.get_json() == {"message": "Authentication required"}
