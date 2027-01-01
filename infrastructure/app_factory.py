"""Application factory — builds the Flask app with DB + routes.

Split out of `app.py` so tests can spin up Flask against an in-memory sqlite.
`app.py` just calls `create_app()` with the prod DB URI (reached via the
autossh sidecar in prod).
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
from typing import Optional
from datetime import datetime, timedelta, timezone

from flask import Flask, request, jsonify, redirect
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

# Register ORM models with SQLAlchemy metadata BEFORE pulling in `db` instance.
# (Plain `import db.models` would otherwise shadow `extension.db` below.)
import db.models  # noqa: F401
import infrastructure.job_match_repository  # noqa: F401
from backoffice import create_backoffice_blueprint
from db.database_service import (
    UserManager,
    SessionManager,
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE,
)
from extension import db, migrate
from domain.job_match_repository import JobMatchRepository
from infrastructure.job_match_repository import SqlAlchemyJobMatchRepository
from application.list_user_matches import ListUserMatches
from notifications import send_welcome_email
from email_manager import send_email
from credential import BackofficeCredential, CloudflareCredential
from html_render import get_login_message, get_signup_nudge_message

_BACKOFFICE_CSP = (
    "default-src 'none'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src https://fonts.gstatic.com; "
    "img-src 'self' data:; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)
_BACKOFFICE_SECRET_ITERATIONS = 600_000
_BACKOFFICE_SECRET_SALT = b"yourjobfinder-backoffice-session-v1"


def _resolve_backoffice_password(explicit: Optional[str]) -> str:
    raw = explicit if explicit is not None else BackofficeCredential.get_password()
    if raw is None:
        return ""
    return str(raw).strip()


def _resolve_backoffice_secret(explicit: Optional[str], password: str) -> str:
    raw = explicit if explicit is not None else BackofficeCredential.get_secret()
    if raw is not None and str(raw).strip():
        return str(raw)
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        _BACKOFFICE_SECRET_SALT,
        _BACKOFFICE_SECRET_ITERATIONS,
    ).hex()


def _resolve_cookie_secure(explicit: Optional[bool]) -> bool:
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("backoffice_cookie_secure")
    if raw is None or not raw.strip():
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


_DEFAULT_FRONTEND_ORIGINS = (
    "https://yourjobfinder.website",
    "https://www.yourjobfinder.website",
)
_DEFAULT_FRONTEND_BASE = "https://yourjobfinder.website"


def _resolve_user_cookie_secure(explicit: Optional[bool]) -> bool:
    if explicit is not None:
        return bool(explicit)
    raw = os.environ.get("user_cookie_secure")
    if raw is None or not raw.strip():
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _normalize_origins(values) -> list[str]:
    origins = []
    for value in values:
        cleaned = str(value or "").strip().rstrip("/")
        if cleaned:
            origins.append(cleaned)
    return origins


def _resolve_frontend_origins(explicit: Optional[list[str]]) -> list[str]:
    if explicit is not None:
        return _normalize_origins(explicit)
    raw = os.environ.get("FRONTEND_ORIGINS")
    if raw is not None and raw.strip():
        return _normalize_origins(raw.split(","))
    return list(_DEFAULT_FRONTEND_ORIGINS)


def _resolve_frontend_base(explicit: Optional[str]) -> str:
    raw = explicit
    if raw is None or not str(raw).strip():
        env = os.environ.get("FRONTEND_BASE_URL")
        raw = env if env is not None and env.strip() else _DEFAULT_FRONTEND_BASE
    return str(raw).strip().rstrip("/")


def create_app(
    db_uri: Optional[str] = None,
    job_match_repo: Optional[JobMatchRepository] = None,
    *,
    backoffice_password: Optional[str] = None,
    backoffice_secret: Optional[str] = None,
    backoffice_cookie_secure: Optional[bool] = None,
    user_cookie_secure: Optional[bool] = None,
    frontend_origins: Optional[list[str]] = None,
    frontend_base: Optional[str] = None,
) -> Flask:
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = db_uri or "sqlite:///:memory:"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["USER_COOKIE_SECURE"] = _resolve_user_cookie_secure(user_cookie_secure)
    app.config["FRONTEND_ORIGINS"] = _resolve_frontend_origins(frontend_origins)
    app.config["FRONTEND_BASE"] = _resolve_frontend_base(frontend_base)

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    migrate.init_app(app, db)
    CORS(
        app,
        resources={
            r"/(?!backoffice).*": {
                "origins": app.config["FRONTEND_ORIGINS"],
                "supports_credentials": True,
            }
        },
    )

    password = _resolve_backoffice_password(backoffice_password)
    app.config["BACKOFFICE_ENABLED"] = bool(password)
    app.config["BACKOFFICE_PASSWORD"] = password
    if password:
        app.config["SECRET_KEY"] = _resolve_backoffice_secret(backoffice_secret, password)
        app.config["SESSION_COOKIE_NAME"] = "yjf_backoffice_session"
        app.config["SESSION_COOKIE_HTTPONLY"] = True
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
        app.config["SESSION_COOKIE_PATH"] = "/backoffice"
        app.config["SESSION_COOKIE_SECURE"] = _resolve_cookie_secure(backoffice_cookie_secure)
        app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)
        app.config["SESSION_REFRESH_EACH_REQUEST"] = False

    app.register_blueprint(create_backoffice_blueprint())

    @app.before_request
    def _guard_write_origin():
        if (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and not request.path.startswith("/backoffice")
        ):
            origin = request.headers.get("Origin")
            if origin is not None and origin not in app.config["FRONTEND_ORIGINS"]:
                return jsonify({"message": "Forbidden origin"}), 403
        return None

    @app.after_request
    def _add_backoffice_headers(response):
        if request.path.startswith("/backoffice"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Frame-Options"] = "DENY"
            # same-origin (not no-referrer): Chromium turns form POST Origin
            # into "null" under no-referrer, which trips is_same_origin. This
            # still sends no referrer to other origins.
            response.headers["Referrer-Policy"] = "same-origin"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Content-Security-Policy"] = _BACKOFFICE_CSP
        return response

    user_manager = UserManager()
    repo = job_match_repo if job_match_repo is not None else SqlAlchemyJobMatchRepository(db)

    _register_routes(app, user_manager, repo)
    return app


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_LOGIN_WINDOW_S = 900
_LOGIN_LIMIT = 3
_RESEND_WINDOW_S = 900
_RESEND_LIMIT = 3

# in-memory only (resets per worker restart) — enough to stop link spam
_login_hits: dict[str, list[float]] = {}
_resend_hits: dict[str, list[float]] = {}

_JOB_TYPES = {"full-time", "part-time", "working-student", "internship"}
_MATCH_STATUSES = {"new", "saved", "archived"}


def _mail_ok(email: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _login_hits.get(email, []) if now - t < _LOGIN_WINDOW_S]
    if len(hits) >= _LOGIN_LIMIT:
        _login_hits[email] = hits
        return False
    hits.append(now)
    _login_hits[email] = hits
    return True


def _resend_ok(user_id: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _resend_hits.get(user_id, []) if now - t < _RESEND_WINDOW_S]
    if len(hits) >= _RESEND_LIMIT:
        _resend_hits[user_id] = hits
        return False
    hits.append(now)
    _resend_hits[user_id] = hits
    return True


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _iso(value):
    return value.isoformat() if value else None


def _serialize_match(m):
    return {
        "id": m.id,
        "title": m.title,
        "company": m.company,
        "location": m.location,
        "job_url": m.job_url,
        "date_posted": m.date_posted,
        "score": m.score,
        "created_at": _iso(m.created_at),
        "status": m.status,
    }


def _serialize_profile(user):
    return {
        "user_id": user.id,
        "email": user.email,
        "position": user.position,
        "location": user.location,
        "job_type": user.job_type,
        "country_code": user.country_code or None,
        "skills": [s.skill for s in user.skills],
        "experiences": [e.experience for e in user.experiences],
        "educations": [e.education for e in user.educations],
        "is_confirmed": bool(user.is_confirmed),
        "is_active": bool(user.is_active),
        "digest_paused": bool(user.digest_paused),
        "created_at": _iso(user.created_at),
    }


def _serialize_account_profile(user):
    return {
        "user_id": user.id,
        "position": user.position,
        "location": user.location,
        "job_type": user.job_type,
        "is_confirmed": bool(user.is_confirmed),
        "is_active": bool(user.is_active),
        "digest_paused": bool(user.digest_paused),
        "created_at": _iso(user.created_at),
    }


def _validate_text_list(data, field, errors, *, empty_msg, max_msg, type_msg, max_items):
    if field not in data:
        return None
    value = data[field]
    if not isinstance(value, list):
        errors[field] = type_msg
        return None
    cleaned = []
    for item in value:
        if not isinstance(item, str):
            errors[field] = type_msg
            return None
        if _has_control_chars(item):
            errors[field] = "Invalid characters"
            return None
        stripped = item.strip()
        if stripped:
            cleaned.append(stripped)
    if not cleaned:
        errors[field] = empty_msg
        return None
    if len(cleaned) > max_items:
        errors[field] = max_msg
        return None
    return cleaned


def _register_routes(app: Flask, user_manager: UserManager, repo: JobMatchRepository) -> None:
    sessions = SessionManager()
    frontend_base = app.config["FRONTEND_BASE"]

    def _set_session_cookie(response, raw_token):
        response.set_cookie(
            SESSION_COOKIE_NAME,
            raw_token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=app.config["USER_COOKIE_SECURE"],
            samesite="Lax",
            path="/",
        )
        return response

    def _clear_session_cookie(response):
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            path="/",
            secure=app.config["USER_COOKIE_SECURE"],
            httponly=True,
            samesite="Lax",
        )
        return response

    def _require_session():
        raw = request.cookies.get(SESSION_COOKIE_NAME)
        if not raw:
            return None, (jsonify({"message": "Authentication required"}), 401)
        session = sessions.get_session(raw)
        if session is None:
            return None, (jsonify({"message": "Authentication required"}), 401)
        return session, None

    def _require_profile(user_id: str):
        session, error = _require_session()
        if error is not None:
            return None, error
        user = user_manager.get_user(user_id)
        if user is None or (user.email or "").strip().lower() != session.email:
            return None, (jsonify({"message": "Unknown user"}), 404)
        return user, None

    def _send_welcome_quietly(user, email):
        try:
            send_welcome_email(user)
        except Exception as exc:
            app.logger.exception(f"welcome email failed for {email}: {exc}")

    @app.route("/user", methods=["POST"])
    def add_user():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"message": "Invalid request"}), 400
        email = data.get("email")
        position = data.get("position")
        location = data.get("location")
        job_type = data.get("jobType")
        country_code = data.get("countryCode")
        skills = data.get("skills")
        experience = data.get("experience")
        education = data.get("education")
        if email is None or position is None or location is None or job_type is None:
            return jsonify({"message": "Invalid request"}), 400
        try:
            user = user_manager.add_user(
                email, position, location, job_type, country_code,
                skills, experience, education,
            )
            if user is not None:
                # Event-driven: send the confirmation email now instead of polling.
                # Don't fail the signup if SMTP hiccups — the user row is committed.
                _send_welcome_quietly(user, email)
            return jsonify({"message": "User added successfully!"}), 201
        except Exception:
            app.logger.exception("add_user failed")
            db.session.rollback()
            return jsonify({"message": "Could not create the user. Try again."}), 500

    @app.route("/user", methods=["DELETE"])
    def delete_user():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"message": "Invalid request"}), 400
        if "user_id" in data:
            target_id = data.get("user_id")
            if not isinstance(target_id, str) or not target_id.strip():
                return jsonify({"message": "Invalid request"}), 400
        else:
            email = data.get("email")
            position = data.get("position")
            location = data.get("location")
            if not (
                isinstance(email, str)
                and isinstance(position, str)
                and isinstance(location, str)
            ):
                return jsonify({"message": "Invalid request"}), 400

        try:
            if "user_id" in data:
                user = user_manager.get_user(data["user_id"])
            else:
                user = user_manager.resolve_profile(email, position, location)
            if user is not None:
                account_email = user.email
                user_id = user.id
                repo.delete_for_user(user_id)
                user_manager.delete_profile(user_id)
                if not user_manager.find_users_by_email(account_email):
                    sessions.delete_sessions_for_email(account_email)
        except Exception:
            app.logger.exception("unsubscribe failed")
            db.session.rollback()
            return jsonify({"message": "Could not complete the request. Try again."}), 500
        return jsonify({"message": "Unsubscribed."}), 200

    @app.route("/confirm/<token>", methods=["GET"])
    def confirm_email(token):
        user = user_manager.confirm_user(token)
        if user:
            raw = sessions.create_session(user.email)
            response = redirect(f"{frontend_base}/confirm-email/success?uid={user.id}")
            return _set_session_cookie(response, raw)
        return redirect(f"{frontend_base}/confirm-email/error")

    @app.route("/", methods=["GET"])
    def index():
        return redirect(frontend_base)

    @app.route("/login", methods=["POST"])
    def request_login_link():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        email = str(data.get("email") or "").strip().lower()
        if not _EMAIL_RE.match(email):
            return jsonify({"message": "Enter a valid email address."}), 400
        if not _mail_ok(email):
            return jsonify({"message": "Too many attempts. Try again later."}), 429

        users = user_manager.find_users_by_email(email)
        sender = CloudflareCredential.get_welcome_from()
        try:
            if not users:
                # Same 200 for known and unknown emails: no enumeration signal.
                send_email(
                    get_signup_nudge_message(),
                    "Start scanning for your job matches",
                    email,
                    sender=sender,
                )
            elif confirmed := next((u for u in users if u.is_confirmed), None):
                token = secrets.token_urlsafe(32)
                expires = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=30)
                user_manager.set_login_token(confirmed.id, token, expires)
                send_email(
                    get_login_message(f"https://api.yourjobfinder.website/auth/{token}"),
                    "Your sign-in link for Your Job Finder",
                    email,
                    sender=sender,
                )
            else:
                # Registered but never confirmed: resend the confirmation.
                send_welcome_email(users[0])
        except Exception as exc:
            app.logger.exception(f"login email failed for {email}: {exc}")
            return jsonify({"message": "Could not send the email. Please try again shortly."}), 500

        return jsonify({
            "message": "If that email has an account, we sent a sign-in or confirmation link. Check your inbox."
        }), 200

    @app.route("/auth/<token>", methods=["GET"])
    def login_via_token(token):
        user = user_manager.consume_login_token(token)
        if user:
            raw = sessions.create_session(user.email)
            response = redirect(f"{frontend_base}/dashboard/{user.id}")
            return _set_session_cookie(response, raw)
        return redirect(f"{frontend_base}/login?state=expired")

    @app.route("/auth/logout", methods=["POST"])
    def logout():
        raw = request.cookies.get(SESSION_COOKIE_NAME)
        if raw:
            try:
                sessions.delete_session(raw)
            except Exception:
                app.logger.exception("logout failed")
                db.session.rollback()
        response = jsonify({"message": "Signed out."})
        return _clear_session_cookie(response)

    @app.route("/users/_health/matches", methods=["GET"])
    def health_matches():
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        since = None if request.args.get("older") in ("1", "true") else now - timedelta(days=30)
        matches = ListUserMatches(repo).execute("_health", since)
        user = user_manager.get_user("_health")
        return jsonify({
            "user_id": "_health",
            "email": user.email if user else None,
            "matches": [_serialize_match(m) for m in matches],
        })

    @app.route("/account", methods=["GET"])
    def get_account():
        session, error = _require_session()
        if error is not None:
            return error
        profiles = user_manager.get_account_profiles(session.email)
        return jsonify({
            "email": profiles[0].email if profiles else session.email,
            "profiles": [_serialize_account_profile(u) for u in profiles],
        })

    @app.route("/users/<user_id>/profile", methods=["GET"])
    def get_user_profile(user_id: str):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        return jsonify(_serialize_profile(user))

    @app.route("/users/<user_id>/profile", methods=["PATCH"])
    def update_user_profile(user_id: str):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"message": "Invalid request"}), 400

        errors = {}
        new_position = user.position
        new_location = user.location
        new_job_type = user.job_type
        new_country_code = user.country_code or None
        country_code_provided = "country_code" in data

        if "email" in data:
            errors["email"] = "Email cannot be changed"

        if "position" in data:
            value = data["position"]
            if value is None:
                errors["position"] = "Role is required"
            elif not isinstance(value, str):
                errors["position"] = "Role must be text"
            elif _has_control_chars(value):
                errors["position"] = "Invalid characters"
            else:
                stripped = value.strip()
                if not stripped:
                    errors["position"] = "Role is required"
                elif len(stripped) < 2:
                    errors["position"] = "Role must be at least 2 characters"
                elif len(stripped) > 100:
                    errors["position"] = "Role must be less than 100 characters"
                else:
                    new_position = stripped

        if "job_type" in data:
            value = data["job_type"]
            if not isinstance(value, str) or _has_control_chars(value):
                errors["job_type"] = "Select a job type"
            else:
                stripped = value.strip()
                if stripped not in _JOB_TYPES:
                    errors["job_type"] = "Select a job type"
                else:
                    new_job_type = stripped

        if "location" in data:
            value = data["location"]
            if value is None:
                errors["location"] = "Location is required"
            elif not isinstance(value, str):
                errors["location"] = "Location must be text"
            elif _has_control_chars(value):
                errors["location"] = "Invalid characters"
            else:
                stripped = value.strip()
                if not stripped:
                    errors["location"] = "Location is required"
                elif len(stripped) < 2:
                    errors["location"] = "Location must be at least 2 characters"
                elif len(stripped) > 100:
                    errors["location"] = "Location must be less than 100 characters"
                else:
                    new_location = stripped

        if country_code_provided:
            value = data["country_code"]
            if value is None:
                new_country_code = None
            elif not isinstance(value, str) or _has_control_chars(value):
                errors["country_code"] = "Country code is invalid"
            else:
                stripped = value.strip()
                if not stripped:
                    new_country_code = None
                elif len(stripped) > 10:
                    errors["country_code"] = "Country code is invalid"
                else:
                    new_country_code = stripped

        new_skills = _validate_text_list(
            data, "skills", errors,
            empty_msg="Add at least one skill",
            max_msg="Maximum 10 skills",
            type_msg="Skills must be a list of text values",
            max_items=10,
        )
        new_experiences = _validate_text_list(
            data, "experiences", errors,
            empty_msg="Add at least one experience entry",
            max_msg="Add up to 3 entries",
            type_msg="Experience must be a list of text values",
            max_items=3,
        )
        new_educations = _validate_text_list(
            data, "educations", errors,
            empty_msg="Add at least one education entry",
            max_msg="Add up to 3 entries",
            type_msg="Education must be a list of text values",
            max_items=3,
        )

        if errors:
            return jsonify({
                "message": "Check the highlighted fields and try again.",
                "errors": errors,
            }), 400

        if new_location != user.location and not country_code_provided:
            new_country_code = None

        if user_manager.profile_collision_exists(
            user.email, new_position, new_location, exclude_user_id=user.id
        ):
            return jsonify({
                "message": "A search profile for this role and location already exists. Change the role or location to save."
            }), 409

        try:
            updated = user_manager.update_profile(
                user.id,
                position=new_position,
                location=new_location,
                job_type=new_job_type,
                country_code=new_country_code,
                skills=new_skills,
                experiences=new_experiences,
                educations=new_educations,
            )
        except Exception:
            app.logger.exception("update_profile failed")
            db.session.rollback()
            return jsonify({"message": "Could not save the profile. Try again."}), 500
        return jsonify(_serialize_profile(updated)), 200

    @app.route("/users/<user_id>/matches", methods=["GET"])
    def list_user_matches(user_id: str):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        # Default window: last 30 days; ?older=1 returns the full history.
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        since = None if request.args.get("older") in ("1", "true") else now - timedelta(days=30)
        matches = ListUserMatches(repo).execute(user_id, since)
        return jsonify({
            "user_id": user_id,
            "email": user.email,
            "matches": [_serialize_match(m) for m in matches],
        })

    @app.route("/users/<user_id>/matches/<int:match_id>", methods=["PATCH"])
    def update_match(user_id: str, match_id: int):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        data = request.get_json(silent=True)
        status = data.get("status") if isinstance(data, dict) else None
        if not isinstance(status, str) or status not in _MATCH_STATUSES:
            return jsonify({
                "message": "Invalid status",
                "errors": {"status": "Status must be new, saved, or archived"},
            }), 400
        updated = repo.update_status(user_id, match_id, status)
        if updated is None:
            return jsonify({"message": "Unknown match"}), 404
        return jsonify({"match": _serialize_match(updated)}), 200

    @app.route("/users/<user_id>/settings", methods=["PATCH"])
    def update_settings(user_id: str):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        data = request.get_json(silent=True)
        paused = data.get("digest_paused") if isinstance(data, dict) else None
        if type(paused) is not bool:
            return jsonify({
                "message": "Invalid request",
                "errors": {"digest_paused": "Must be true or false"},
            }), 400
        updated = user_manager.set_digest_paused(user_id, paused)
        return jsonify({
            "user_id": updated.id,
            "email": updated.email,
            "is_confirmed": bool(updated.is_confirmed),
            "is_active": bool(updated.is_active),
            "digest_paused": bool(updated.digest_paused),
        }), 200

    @app.route("/users/<user_id>/resend-confirmation", methods=["POST"])
    def resend_confirmation(user_id: str):
        user, error = _require_profile(user_id)
        if error is not None:
            return error
        if user.is_confirmed:
            return jsonify({"message": "This email is already confirmed."}), 409
        if not _resend_ok(user.id):
            return jsonify({"message": "Too many requests. Try again in a few minutes."}), 429
        try:
            send_welcome_email(user, raise_on_error=True)
        except Exception:
            app.logger.exception("resend confirmation failed")
            return jsonify({
                "message": "Could not send the confirmation email. Try again."
            }), 500
        return jsonify({"message": "Confirmation email sent. Check your inbox."}), 200
