"""Signup sends the confirmation email in-request (event-driven), replacing
the old worker poll. Verify it fires once per new user and not for duplicates,
and that the response never exposes the user id.
Run: pytest tests/delivery/test_signup_welcome_email.py
"""
from unittest.mock import patch

from extension import db
from infrastructure.app_factory import create_app

PAYLOAD = {"email": "a@b.com", "position": "Dev", "location": "Berlin", "jobType": "full"}


def _client():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app.test_client()


def test_signup_sends_welcome_email_once_and_not_for_duplicates():
    client = _client()
    with patch("infrastructure.app_factory.send_welcome_email") as send:
        assert client.post("/user", json=PAYLOAD).status_code == 201
        assert send.call_count == 1
        # Same email/position/location → add_user returns None → no second email.
        assert client.post("/user", json=PAYLOAD).status_code == 201
        assert send.call_count == 1


def test_signup_response_never_exposes_the_user_id():
    client = _client()
    with patch("infrastructure.app_factory.send_welcome_email"):
        first = client.post("/user", json=PAYLOAD)
        duplicate = client.post("/user", json=PAYLOAD)

    for response in (first, duplicate):
        assert response.status_code == 201
        body = response.get_json()
        assert body == {"message": "User added successfully!"}
        assert "user_id" not in body
    assert "Set-Cookie" not in first.headers


def test_signup_succeeds_even_if_email_send_fails():
    client = _client()
    with patch("infrastructure.app_factory.send_welcome_email", side_effect=RuntimeError("smtp down")):
        assert client.post("/user", json=PAYLOAD).status_code == 201


def test_signup_invalid_body_returns_400():
    client = _client()
    assert client.post("/user", json={"email": "a@b.com"}).status_code == 400
    assert client.post("/user", data="not json").status_code == 400


def test_signup_unexpected_error_does_not_leak_exception_text():
    client = _client()
    with patch("infrastructure.app_factory.UserManager.add_user",
               side_effect=RuntimeError("secret db detail")):
        response = client.post("/user", json=PAYLOAD)
    assert response.status_code == 500
    assert "secret db detail" not in response.get_data(as_text=True)
