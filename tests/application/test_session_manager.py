"""Unit tests for SessionManager (hashed server-side session tokens)."""
import hashlib
from datetime import timedelta

from db.database_service import SessionManager, SESSION_TTL_DAYS, _utcnow
from db.models import UserSession
from extension import db
from infrastructure.app_factory import create_app


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def test_create_session_stores_only_the_sha256_hash_and_normalizes_email():
    app = _app()
    with app.app_context():
        raw = SessionManager().create_session("  Ada@Lovelace.dev  ")
        rows = UserSession.query.all()
        assert len(rows) == 1
        row = rows[0]
        assert raw != row.token_hash
        assert row.token_hash == hashlib.sha256(raw.encode()).hexdigest()
        assert len(row.token_hash) == 64
        assert row.email == "ada@lovelace.dev"
        assert row.expires_at - row.created_at == timedelta(days=SESSION_TTL_DAYS)
        assert row.created_at <= _utcnow()


def test_get_session_accepts_valid_token_and_rejects_unknown_or_empty():
    app = _app()
    with app.app_context():
        manager = SessionManager()
        raw = manager.create_session("ada@x.dev")
        row = manager.get_session(raw)
        assert row is not None
        assert row.email == "ada@x.dev"
        assert manager.get_session("not-a-token") is None
        assert manager.get_session("") is None
        assert manager.get_session(None) is None


def test_get_session_rejects_and_deletes_expired_row():
    app = _app()
    with app.app_context():
        manager = SessionManager()
        raw = manager.create_session("ada@x.dev")
        row = UserSession.query.first()
        row.expires_at = _utcnow() - timedelta(seconds=1)
        db.session.commit()

        assert manager.get_session(raw) is None
        assert UserSession.query.count() == 0


def test_delete_session_is_idempotent():
    app = _app()
    with app.app_context():
        manager = SessionManager()
        raw = manager.create_session("ada@x.dev")
        assert manager.delete_session(raw) is True
        assert manager.delete_session(raw) is False
        assert UserSession.query.count() == 0


def test_delete_sessions_for_email_is_case_insensitive_and_scoped():
    app = _app()
    with app.app_context():
        manager = SessionManager()
        manager.create_session("ada@x.dev")
        manager.create_session("ADA@X.DEV")
        manager.create_session("bob@x.dev")

        removed = manager.delete_sessions_for_email("Ada@X.dev")

        assert removed == 2
        remaining = UserSession.query.all()
        assert [r.email for r in remaining] == ["bob@x.dev"]
