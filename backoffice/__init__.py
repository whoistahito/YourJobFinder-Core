"""Password-gated backoffice blueprint (Phase 1: test emails)."""
from flask import Blueprint

backoffice_bp = Blueprint(
    "backoffice",
    __name__,
    url_prefix="/backoffice",
    template_folder="templates",
)


def create_backoffice_blueprint() -> Blueprint:
    return backoffice_bp


from . import routes  # noqa: E402,F401  (registers routes on the blueprint)
