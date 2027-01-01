"""Migration test for users.is_active upgrade backfill/default and downgrade.

The full migration chain from base is not SQLite-compatible (pre-existing
c3d4e5f6g7h8), so this builds the current schema, simulates the pre-migration
users table, stamps j0k1l2m3n4o5, and upgrades to head.
"""
from pathlib import Path

from flask_migrate import downgrade, stamp, upgrade
from sqlalchemy import text

from extension import db
from infrastructure.app_factory import create_app

MIGRATIONS_DIR = str(Path(__file__).resolve().parents[2] / "migrations")
LEGACY_ID = "legacy-user-1"


def test_upgrade_backfills_default_and_downgrade_preserves_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    app = create_app(db_uri=f"sqlite:///{db_path}")

    with app.app_context():
        db.create_all()
        db.session.execute(text("ALTER TABLE users DROP COLUMN is_active"))
        db.session.execute(text("ALTER TABLE users DROP COLUMN digest_paused"))
        db.session.execute(text("""
            INSERT INTO users (
                id, email, position, location, job_type, country_code,
                created_at, is_new, is_confirmed, confirmation_token,
                login_token, login_token_expires_at
            ) VALUES (
                :id, 'legacy@example.com', 'Backend', 'Berlin', 'full-time', 'DE',
                '2026-01-01 00:00:00', 0, 1, NULL, NULL, NULL
            )
        """), {"id": LEGACY_ID})
        db.session.execute(
            text("INSERT INTO skills (user_id, skill) VALUES (:id, 'Python')"),
            {"id": LEGACY_ID},
        )
        db.session.execute(
            text("INSERT INTO experiences (user_id, experience) VALUES (:id, '5y')"),
            {"id": LEGACY_ID},
        )
        db.session.execute(
            text("INSERT INTO educations (user_id, education) VALUES (:id, 'BSc')"),
            {"id": LEGACY_ID},
        )
        db.session.commit()
        db.session.remove()

        stamp(directory=MIGRATIONS_DIR, revision="j0k1l2m3n4o5")
        # Pinned to the is_active revision: create_all() already has newer schema.
        upgrade(directory=MIGRATIONS_DIR, revision="k1l2m3n4o5p6")

        assert db.session.execute(
            text("SELECT is_active FROM users WHERE id = :id"), {"id": LEGACY_ID}
        ).scalar_one() in (1, True)

        columns = {row[1]: row for row in db.session.execute(text("PRAGMA table_info(users)"))}
        default_value = columns["is_active"][4]
        assert default_value is not None
        assert str(default_value).lower() in ("1", "true")

        db.session.execute(text("""
            INSERT INTO users (
                id, email, position, location, job_type, created_at, is_new, is_confirmed
            ) VALUES (
                'new-user', 'new@example.com', 'Dev', 'Paris', 'full-time',
                '2026-01-02 00:00:00', 1, 0
            )
        """))
        db.session.commit()

        assert db.session.execute(
            text("SELECT is_active FROM users WHERE id = 'new-user'")
        ).scalar_one() in (1, True)
        assert db.session.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": LEGACY_ID}
        ).scalar_one() == "legacy@example.com"
        assert db.session.execute(
            text("SELECT count(*) FROM users")
        ).scalar_one() == 2
        for table in ("skills", "experiences", "educations"):
            assert db.session.execute(
                text(f"SELECT count(*) FROM {table} WHERE user_id = :id"),
                {"id": LEGACY_ID},
            ).scalar_one() == 1
        db.session.remove()

        downgrade(directory=MIGRATIONS_DIR, revision="j0k1l2m3n4o5")

        columns_after = {
            row[1] for row in db.session.execute(text("PRAGMA table_info(users)"))
        }
        assert "is_active" not in columns_after
        assert db.session.execute(text("SELECT count(*) FROM users")).scalar_one() == 2
        assert db.session.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": LEGACY_ID}
        ).scalar_one() == "legacy@example.com"
        for table in ("skills", "experiences", "educations"):
            assert db.session.execute(
                text(f"SELECT count(*) FROM {table} WHERE user_id = :id"),
                {"id": LEGACY_ID},
            ).scalar_one() == 1
        assert db.session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "j0k1l2m3n4o5"
