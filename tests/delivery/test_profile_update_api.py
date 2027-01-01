"""Delivery tests for PATCH /users/<user_id>/profile."""
from datetime import datetime, timezone
from unittest.mock import patch

from db.database_service import SessionManager, SESSION_COOKIE_NAME
from db.models import SentEmail, SearchProfileAlias, User
from extension import db
from infrastructure.app_factory import create_app
from infrastructure.job_match_repository import SqlAlchemyJobMatchRepository
from domain.matched_job import MatchedJob


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _seed(app, uid="u-1", email="ada@x.dev", position="Dev", location="Berlin",
          job_type="full-time", country_code="DE", skills=("Python",),
          experiences=("3 years",), educations=("BSc",), created=None):
    with app.app_context():
        user = User(
            id=uid, email=email, position=position, location=location,
            job_type=job_type, country_code=country_code,
            created_at=created or datetime(2026, 1, 1),
        )
        from db.models import Skill, Experience, Education
        user.skills = [Skill(skill=s) for s in skills]
        user.experiences = [Experience(experience=e) for e in experiences]
        user.educations = [Education(education=e) for e in educations]
        db.session.add(user)
        db.session.commit()
    return uid


def _client(app, email="ada@x.dev"):
    with app.app_context():
        raw = SessionManager().create_session(email)
    client = app.test_client()
    client.set_cookie(SESSION_COOKIE_NAME, raw)
    return client


def _patch(client, uid, body, **kwargs):
    return client.patch(f"/users/{uid}/profile", json=body, **kwargs)


def test_patch_updates_all_fields_and_returns_profile_shape():
    app = _app()
    uid = _seed(app)
    client = _client(app)

    response = _patch(client, uid, {
        "position": "Backend Engineer",
        "job_type": "part-time",
        "location": "Paris",
        "country_code": "FR",
        "skills": [" Python ", "SQL", ""],
        "experiences": ["5 years backend"],
        "educations": ["MSc CS"],
    })

    assert response.status_code == 200
    body = response.get_json()
    assert body["user_id"] == uid
    assert body["email"] == "ada@x.dev"
    assert body["position"] == "Backend Engineer"
    assert body["location"] == "Paris"
    assert body["job_type"] == "part-time"
    assert body["country_code"] == "FR"
    assert body["skills"] == ["Python", "SQL"]
    assert body["experiences"] == ["5 years backend"]
    assert body["educations"] == ["MSc CS"]
    assert body["is_confirmed"] is False
    assert body["is_active"] is True
    assert body["digest_paused"] is False
    assert body["created_at"]


def test_partial_patch_preserves_omitted_fields():
    app = _app()
    uid = _seed(app)
    client = _client(app)

    response = _patch(client, uid, {"job_type": "internship"})

    assert response.status_code == 200
    body = response.get_json()
    assert body["job_type"] == "internship"
    assert body["position"] == "Dev"
    assert body["location"] == "Berlin"
    assert body["country_code"] == "DE"
    assert body["skills"] == ["Python"]
    assert body["experiences"] == ["3 years"]
    assert body["educations"] == ["BSc"]


def test_patch_requires_session_and_ownership():
    app = _app()
    uid = _seed(app)

    unauth = app.test_client().patch(f"/users/{uid}/profile", json={"job_type": "part-time"})
    assert unauth.status_code == 401

    other = _client(app, "bob@x.dev")
    response = other.patch(f"/users/{uid}/profile", json={"job_type": "part-time"})
    assert response.status_code == 404
    assert response.get_json() == {"message": "Unknown user"}


