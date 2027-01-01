"""Tests for the users.is_active flag and active-aware UserManager helpers."""
from db.database_service import UserManager
from extension import db
from infrastructure.app_factory import create_app


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def test_add_user_defaults_to_active():
    app = _app()
    with app.app_context():
        user = UserManager().add_user("ada@x.dev", "Dev", "Berlin", "full-time")
        assert user.is_active is True
        uid = user.id
    with app.app_context():
        assert UserManager().get_user(uid).is_active is True


def test_get_confirmed_users_keeps_returning_inactive_confirmed_users():
    app = _app()
    with app.app_context():
        um = UserManager()
        active = um.add_user("a@x.dev", "Dev", "Berlin", "full-time")
        inactive = um.add_user("b@x.dev", "Dev", "Berlin", "full-time")
        um.add_user("c@x.dev", "Dev", "Berlin", "full-time")  # unconfirmed
        active.is_confirmed = True
        inactive.is_confirmed = True
        inactive.is_active = False
        db.session.commit()

        ids = {u.id for u in um.get_confirmed_users()}
        assert ids == {active.id, inactive.id}


def test_get_notified_users_returns_only_confirmed_and_active():
    app = _app()
    with app.app_context():
        um = UserManager()
        ok = um.add_user("ok@x.dev", "Dev", "Berlin", "full-time")
        paused = um.add_user("paused@x.dev", "Dev", "Berlin", "full-time")
        pending = um.add_user("pending@x.dev", "Dev", "Berlin", "full-time")
        both = um.add_user("both@x.dev", "Dev", "Berlin", "full-time")
        ok.is_confirmed = True
        paused.is_confirmed = True
        paused.is_active = False
        pending.is_active = True
        both.is_confirmed = False
        both.is_active = False
        db.session.commit()

        ids = {u.id for u in um.get_notified_users()}
        assert ids == {ok.id}


def test_set_user_active_persists_is_idempotent_and_reactivates():
    app = _app()
    with app.app_context():
        um = UserManager()
        user = um.add_user("ada@x.dev", "Dev", "Berlin", "full-time")
        user.is_confirmed = True
        db.session.commit()
        uid = user.id

        notified_ids = lambda: {u.id for u in um.get_notified_users()}
        assert uid in notified_ids()

        paused = um.set_user_active(uid, False)
        assert paused is not None and paused.id == uid and paused.is_active is False
        assert um.get_user(uid).is_active is False
        assert uid not in notified_ids()

        again = um.set_user_active(uid, False)
        assert again is not None and again.id == uid and again.is_active is False
        assert uid not in notified_ids()

        resumed = um.set_user_active(uid, True)
        assert resumed is not None and resumed.id == uid and resumed.is_active is True
        assert um.get_user(uid).is_active is True
        assert uid in notified_ids()

        assert um.set_user_active("missing-id", False) is None
