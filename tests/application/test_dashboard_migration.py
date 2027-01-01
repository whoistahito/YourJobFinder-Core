"""Migration test for the account dashboard schema (digest_paused, sessions,
search profile aliases, match status).

Builds the current schema, strips the new columns/tables to simulate the
pre-migration database, stamps k1l2m3n4o5p6, then upgrades to head and back.
"""
import importlib.util
from pathlib import Path

import pytest
from flask_migrate import downgrade, stamp, upgrade
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from extension import db
from infrastructure.app_factory import create_app

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = str(ROOT / "migrations")
MIGRATION_FILE = (
    ROOT / "migrations" / "versions"
    / "l2m3n4o5p6q7_add_account_dashboard_schema.py"
)
LEGACY_ID = "legacy-user-1"
LEGACY_MATCH_ID = 7


def _load_migration():
    spec = importlib.util.spec_from_file_location("dashboard_migration", MIGRATION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _table_names():
    return {
        row[0] for row in db.session.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        )
    }


def _index_names(table):
    return {
        row[1] for row in db.session.execute(text(f"PRAGMA index_list('{table}')"))
    }


def test_migration_metadata_and_revision_chain():
    module = _load_migration()
    assert module.revision == "l2m3n4o5p6q7"
    assert module.down_revision == "k1l2m3n4o5p6"


def test_upgrade_adds_defaults_and_tables_and_downgrade_reverses(tmp_path):
    db_path = tmp_path / "pre_dashboard.db"
    app = create_app(db_uri=f"sqlite:///{db_path}")

    with app.app_context():
        db.create_all()
        db.session.execute(text("DROP TABLE search_profile_aliases"))
        db.session.execute(text("DROP TABLE user_sessions"))
        db.session.execute(text("ALTER TABLE users DROP COLUMN digest_paused"))
        db.session.execute(text("ALTER TABLE job_matches DROP COLUMN status"))
        db.session.execute(text("""
            INSERT INTO users (
                id, email, position, location, job_type, country_code,
                created_at, is_new, is_confirmed, is_active, confirmation_token,
                login_token, login_token_expires_at
            ) VALUES (
                :id, 'legacy@example.com', 'Backend', 'Berlin', 'full-time', 'DE',
                '2026-01-01 00:00:00', 0, 1, 1, NULL, NULL, NULL
            )
        """), {"id": LEGACY_ID})
        db.session.execute(text("""
            INSERT INTO job_matches (
                id, user_id, title, company, location, job_url,
                date_posted, score, created_at
            ) VALUES (
                :mid, :id, 'Backend Engineer', 'Acme', 'Berlin',
                'https://example.com/job/1', '2026-01-01', 80,
                '2026-01-02 00:00:00'
            )
        """), {"mid": LEGACY_MATCH_ID, "id": LEGACY_ID})
        db.session.commit()
        db.session.remove()

        stamp(directory=MIGRATIONS_DIR, revision="k1l2m3n4o5p6")
        upgrade(directory=MIGRATIONS_DIR, revision="head")

        assert db.session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "l2m3n4o5p6q7"
        assert db.session.execute(
            text("SELECT digest_paused FROM users WHERE id = :id"), {"id": LEGACY_ID}
        ).scalar_one() in (0, False)
        assert db.session.execute(
            text("SELECT status FROM job_matches WHERE id = :mid"),
            {"mid": LEGACY_MATCH_ID},
        ).scalar_one() == "new"

        tables = _table_names()
        assert {"user_sessions", "search_profile_aliases"} <= tables
        assert {
            "ix_user_sessions_email", "ix_user_sessions_expires_at",
        } <= _index_names("user_sessions")
        assert "ix_search_profile_aliases_user_id" in _index_names(
            "search_profile_aliases"
        )

        # New rows pick up the server defaults.
        db.session.execute(text("""
            INSERT INTO users (
                id, email, position, location, job_type, created_at,
                is_new, is_confirmed, is_active
            ) VALUES (
                'new-user', 'new@example.com', 'Dev', 'Paris', 'full-time',
                '2026-01-03 00:00:00', 1, 0, 1
            )
        """))
        db.session.execute(text("""
            INSERT INTO job_matches (
                id, user_id, title, company, location, job_url, created_at
            ) VALUES (
                8, 'new-user', 'Dev', 'Acme', 'Paris', 'https://example.com/job/2',
                '2026-01-04 00:00:00'
            )
        """))
        db.session.commit()
        assert db.session.execute(
            text("SELECT digest_paused FROM users WHERE id = 'new-user'")
        ).scalar_one() in (0, False)
        assert db.session.execute(
            text("SELECT status FROM job_matches WHERE id = 8")
        ).scalar_one() == "new"

        # Alias unique constraint is enforced.
        db.session.execute(text("""
            INSERT INTO search_profile_aliases
                (user_id, email, position, location, created_at)
            VALUES
                (:id, 'legacy@example.com', 'Backend', 'Berlin', '2026-01-01 00:00:00')
        """), {"id": LEGACY_ID})
        db.session.commit()
        with pytest.raises(IntegrityError):
            db.session.execute(text("""
                INSERT INTO search_profile_aliases
                    (user_id, email, position, location, created_at)
                VALUES
                    (:id, 'legacy@example.com', 'Backend', 'Berlin', '2026-01-02 00:00:00')
            """), {"id": LEGACY_ID})
            db.session.commit()
        db.session.rollback()
        db.session.remove()

        downgrade(directory=MIGRATIONS_DIR, revision="k1l2m3n4o5p6")

        assert db.session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "k1l2m3n4o5p6"
        user_columns = {
            row[1] for row in db.session.execute(text("PRAGMA table_info(users)"))
        }
        match_columns = {
            row[1] for row in db.session.execute(text("PRAGMA table_info(job_matches)"))
        }
        assert "digest_paused" not in user_columns
        assert "status" not in match_columns
        tables_after = _table_names()
        assert "user_sessions" not in tables_after
        assert "search_profile_aliases" not in tables_after
        assert db.session.execute(
            text("SELECT count(*) FROM users")
        ).scalar_one() == 2
        assert db.session.execute(
            text("SELECT count(*) FROM job_matches")
        ).scalar_one() == 2
        assert db.session.execute(
            text("SELECT email FROM users WHERE id = :id"), {"id": LEGACY_ID}
        ).scalar_one() == "legacy@example.com"
        assert db.session.execute(
            text("SELECT title FROM job_matches WHERE id = :mid"),
            {"mid": LEGACY_MATCH_ID},
        ).scalar_one() == "Backend Engineer"
