"""BackofficeCredential reads lowercase container env names first."""
from credential import BackofficeCredential, CloudflareCredential


def test_lowercase_names_win(monkeypatch):
    monkeypatch.setenv("backoffice_password", "lower-pass")
    monkeypatch.setenv("BACKOFFICE_PASSWORD", "upper-pass")
    monkeypatch.setenv("backoffice_secret", "lower-secret")
    monkeypatch.setenv("BACKOFFICE_SECRET", "upper-secret")

    assert BackofficeCredential.get_password() == "lower-pass"
    assert BackofficeCredential.get_secret() == "lower-secret"


def test_uppercase_fallback(monkeypatch):
    monkeypatch.setenv("BACKOFFICE_PASSWORD", "upper-pass")
    monkeypatch.setenv("BACKOFFICE_SECRET", "upper-secret")

    assert BackofficeCredential.get_password() == "upper-pass"
    assert BackofficeCredential.get_secret() == "upper-secret"


def test_empty_lowercase_falls_back_to_uppercase(monkeypatch):
    monkeypatch.setenv("backoffice_password", "")
    monkeypatch.setenv("BACKOFFICE_PASSWORD", "upper-pass")

    assert BackofficeCredential.get_password() == "upper-pass"


def test_absent_values_are_none():
    assert BackofficeCredential.get_password() is None
    assert BackofficeCredential.get_secret() is None


def test_existing_cloudflare_credential_unchanged(monkeypatch):
    monkeypatch.setenv("cloudflare_email_welcome_from", "custom@example.com")
    assert CloudflareCredential.get_welcome_from() == "custom@example.com"
