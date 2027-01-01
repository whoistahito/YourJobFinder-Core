"""Backoffice analytics active/inactive toggle: CSRF, origin, target, redirects."""
from datetime import datetime
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from db.database_service import UserManager
from db.models import User
from extension import db
from tests.backoffice.utils import extract_csrf, get_csrf_from_page


def _seed_user(app, *, email="alice@example.com", is_active=True, **overrides):
    with app.app_context():
        user = User(
            email=email,
            position=overrides.pop("position", "Developer"),
            location=overrides.pop("location", "Berlin"),
            job_type=overrides.pop("job_type", "full-time"),
            created_at=overrides.pop(
                "created_at", datetime(2026, 1, 1, 12, 0, 0)
            ),
            is_confirmed=overrides.pop("is_confirmed", True),
            is_active=is_active,
            **overrides,
        )
        db.session.add(user)
        db.session.commit()
        return user.id


def _is_active(app, user_id):
    with app.app_context():
        db.session.expire_all()
        user = User.query.filter_by(id=user_id).one_or_none()
        return bool(user.is_active) if user is not None else None


def _toggle_url(user_id):
    return f"/backoffice/analytics/users/{user_id}/active"


def _post_toggle(client, user_id, token, *, active=None, next_path=None, headers=None):
    data = {"csrf_token": token}
    if active is not None:
        data["active"] = active
    if next_path is not None:
        data["next"] = next_path
    return client.post(_toggle_url(user_id), data=data, headers=headers or {})


def test_pause_active_user_303_updates_db_flashes_success_and_audits(
    app, authed_client
):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")
    next_path = "/backoffice/analytics?q=alice&state=active"

    with patch("backoffice.routes.logger.info") as audit:
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path=next_path,
        )

    assert response.status_code == 303
    assert response.headers["Location"] == next_path
    assert _is_active(app, user_id) is False
    audit.assert_called_once_with(
        f"Backoffice audit: user_id={user_id} alerts_active=False"
    )

    followed = authed_client.get(response.headers["Location"]).get_data(
        as_text=True
    )
    assert "Alerts paused for alice@example.com." in followed
    assert "flash--success" in followed


def test_resume_inactive_user_303_updates_db_flashes_success_and_audits(
    app, authed_client
):
    user_id = _seed_user(app, email="bob@example.com", is_active=False)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info") as audit:
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active="true",
            next_path="/backoffice/analytics",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/analytics"
    assert _is_active(app, user_id) is True
    audit.assert_called_once_with(
        f"Backoffice audit: user_id={user_id} alerts_active=True"
    )

    followed = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert "Alerts resumed for bob@example.com." in followed
    assert "flash--success" in followed


@pytest.mark.parametrize(
    "initial_active,target,message",
    [
        (True, "true", "Alerts are already active for alice@example.com."),
        (False, "false", "Alerts are already paused for alice@example.com."),
    ],
)
def test_same_target_noop_flashes_info_skips_audit_and_write(
    app, authed_client, initial_active, target, message
):
    user_id = _seed_user(app, email="alice@example.com", is_active=initial_active)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info") as audit, patch.object(
        UserManager, "set_user_active"
    ) as set_active:
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active=target,
            next_path="/backoffice/analytics",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/analytics"
    assert _is_active(app, user_id) is initial_active
    audit.assert_not_called()
    set_active.assert_not_called()

    followed = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert message in followed
    assert "flash--info" in followed


def test_posting_pause_twice_is_idempotent_and_audits_only_the_change(
    app, authed_client
):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info") as audit:
        first = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
        )
        assert first.status_code == 303
        assert _is_active(app, user_id) is False
        first_page = authed_client.get("/backoffice/analytics").get_data(
            as_text=True
        )
        assert "Alerts paused for alice@example.com." in first_page
        assert "flash--success" in first_page

        second = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
        )
        assert second.status_code == 303
        assert _is_active(app, user_id) is False
        second_page = authed_client.get("/backoffice/analytics").get_data(
            as_text=True
        )
        assert "Alerts are already paused for alice@example.com." in second_page
        assert "flash--info" in second_page

        audit.assert_called_once_with(
            f"Backoffice audit: user_id={user_id} alerts_active=False"
        )


@pytest.mark.parametrize(
    "active_value",
    [None, "", " ", "1", "0", "on", "off", "yes", "no", "flip", "toggle", "TRUE?"],
)
def test_invalid_target_values_400_without_db_access_or_log(
    app, authed_client, active_value
):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")
    data = {
        "csrf_token": token,
        "next": "/backoffice/analytics",
    }
    if active_value is not None:
        data["active"] = active_value

    with patch("backoffice.routes.UserManager") as manager, patch(
        "backoffice.routes.logger.info"
    ) as audit:
        response = authed_client.post(_toggle_url(user_id), data=data)

    assert response.status_code == 400
    manager.assert_not_called()
    audit.assert_not_called()
    assert _is_active(app, user_id) is True


def test_missing_or_bad_csrf_400_without_db_change(app, authed_client):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")
    url = _toggle_url(user_id)

    with patch("backoffice.routes.UserManager") as manager, patch(
        "backoffice.routes.logger.info"
    ) as audit:
        missing = authed_client.post(
            url, data={"active": "false", "next": "/backoffice/analytics"}
        )
        bad = authed_client.post(
            url,
            data={
                "csrf_token": token + "x",
                "active": "false",
                "next": "/backoffice/analytics",
            },
        )
        empty = authed_client.post(
            url,
            data={
                "csrf_token": "",
                "active": "false",
                "next": "/backoffice/analytics",
            },
        )

    assert missing.status_code == 400
    assert bad.status_code == 400
    assert empty.status_code == 400
    manager.assert_not_called()
    audit.assert_not_called()
    assert _is_active(app, user_id) is True