def test_patch_requires_allowlisted_origin_when_origin_present():
    app = _app()
    uid = _seed(app)
    client = _client(app)
    response = _patch(
        client, uid, {"job_type": "part-time"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.get_json() == {"message": "Forbidden origin"}


def test_validation_errors_envelope_and_no_changes():
    app = _app()
    uid = _seed(app)
    client = _client(app)

    cases = [
        ({"position": ""}, "position", "Role is required"),
        ({"position": "x"}, "position", "Role must be at least 2 characters"),
        ({"position": "x" * 101}, "position", "Role must be less than 100 characters"),
        ({"position": 123}, "position", "Role must be text"),
        ({"location": ""}, "location", "Location is required"),
        ({"location": "x"}, "location", "Location must be at least 2 characters"),
        ({"location": "x" * 101}, "location", "Location must be less than 100 characters"),
        ({"job_type": "contract"}, "job_type", "Select a job type"),
        ({"job_type": 5}, "job_type", "Select a job type"),
        ({"country_code": "x" * 11}, "country_code", "Country code is invalid"),
        ({"country_code": 7}, "country_code", "Country code is invalid"),
        ({"skills": "Python"}, "skills", "Skills must be a list of text values"),
        ({"skills": ["Python", 4]}, "skills", "Skills must be a list of text values"),
        ({"skills": []}, "skills", "Add at least one skill"),
        ({"skills": [""]}, "skills", "Add at least one skill"),
        ({"skills": [f"s{i}" for i in range(11)]}, "skills", "Maximum 10 skills"),
        ({"experiences": "x"}, "experiences", "Experience must be a list of text values"),
        ({"experiences": []}, "experiences", "Add at least one experience entry"),
        ({"experiences": ["a", "b", "c", "d"]}, "experiences", "Add up to 3 entries"),
        ({"educations": "x"}, "educations", "Education must be a list of text values"),
        ({"educations": []}, "educations", "Add at least one education entry"),
        ({"educations": ["a", "b", "c", "d"]}, "educations", "Add up to 3 entries"),
        ({"email": "new@x.dev"}, "email", "Email cannot be changed"),
        ({"position": "Dev\nInjected"}, "position", "Invalid characters"),
        ({"location": "Berlin\tX"}, "location", "Invalid characters"),
        ({"skills": ["Python\x00"]}, "skills", "Invalid characters"),
        ({"position": "Dev\u007f"}, "position", "Invalid characters"),
    ]
    for payload, field, message in cases:
        response = _patch(client, uid, payload)
        assert response.status_code == 400, payload
        body = response.get_json()
        assert body["message"] == "Check the highlighted fields and try again.", payload
        assert body["errors"][field] == message, (payload, body)

    with app.app_context():
        user = User.query.filter_by(id=uid).one()
        assert user.position == "Dev"
        assert user.location == "Berlin"
        assert user.job_type == "full-time"
        assert [s.skill for s in user.skills] == ["Python"]


def test_patch_accepts_skill_experience_education_limits_at_max():
    app = _app()
    uid = _seed(app)
    client = _client(app)
    response = _patch(client, uid, {
        "skills": [f"s{i}" for i in range(10)],
        "experiences": ["a", "b", "c"],
        "educations": ["a", "b", "c"],
    })
    assert response.status_code == 200
    body = response.get_json()
    assert len(body["skills"]) == 10
    assert len(body["experiences"]) == 3
    assert len(body["educations"]) == 3


def test_country_code_can_be_cleared_explicitly_and_is_nulled_on_location_change():
    app = _app()
    uid = _seed(app)
    client = _client(app)

    first = _patch(client, uid, {"location": "Paris"})
    assert first.status_code == 200
    assert first.get_json()["country_code"] is None

    with app.app_context():
        user = User.query.filter_by(id=uid).one()
        user.country_code = "DE"
        db.session.commit()
    cleared = _patch(client, uid, {"country_code": ""})
    assert cleared.status_code == 200
    assert cleared.get_json()["country_code"] is None

    kept = _patch(client, uid, {"location": "Lyon", "country_code": "FR"})
    assert kept.status_code == 200
    assert kept.get_json()["country_code"] == "FR"


def test_collision_with_another_profile_of_the_account_returns_409():
    app = _app()
    _seed(app, "u-1", "ada@x.dev", position="Dev", location="Berlin")
    _seed(app, "u-2", "Ada@X.dev", position="PM", location="Berlin", country_code="DE")
    client = _client(app, "ada@x.dev")

    response = _patch(client, "u-1", {"position": "PM"})

    assert response.status_code == 409
    assert response.get_json() == {
        "message": "A search profile for this role and location already exists. Change the role or location to save."
    }
    with app.app_context():
        assert User.query.filter_by(id="u-1").one().position == "Dev"


def test_saving_same_values_for_same_user_is_not_a_collision():
    app = _app()
    uid = _seed(app)
    client = _client(app)
    response = _patch(client, uid, {"position": "Dev", "location": "Berlin", "skills": ["Go"]})
    assert response.status_code == 200
    assert response.get_json()["skills"] == ["Go"]


def test_position_or_location_change_rekeys_sent_email_rows():
    app = _app()
    uid = _seed(app, position="Dev", location="Berlin")
    with app.app_context():
        db.session.add(SentEmail(
            email="ada@x.dev", job_url="https://j/1", position="Dev",
            location="Berlin", sent_at=datetime(2026, 1, 2),
        ))
        db.session.add(SentEmail(
            email="ada@x.dev", job_url="https://j/2", position="OldRole",
            location="Berlin", sent_at=datetime(2026, 1, 2),
        ))
        db.session.commit()
    client = _client(app)

    response = _patch(client, uid, {"position": "Engineer", "location": "Paris"})
    assert response.status_code == 200

    with app.app_context():
        rows = SentEmail.query.filter_by(email="ada@x.dev").all()
        triples = sorted((r.job_url, r.position, r.location) for r in rows)
        assert triples == [
            ("https://j/1", "Engineer", "Paris"),
            ("https://j/2", "OldRole", "Berlin"),
        ]


def test_rekey_is_collision_safe_when_target_row_already_exists():
    app = _app()
    uid = _seed(app, position="Dev", location="Berlin")
    with app.app_context():
        db.session.add(SentEmail(
            email="ada@x.dev", job_url="https://j/1", position="Dev",
            location="Berlin", sent_at=datetime(2026, 1, 2),
        ))
        db.session.add(SentEmail(
            email="ada@x.dev", job_url="https://j/1", position="Engineer",
            location="Paris", sent_at=datetime(2026, 1, 3),
        ))
        db.session.commit()
    client = _client(app)

    response = _patch(client, uid, {"position": "Engineer", "location": "Paris"})
    assert response.status_code == 200

    with app.app_context():
        rows = SentEmail.query.filter_by(email="ada@x.dev").all()
        assert len(rows) == 1
        assert (rows[0].position, rows[0].location) == ("Engineer", "Paris")
        assert rows[0].sent_at == datetime(2026, 1, 3)


def test_alias_recorded_only_when_position_or_location_changes():
    app = _app()
    uid = _seed(app, position="Dev", location="Berlin")
    client = _client(app)

    _patch(client, uid, {"skills": ["Python", "SQL"], "job_type": "part-time"})
    with app.app_context():
        assert SearchProfileAlias.query.count() == 0

    _patch(client, uid, {"position": "Engineer"})
    with app.app_context():
        aliases = SearchProfileAlias.query.all()
        assert len(aliases) == 1
        assert (aliases[0].email, aliases[0].position, aliases[0].location) == (
            "ada@x.dev", "Dev", "Berlin",
        )
        assert aliases[0].user_id == uid
        assert aliases[0].created_at is not None

    _patch(client, uid, {"location": "Paris"})
    with app.app_context():
        triples = sorted(
            (a.position, a.location) for a in SearchProfileAlias.query.all()
        )
        assert triples == [("Dev", "Berlin"), ("Engineer", "Berlin")]


def test_alias_reuses_existing_triple_row():
    app = _app()
    uid = _seed(app, position="Dev", location="Berlin")
    with app.app_context():
        db.session.add(SearchProfileAlias(
            email="ada@x.dev", position="Dev", location="Berlin",
            user_id="other-id", created_at=datetime(2026, 1, 1),
        ))
        db.session.commit()
    client = _client(app)

    response = _patch(client, uid, {"position": "Engineer"})
    assert response.status_code == 200
    with app.app_context():
        aliases = SearchProfileAlias.query.all()
        assert len(aliases) == 1
        assert aliases[0].user_id == uid


def test_patch_preserves_existing_matches():
    app = _app()
    uid = _seed(app)
    with app.app_context():
        SqlAlchemyJobMatchRepository(db).save(MatchedJob(
            id=1, user_id=uid, title="Role", company="Acme", location="Remote",
            job_url="https://j/1", date_posted="2026-01-01", score=80,
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            status="saved",
        ))
    client = _client(app)

    assert _patch(client, uid, {"position": "Engineer", "location": "Paris"}).status_code == 200
    matches = client.get(f"/users/{uid}/matches").get_json()["matches"]
    assert len(matches) == 1
    assert matches[0]["status"] == "saved"


def test_next_scan_uses_the_edited_profile_fields():
    import notifications

    app = _app()
    uid = _seed(app, position="Dev", location="Berlin", job_type="full-time")
    client = _client(app)
    assert _patch(client, uid, {
        "position": "Engineer", "location": "Paris",
        "job_type": "part-time", "country_code": "FR",
    }).status_code == 200

    with app.app_context():
        user = User.query.filter_by(id=uid).one()
        user.is_confirmed = True
        db.session.commit()
        with patch.object(notifications, "find_jobs", return_value=[]) as find_jobs:
            notifications.notify_user(user)
        find_jobs.assert_called_once_with(
            "Engineer", "Paris", "part-time", country_code="FR", cache=None,
        )
