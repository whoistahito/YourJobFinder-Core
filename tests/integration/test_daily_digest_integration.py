"""End-to-end integration tests for the daily Digest pipeline.

These tests run the real pipeline (real SQLAlchemy app/DB, real scraper
clients, real matcher client, real email composition) against local HTTP
servers that stand in for the Google scraper, the Cloudflare Browser
Rendering API, and the job-matching API. Only the Cloudflare email SDK client
is replaced with an in-memory recorder so sent Digests can be inspected.

They verify the architectural guarantees that keep the daily Coolify task
healthy as profiles grow:
  - Google pacing is learned once per unique search, while matching/emailing
    for earlier profiles overlaps with later searches.
  - Identical search profiles share one scrape.
  - Per-profile failures fail open and do not block other profiles.
  - Matcher concurrency is bounded globally across profiles.
  - Already-sent jobs are skipped before matching on the next run.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

import email_manager
import notifications
import scrapers.google_scraper_service as google_scraper_service
from db.database_service import UserManager
from db.models import SentEmail
from extension import db
from infrastructure.app_factory import create_app
from infrastructure.job_match_repository import OrmMatchedJob

GOOGLE_TOKEN = "google-test-token"
MATCHER_TOKEN = "matcher-test-token"
BROWSER_TOKEN = "browser-test-token"
EMAIL_TOKEN = "email-test-token"
ACCOUNT_ID = "acct-test"
BROWSER_BASE_PATH = f"/client/v4/accounts/{ACCOUNT_ID}/browser-rendering/content"


class FakeEmailCloudflare:
    """In-memory stand-in for the Cloudflare SDK's email_sending.send client."""

    def __init__(self, sent, api_token=None, **kwargs):
        self._sent = sent
        self.api_token = api_token

    @property
    def email_sending(self):
        return self

    def send(self, **kwargs):
        self._sent.append({**kwargs, "api_token": self.api_token})
        return SimpleNamespace(
            delivered=[kwargs["to"]],
            queued=[],
            permanent_bounces=[],
            suppressed_recipients=[],
            message_id="msg-test",
        )


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class StubServer:
    """Local HTTP stub for the three external job-board/matcher APIs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.google_calls = []
        self.linkedin_calls = []
        self.matcher_calls = []
        self.errors = []
        self.matcher_active = 0
        self.matcher_peak = 0
        self.google_handler = None
        self.linkedin_handler = None
        self.matcher_handler = None

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002 - stdlib signature
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    payload = {}
                headers = {k.lower(): v for k, v in self.headers.items()}
                status, body = outer._dispatch(self.path, payload, headers)
                data = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = _ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True
        )
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _dispatch(self, path, payload, headers):
        try:
            if path == "/job-search":
                with self.lock:
                    self.google_calls.append({
                        "at": time.monotonic(),
                        "payload": payload,
                        "authorization": headers.get("authorization"),
                    })
                if self.google_handler is None:
                    return 200, {"jobs": []}
                return self.google_handler(payload, headers)

            if path == BROWSER_BASE_PATH:
                with self.lock:
                    self.linkedin_calls.append({
                        "at": time.monotonic(),
                        "payload": payload,
                        "authorization": headers.get("authorization"),
                    })
                if self.linkedin_handler is None:
                    return 200, {"success": True, "result": ""}
                return self.linkedin_handler(payload, headers)

            if path == "/extract":
                with self.lock:
                    self.matcher_calls.append({
                        "at": time.monotonic(),
                        "payload": payload,
                        "authorization": headers.get("authorization"),
                    })
                    self.matcher_active += 1
                    self.matcher_peak = max(
                        self.matcher_peak, self.matcher_active
                    )
                try:
                    if self.matcher_handler is None:
                        return _matcher_response(payload, 0.9)
                    return self.matcher_handler(payload, headers)
                finally:
                    with self.lock:
                        self.matcher_active -= 1

            return 404, {"error": f"unexpected path {path}"}
        except Exception as exc:  # handler assertions should fail the test
            with self.lock:
                self.errors.append(f"{path}: {exc!r}")
            return 500, {"error": f"stub error: {exc}"}


def _matcher_response(payload, score):
    return 200, {
        "jobRequirements": {"skills": [], "experiences": [], "qualifications": []},
        "userProfile": payload.get(
            "userProfile",
            {"skills": [], "experiences": [], "qualifications": []},
        ),
        "similarityScore": {"score": score},
    }


def _google_job(title, link, description, date_posted="2026-12-01"):
    return {
        "title": title,
        "company": "Acme",
        "location": "Berlin",
        "link": link,
        "datePosted": date_posted,
        "description": description,
    }


def _linkedin_html(cards):
    return "".join(
        f"""
        <div class="base-card">
          <a class="base-card__full-link" href="{link}"></a>
          <span class="base-search-card__title">{title}</span>
          <h4 class="base-search-card__subtitle">{company}</h4>
          <span class="job-search-card__location">Berlin</span>
          <time datetime="2026-12-02"></time>
        </div>
        """
        for title, company, link in cards
    )


def _linkedin_query(url):
    return parse_qs(urlparse(url).query)


@pytest.fixture
def stub_server():
    server = StubServer()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def env(stub_server, monkeypatch):
    monkeypatch.setenv("google_scraper_url", stub_server.url + "/job-search")
    monkeypatch.setenv("google_scraper_token", GOOGLE_TOKEN)
    monkeypatch.setenv("job_matcher_url", stub_server.url + "/extract")
    monkeypatch.setenv("job_matcher_token", MATCHER_TOKEN)
    monkeypatch.setenv("extractor_model", "glm-5.3-flash")
    monkeypatch.setenv("judge_model", "glm-5.3-flash")
    monkeypatch.setenv("cloudflare_account_id", ACCOUNT_ID)
    monkeypatch.setenv("cloudflare_browser_token", BROWSER_TOKEN)
    monkeypatch.setenv(
        "cloudflare_browser_rendering_base_url", stub_server.url + "/client/v4"
    )
    monkeypatch.setenv("cloudflare_email_token", EMAIL_TOKEN)
    monkeypatch.setenv(
        "cloudflare_email_notification_from", "notification@test.example"
    )
    # Keep the real rate limiter logic but compress the 60s spacing for tests.
    monkeypatch.setattr(google_scraper_service, "MIN_CALL_INTERVAL_SECONDS", 0.3)
    monkeypatch.setattr(google_scraper_service, "_last_call_at", None)

    sent = []
    sent_lock = threading.Lock()

    class RecordingCloudflare(FakeEmailCloudflare):
        def __init__(self, *args, **kwargs):
            super().__init__(sent, *args, **kwargs)

        def send(self, **kwargs):
            with sent_lock:
                return super().send(**kwargs)

    monkeypatch.setattr(email_manager, "Cloudflare", RecordingCloudflare)
    return sent


@pytest.fixture
def app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed_profile(
    app,
    email,
    position,
    location,
    *,
    country_code="DE",
    confirmed=True,
    active=True,
    paused=False,
    with_profile=True,
):
    with app.app_context():
        user = UserManager().add_user(
            email,
            position,
            location,
            "full-time",
            country_code,
            skills=["Python"] if with_profile else None,
            experience=["3 years"] if with_profile else None,
            education=["BSc"] if with_profile else None,
        )
        user.is_confirmed = confirmed
        user.is_active = active
        user.digest_paused = paused
        db.session.commit()
        return user.id


def _sent_rows(app):
    with app.app_context():
        return sorted(
            (r.email, r.job_url, r.position, r.location)
            for r in SentEmail.query.all()
        )


def _match_rows(app):
    with app.app_context():
        return [
            (r.user_id, r.title, r.job_url, r.score, r.status)
            for r in OrmMatchedJob.query.order_by(OrmMatchedJob.id).all()
        ]


def test_digest_overlaps_search_matching_and_shares_searches(app, stub_server, env, monkeypatch):
    # Four profiles: two share a search key, one is a distinct search, one is
    # paused and must not be processed.
    ada_id = _seed_profile(app, "ada@x.dev", "Backend Engineer", "Berlin")
    grace_id = _seed_profile(app, "grace@x.dev", "Backend Engineer", "Berlin")
    linus_id = _seed_profile(app, "linus@x.dev", "Data Engineer", "Munich")
    _seed_profile(
        app, "paused@x.dev", "Backend Engineer", "Berlin", paused=True
    )
    _seed_profile(
        app, "pending@x.dev", "Data Engineer", "Munich", confirmed=False
    )

    search2_started = threading.Event()
    python_barrier = threading.Barrier(2, timeout=5)

    def google_handler(payload, headers):
        assert headers["authorization"] == f"Bearer {GOOGLE_TOKEN}"
        query = payload["query"]
        if "Backend Engineer" in query:
            assert payload["limit"] == 10
            return 200, {
                "query": query,
                "jobs": [
                    _google_job(
                        "Backend One",
                        "https://jobs.example/backend-1",
                        "Python backend",
                    ),
                    _google_job(
                        "Backend Low",
                        "https://jobs.example/backend-low",
                        "Low fit",
                    ),
                ],
            }
        assert "Data Engineer" in query
        search2_started.set()
        return 200, {
            "query": query,
            "jobs": [
                _google_job(
                    "Data One",
                    "https://jobs.example/data-1",
                    "Data pipelines",
                )
            ],
        }

    def linkedin_handler(payload, headers):
        assert headers["authorization"] == f"Bearer {BROWSER_TOKEN}"
        assert payload["rejectResourceTypes"] == ["image", "script"]
        keywords = _linkedin_query(payload["url"])["keywords"][0]
        if keywords == "Backend Engineer":
            return 200, {
                "success": True,
                "result": _linkedin_html([
                    ("Backend Two", "Gamma", "https://linkedin.example/backend-2"),
                    # Duplicate of a Google result: dedupe must keep one copy.
                    ("Backend One", "Acme", "https://jobs.example/backend-1"),
                ]),
            }
        return 200, {"success": True, "result": ""}

    def matcher_handler(payload, headers):
        assert headers["authorization"] == f"Bearer {MATCHER_TOKEN}"
        assert payload["modelId"] == "glm-5.3-flash"
        assert payload["extractionPipeline"]["extractorModelIds"] == [
            "glm-5.3-flash"
        ]
        assert payload["extractionPipeline"]["judgeModelId"] == "glm-5.3-flash"
        assert "skills" in payload["userProfile"]
        text = payload["inputText"]
        if text == "Python backend":
            # This match can only finish after Google search #2 has started:
            # proves scraping for later profiles is not blocked by matching.
            assert search2_started.wait(timeout=5), (
                "second search did not start while first profile was matching"
            )
            python_barrier.wait()
            return _matcher_response(payload, 0.9)
        if text == "Low fit":
            return _matcher_response(payload, 0.1)
        assert text == "Data pipelines"
        return _matcher_response(payload, 0.8)

    stub_server.google_handler = google_handler
    stub_server.linkedin_handler = linkedin_handler
    stub_server.matcher_handler = matcher_handler
    monkeypatch.setenv("DIGEST_PROFILE_WORKERS", "4")
    monkeypatch.setenv("JOB_MATCH_WORKERS", "4")
    with app.app_context():
        notifications.notify_all_confirmed_users()

    assert stub_server.errors == []
    assert search2_started.is_set()
    assert len(stub_server.google_calls) == 2
    assert len(stub_server.linkedin_calls) == 2
    # Google pacing applies across unique searches.
    starts = sorted(c["at"] for c in stub_server.google_calls)
    assert starts[1] - starts[0] >= 0.2
    # Matching ran concurrently across profiles (barrier above) and for both
    # matched jobs, including the failed-threshold comparison.
    assert len(stub_server.matcher_calls) == 5
    assert stub_server.matcher_peak >= 2

    # Three eligible profiles got one email each; paused/unconfirmed did not.
    by_recipient = {m["to"]: m for m in env}
    assert set(by_recipient) == {"ada@x.dev", "grace@x.dev", "linus@x.dev"}
    for email in ("ada@x.dev", "grace@x.dev"):
        message = by_recipient[email]
        assert message["subject"] == "2 new matches for Backend Engineer"
        assert "https://jobs.example/backend-1" in message["html"]
        assert "https://linkedin.example/backend-2" in message["html"]
        assert "backend-low" not in message["html"]
        assert message["from_"] == "notification@test.example"
    linus = by_recipient["linus@x.dev"]
    assert linus["subject"] == "1 new match for Data Engineer"
    assert "https://jobs.example/data-1" in linus["html"]

    assert _sent_rows(app) == sorted([
        ("ada@x.dev", "https://jobs.example/backend-1", "Backend Engineer", "Berlin"),
        ("ada@x.dev", "https://linkedin.example/backend-2", "Backend Engineer", "Berlin"),
        ("grace@x.dev", "https://jobs.example/backend-1", "Backend Engineer", "Berlin"),
        ("grace@x.dev", "https://linkedin.example/backend-2", "Backend Engineer", "Berlin"),
        ("linus@x.dev", "https://jobs.example/data-1", "Data Engineer", "Munich"),
    ])
    matches = _match_rows(app)
    assert len(matches) == 5
    by_user = {}
    for user_id, title, url, score, status in matches:
        by_user.setdefault(user_id, []).append((title, url, score, status))
    expected_scored = [
        ("Backend One", "https://jobs.example/backend-1", 90, "new"),
        ("Backend Two", "https://linkedin.example/backend-2", None, "new"),
    ]
    assert sorted(by_user[ada_id]) == sorted(expected_scored)
    assert sorted(by_user[grace_id]) == sorted(expected_scored)
    assert by_user[linus_id] == [
        ("Data One", "https://jobs.example/data-1", 80, "new")
    ]


def test_digest_fail_open_and_global_matcher_bound(app, stub_server, env, monkeypatch):
    monkeypatch.setenv("DIGEST_PROFILE_WORKERS", "4")
    monkeypatch.setenv("JOB_MATCH_WORKERS", "2")
    monkeypatch.setattr(google_scraper_service, "MIN_CALL_INTERVAL_SECONDS", 0.15)
    monkeypatch.setattr(google_scraper_service, "_last_call_at", None)

    failed_google = _seed_profile(
        app, "failed-google@x.dev", "Failed Search", "Berlin"
    )
    bound_a = _seed_profile(app, "bound-a@x.dev", "Bound A", "Berlin")
    bound_b = _seed_profile(app, "bound-b@x.dev", "Bound B", "Munich")
    failed_matcher = _seed_profile(
        app, "failed-matcher@x.dev", "Failed Matcher", "Hamburg"
    )

    def google_handler(payload, headers):
        query = payload["query"]
        if "Failed Search" in query:
            return 503, {"error": "challenge"}
        if "Bound A" in query:
            return 200, {
                "query": query,
                "jobs": [
                    _google_job(f"Bound A {i}", f"https://jobs.example/a-{i}", f"slow-a-{i}")
                    for i in range(1, 5)
                ],
            }
        if "Bound B" in query:
            return 200, {
                "query": query,
                "jobs": [
                    _google_job(f"Bound B {i}", f"https://jobs.example/b-{i}", f"slow-b-{i}")
                    for i in range(1, 5)
                ],
            }
        if "Failed Matcher" in query:
            return 200, {
                "query": query,
                "jobs": [
                    _google_job(
                        "Exploding Job",
                        "https://jobs.example/explode",
                        "explode",
                    )
                ],
            }
        raise AssertionError(f"unexpected query {query!r}")

    def linkedin_handler(payload, headers):
        keywords = _linkedin_query(payload["url"])["keywords"][0]
        if keywords == "Failed Search":
            return 200, {
                "success": True,
                "result": _linkedin_html([
                    ("Fallback Role", "Gamma", "https://linkedin.example/fallback")
                ]),
            }
        return 200, {"success": True, "result": ""}

    def matcher_handler(payload, headers):
        text = payload["inputText"]
        if text == "explode":
            return 500, {"error": "matcher down"}
        assert text.startswith("slow-")
        time.sleep(0.15)
        return _matcher_response(payload, 0.9)

    stub_server.google_handler = google_handler
    stub_server.linkedin_handler = linkedin_handler
    stub_server.matcher_handler = matcher_handler

    with app.app_context():
        notifications.notify_all_confirmed_users()

    assert stub_server.errors == []
    assert len(stub_server.google_calls) == 4
    # The failed Google search still counted toward the run; other searches ran.
    assert len(stub_server.matcher_calls) == 9
    assert stub_server.matcher_peak == 2  # shared bound across profiles

    by_recipient = {m["to"]: m for m in env}
    assert set(by_recipient) == {
        "failed-google@x.dev",
        "bound-a@x.dev",
        "bound-b@x.dev",
        "failed-matcher@x.dev",
    }
    assert "https://linkedin.example/fallback" in by_recipient["failed-google@x.dev"]["html"]
    assert by_recipient["failed-matcher@x.dev"]["subject"] == "1 new match for Failed Matcher"
    assert "https://jobs.example/explode" in by_recipient["failed-matcher@x.dev"]["html"]

    matches = _match_rows(app)
    assert len(matches) == 10
    lookup = {(uid, url): score for uid, _title, url, score, _status in matches}
    assert lookup[(failed_google, "https://linkedin.example/fallback")] is None
    assert lookup[(failed_matcher, "https://jobs.example/explode")] is None
    for i in range(1, 5):
        assert lookup[(bound_a, f"https://jobs.example/a-{i}")] == 90
        assert lookup[(bound_b, f"https://jobs.example/b-{i}")] == 90
    assert len(_sent_rows(app)) == 10


def test_digest_skips_previously_sent_jobs_before_matching(app, stub_server, env, monkeypatch):
    monkeypatch.setenv("DIGEST_PROFILE_WORKERS", "2")
    monkeypatch.setenv("JOB_MATCH_WORKERS", "2")
    monkeypatch.setattr(google_scraper_service, "MIN_CALL_INTERVAL_SECONDS", 0.05)
    monkeypatch.setattr(google_scraper_service, "_last_call_at", None)

    user_id = _seed_profile(app, "repeat@x.dev", "Repeat", "Berlin")

    def google_handler(payload, headers):
        return 200, {
            "query": payload["query"],
            "jobs": [
                _google_job("New Job", "https://jobs.example/new", "match-new"),
            ],
        }

    def linkedin_handler(payload, headers):
        return 200, {"success": True, "result": ""}

    def matcher_handler(payload, headers):
        assert payload["inputText"].startswith("match-")
        return _matcher_response(payload, 0.8)

    stub_server.google_handler = google_handler
    stub_server.linkedin_handler = linkedin_handler
    stub_server.matcher_handler = matcher_handler

    with app.app_context():
        notifications.notify_all_confirmed_users()

    assert len(env) == 1
    assert stub_server.google_calls[0]["payload"]["query"] == "Repeat jobs in Berlin"

    # Second run: the first job is already sent from run 1 and old-2 is marked
    # sent; only the fresh job should reach the matcher and email.
    with app.app_context():
        from datetime import datetime, timezone
        db.session.add(SentEmail(
            email="repeat@x.dev",
            job_url="https://jobs.example/old-2",
            position="Repeat",
            location="Berlin",
            sent_at=datetime.now(timezone.utc),
        ))
        db.session.commit()

    def google_handler_second(payload, headers):
        return 200, {
            "query": payload["query"],
            "jobs": [
                _google_job("New Job", "https://jobs.example/new", "match-new"),
                _google_job("Old Job", "https://jobs.example/old-2", "match-old"),
                _google_job("Fresh Job", "https://jobs.example/fresh", "match-fresh"),
            ],
        }

    stub_server.google_handler = google_handler_second
    with app.app_context():
        notifications.notify_all_confirmed_users()

    assert stub_server.errors == []
    # First run matched 1 job; second run matched only the fresh one (2 calls).
    texts = [c["payload"]["inputText"] for c in stub_server.matcher_calls]
    assert texts == ["match-new", "match-fresh"]
    assert len(env) == 2
    assert env[-1]["subject"] == "1 new match for Repeat"
    assert "https://jobs.example/fresh" in env[-1]["html"]
    assert "https://jobs.example/new" not in env[-1]["html"]
    assert "https://jobs.example/old-2" not in env[-1]["html"]
    assert _sent_rows(app) == sorted([
        ("repeat@x.dev", "https://jobs.example/new", "Repeat", "Berlin"),
        ("repeat@x.dev", "https://jobs.example/old-2", "Repeat", "Berlin"),
        ("repeat@x.dev", "https://jobs.example/fresh", "Repeat", "Berlin"),
    ])
    assert len(_match_rows(app)) == 2