def test_cross_origin_origin_and_referer_400_matching_origin_303(
    app, authed_client
):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info") as audit:
        evil_origin = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
            headers={"Origin": "https://evil.example"},
        )
        evil_referer = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
            headers={"Referer": "https://evil.example/backoffice/analytics"},
        )
        assert evil_origin.status_code == 400
        assert evil_referer.status_code == 400
        assert _is_active(app, user_id) is True
        audit.assert_not_called()

        ok = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
            headers={"Origin": "https://localhost"},
        )

    assert ok.status_code == 303
    assert ok.headers["Location"] == "/backoffice/analytics"
    assert _is_active(app, user_id) is False
    audit.assert_called_once_with(
        f"Backoffice audit: user_id={user_id} alerts_active=False"
    )


def test_unknown_user_303_flashes_not_found_without_log(app, authed_client):
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")
    next_path = "/backoffice/analytics?q=ghost"

    with patch("backoffice.routes.logger.info") as audit, patch.object(
        UserManager, "set_user_active"
    ) as set_active:
        response = _post_toggle(
            authed_client,
            "missing-user-id",
            token,
            active="false",
            next_path=next_path,
        )

    assert response.status_code == 303
    assert response.headers["Location"] == next_path
    audit.assert_not_called()
    set_active.assert_not_called()

    followed = authed_client.get(next_path).get_data(as_text=True)
    assert "User not found." in followed
    assert "flash--error" in followed


def test_evil_next_values_fall_back_to_analytics_path(app, authed_client):
    evil_values = [
        "https://evil.example/backoffice/analytics",
        "http://evil.example",
        "//evil.example/backoffice/analytics",
        "/\\evil.example",
        "/\\evil.example/backoffice/analytics",
        "/backoffice/emails",
        "/backoffice/analytics/",
        "/backoffice/analytics/../backoffice/emails",
        "javascript:alert(1)",
        "?q=alice",
        "/backoffice/analytics#top",
        "/backoffice/analytics?q=x#frag",
        "/backoffice/analytics\r\nLocation: https://evil.example",
        "backoffice/analytics",
        "",
        "/backoffice/analytics\u00e9",
        "a" * 2049,
    ]
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    for index, evil in enumerate(evil_values):
        user_id = _seed_user(
            app,
            email=f"user{index}@example.com",
            position=f"Role {index}",
            is_active=True,
        )
        with patch("backoffice.routes.logger.info") as audit:
            response = _post_toggle(
                authed_client,
                user_id,
                token,
                active="false",
                next_path=evil,
            )
        assert response.status_code == 303, evil
        location = response.headers["Location"]
        assert location == "/backoffice/analytics", evil
        parts = urlsplit(location)
        assert parts.scheme == "", evil
        assert parts.netloc == "", evil
        assert not location.startswith("//"), evil
        assert _is_active(app, user_id) is False, evil
        audit.assert_called_once()


def test_missing_next_falls_back_to_analytics_path(app, authed_client):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info"):
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/analytics"
    assert _is_active(app, user_id) is False


@pytest.mark.parametrize(
    "next_path",
    [
        "/backoffice/analytics?q=alice%40example.com&state=unconfirmed&page=2",
        "/backoffice/analytics?q=alice+smith&state=active&page=3",
        "/backoffice/analytics?state=confirmed",
        "/backoffice/analytics?page=2",
    ],
)
def test_valid_filtered_next_is_preserved_verbatim(app, authed_client, next_path):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)
    token = get_csrf_from_page(authed_client, "/backoffice/analytics")

    with patch("backoffice.routes.logger.info"):
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path=next_path,
        )

    assert response.status_code == 303
    assert response.headers["Location"] == next_path
    assert _is_active(app, user_id) is False


def test_stored_xss_email_escaped_in_table_button_and_flash(app, authed_client):
    payload = "<script>alert(1)</script>@evil.test"
    user_id = _seed_user(app, email=payload, is_active=True)

    page = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert "<script" not in page.lower()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;@evil.test" in page
    assert (
        "Pause alerts for &lt;script&gt;alert(1)&lt;/script&gt;@evil.test"
    ) in page

    token = extract_csrf(page)
    with patch("backoffice.routes.logger.info"):
        response = _post_toggle(
            authed_client,
            user_id,
            token,
            active="false",
            next_path="/backoffice/analytics",
        )

    assert response.status_code == 303
    assert _is_active(app, user_id) is False
    followed = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert "<script" not in followed.lower()
    assert (
        "Alerts paused for &lt;script&gt;alert(1)&lt;/script&gt;@evil.test."
        in followed
    )
    assert "flash--success" in followed
    assert (
        "Resume alerts for &lt;script&gt;alert(1)&lt;/script&gt;@evil.test"
    ) in followed


def test_unauthenticated_toggle_redirects_to_login_without_db_change(app, client):
    user_id = _seed_user(app, email="alice@example.com", is_active=True)

    with patch("backoffice.routes.logger.info") as audit:
        response = client.post(
            _toggle_url(user_id),
            data={
                "csrf_token": "whatever",
                "active": "false",
                "next": "/backoffice/analytics",
            },
        )

    assert response.status_code == 302
    assert response.headers["Location"] == "/backoffice/login"
    assert _is_active(app, user_id) is True
    audit.assert_not_called()
