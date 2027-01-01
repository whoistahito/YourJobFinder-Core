"""Backoffice gate, auth and test-email routes."""
from __future__ import annotations

import time

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from logger_utils import create_logger

from . import backoffice_bp
from . import service

logger = create_logger("backoffice")

_LOGIN_FAILURE_SLEEP_SECONDS = 0.5


def _is_authed() -> bool:
    return session.get(service.AUTH_SESSION_KEY) is True


def _render_login(error=None, status=200):
    token = service.ensure_csrf_token(session)
    return (
        render_template(
            "backoffice/login.html",
            authed=False,
            csrf_token=token,
            error=error,
        ),
        status,
    )


@backoffice_bp.before_request
def _guard():
    if not current_app.config.get("BACKOFFICE_ENABLED"):
        abort(404)
    if request.endpoint == "backoffice.login":
        if _is_authed() and request.method == "GET":
            return redirect(url_for("backoffice.emails"))
        return None
    if not _is_authed():
        return redirect(url_for("backoffice.login"))
    return None


@backoffice_bp.route("/", methods=["GET"], strict_slashes=False)
def index():
    if _is_authed():
        return redirect(url_for("backoffice.emails"))
    return redirect(url_for("backoffice.login"))


@backoffice_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return _render_login()

    if not service.validate_csrf(session, request.form.get("csrf_token")):
        abort(400)
    if not service.is_same_origin(request):
        abort(400)

    provided = request.form.get("password", "")
    expected = current_app.config.get("BACKOFFICE_PASSWORD", "")
    if not service.check_password(provided, expected):
        logger.warning("Backoffice login failed")
        time.sleep(_LOGIN_FAILURE_SLEEP_SECONDS)
        return _render_login(error="Incorrect password.", status=401)

    session.clear()
    session.permanent = True
    session[service.AUTH_SESSION_KEY] = True
    service.ensure_csrf_token(session)
    return redirect(url_for("backoffice.emails"), code=303)


@backoffice_bp.route("/logout", methods=["POST"])
def logout():
    if not service.validate_csrf(session, request.form.get("csrf_token")):
        abort(400)
    if not service.is_same_origin(request):
        abort(400)
    session.clear()
    return redirect(url_for("backoffice.login"), code=303)


@backoffice_bp.route("/emails", methods=["GET"])
def emails():
    token = service.ensure_csrf_token(session)
    return render_template(
        "backoffice/emails.html",
        authed=True,
        csrf_token=token,
        email="",
        selected_template="welcome",
        active_tab="emails",
    )


@backoffice_bp.route("/emails/send", methods=["POST"])
def emails_send():
    if not service.validate_csrf(session, request.form.get("csrf_token")):
        abort(400)
    if not service.is_same_origin(request):
        abort(400)

    recipient = service.normalize_email(request.form.get("email"))
    template = (request.form.get("template") or "").strip()

    if not service.is_valid_email(recipient):
        flash("Enter a valid email address.", "error")
        return redirect(url_for("backoffice.emails"), code=303)
    if template not in service.ALLOWED_TEMPLATES:
        flash("Choose a valid email template.", "error")
        return redirect(url_for("backoffice.emails"), code=303)

    if not service.acquire_send_slot():
        flash("Please wait a moment before sending another test email.", "error")
        return redirect(url_for("backoffice.emails"), code=303)

    try:
        accepted = service.dispatch_test_email(template, recipient)
    except Exception:
        logger.exception(f"Backoffice test email failed for template={template}")
        flash("Could not send the test email. Please try again later.", "error")
        return redirect(url_for("backoffice.emails"), code=303)

    if accepted is False:
        logger.error(f"Backoffice test email was not accepted for template={template}")
        flash("Could not send the test email. Please try again later.", "error")
        return redirect(url_for("backoffice.emails"), code=303)

    flash(
        f"Test email ({template}) accepted for sending to {recipient}.",
        "success",
    )
    return redirect(url_for("backoffice.emails"), code=303)
