"""Security headers and CORS scoping for /backoffice*."""
from infrastructure.app_factory import create_app
from tests.backoffice.utils import HttpsClient

EXPECTED_CSP = (
    "default-src 'none'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)


def _assert_backoffice_headers(response):
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "same-origin"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Content-Security-Policy"] == EXPECTED_CSP
    assert "Access-Control-Allow-Origin" not in response.headers


def test_login_response_has_hardening_headers_and_no_acao(client):
    response = client.get(
        "/backoffice/login",
        headers={"Origin": "https://frontend.example"},
    )

    assert response.status_code == 200
    _assert_backoffice_headers(response)


def test_redirects_and_unknown_backoffice_paths_have_headers(client):
    redirect = client.get("/backoffice/emails")
    assert redirect.status_code == 302
    _assert_backoffice_headers(redirect)

    missing = client.get("/backoffice/does-not-exist")
    assert missing.status_code == 404
    _assert_backoffice_headers(missing)


def test_disabled_backoffice_404_still_has_headers(_clean_backoffice_env):
    app = create_app(db_uri="sqlite:///:memory:")
    client = HttpsClient(app)

    response = client.get("/backoffice/login")

    assert response.status_code == 404
    _assert_backoffice_headers(response)


def test_backoffice_preflight_has_no_cors_headers(client):
    response = client._client.options(
        "/backoffice/emails",
        base_url="https://localhost",
        headers={
            "Origin": "https://frontend.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code in (200, 302, 404, 405)
    assert "Access-Control-Allow-Origin" not in response.headers


def test_public_api_cors_allowlist(client):
    allowed = "https://yourjobfinder.website"
    response = client.get(
        "/users/missing/profile",
        headers={"Origin": allowed},
    )

    assert response.status_code == 401
    assert response.headers["Access-Control-Allow-Origin"] == allowed
    assert response.headers["Access-Control-Allow-Credentials"] == "true"
    assert "X-Robots-Tag" not in response.headers
    assert "Content-Security-Policy" not in response.headers

    blocked = client.get(
        "/users/missing/profile",
        headers={"Origin": "https://evil.example"},
    )
    assert "Access-Control-Allow-Origin" not in blocked.headers

    preflight = client._client.options(
        "/users/missing/profile",
        base_url="https://localhost",
        headers={
            "Origin": allowed,
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert preflight.headers["Access-Control-Allow-Origin"] == allowed
    assert preflight.headers["Access-Control-Allow-Credentials"] == "true"

    bad_preflight = client._client.options(
        "/users/missing/profile",
        base_url="https://localhost",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "PATCH",
        },
    )
    assert "Access-Control-Allow-Origin" not in bad_preflight.headers
