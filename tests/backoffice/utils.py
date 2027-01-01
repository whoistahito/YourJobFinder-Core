"""Shared helpers for backoffice tests."""
import re

BASE_URL = "https://localhost"
TEST_PASSWORD = "correct-horse-battery-staple"
TEST_SECRET = "test-backoffice-secret"


def extract_csrf(html_text: str) -> str:
    match = re.search(
        r"<input\b[^>]*\bname=[\"']csrf_token[\"'][^>]*>", html_text
    )
    if not match:
        raise AssertionError("csrf_token hidden input not found")
    value = re.search(r"\bvalue=[\"']([^\"']*)[\"']", match.group(0))
    if not value:
        raise AssertionError("csrf_token value not found")
    return value.group(1)


class HttpsClient:
    """Test client that defaults to an HTTPS base URL for Secure cookies."""

    def __init__(self, app):
        self._client = app.test_client()

    def _with_base_url(self, kwargs):
        kwargs.setdefault("base_url", BASE_URL)
        return kwargs

    def get(self, *args, **kwargs):
        return self._client.get(*args, **self._with_base_url(kwargs))

    def post(self, *args, **kwargs):
        return self._client.post(*args, **self._with_base_url(kwargs))

    def __getattr__(self, name):
        return getattr(self._client, name)


def get_csrf_from_page(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return extract_csrf(response.get_data(as_text=True))


def do_login(client, password=TEST_PASSWORD, headers=None):
    token = get_csrf_from_page(client, "/backoffice/login")
    return client.post(
        "/backoffice/login",
        data={"password": password, "csrf_token": token},
        headers=headers or {},
    )


def get_authed_csrf(client):
    return get_csrf_from_page(client, "/backoffice/emails")
