import pytest

from backoffice import service as backoffice_service
from extension import db
from infrastructure.app_factory import create_app
from tests.backoffice.utils import HttpsClient, TEST_PASSWORD, TEST_SECRET

_ENV_VARS = (
    "backoffice_password",
    "backoffice_secret",
    "BACKOFFICE_PASSWORD",
    "BACKOFFICE_SECRET",
    "backoffice_cookie_secure",
    "user_cookie_secure",
    "FRONTEND_ORIGINS",
    "FRONTEND_BASE_URL",
)


@pytest.fixture(autouse=True)
def _clean_backoffice_env(monkeypatch):
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    backoffice_service.reset_cooldown()
    yield
    backoffice_service.reset_cooldown()


def build_app(db_uri="sqlite:///:memory:", create_tables=True, **kwargs):
    kwargs.setdefault("backoffice_password", TEST_PASSWORD)
    kwargs.setdefault("backoffice_secret", TEST_SECRET)
    app = create_app(db_uri=db_uri, **kwargs)
    if create_tables:
        with app.app_context():
            db.create_all()
    return app


@pytest.fixture
def make_app(_clean_backoffice_env):
    def _make(**kwargs):
        create_tables = kwargs.pop("create_tables", True)
        return build_app(create_tables=create_tables, **kwargs)

    return _make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return HttpsClient(app)


@pytest.fixture
def authed_client(app, client):
    from tests.backoffice.utils import do_login

    response = do_login(client)
    assert response.status_code == 303, response.status_code
    return client
