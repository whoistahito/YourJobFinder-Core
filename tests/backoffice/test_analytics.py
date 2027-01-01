"""Backoffice analytics page: summary counts, users table, filters, pagination."""
import html as html_lib
import re
from datetime import datetime, timedelta, timezone

from db.models import Education, Experience, Skill, User
from extension import db

SUMMARY_LABELS = [
    "Total subscriptions",
    "Unique emails",
    "Confirmed",
    "Unconfirmed",
    "Active",
    "Inactive",
    "Last 7 days",
    "Last 30 days",
    "Basic info only",
    "With skills",
    "With experience",
    "With education",
    "Any extended info",
    "All three",
]

COLUMN_LABELS = [
    "Email",
    "Position",
    "Location",
    "Job type",
    "Country",
    "Joined",
    "Confirmed",
    "Active",
    "Skills",
    "Experience",
    "Education",
    "Alerts",
]


def _user_spec(**overrides):
    spec = {
        "email": "user@example.com",
        "position": "Developer",
        "location": "Berlin",
        "job_type": "full-time",
        "country_code": "DE",
        "created_at": datetime(2026, 1, 1, 12, 0, 0),
        "is_confirmed": True,
        "is_active": True,
        "skills": (),
        "experiences": (),
        "educations": (),
    }
    spec.update(overrides)
    return spec


def _seed_users(app, specs):
    ids = []
    with app.app_context():
        users = []
        for raw in specs:
            spec = dict(raw)
            skills = spec.pop("skills", ())
            experiences = spec.pop("experiences", ())
            educations = spec.pop("educations", ())
            user = User(**spec)
            for value in skills:
                user.skills.append(Skill(skill=value))
            for value in experiences:
                user.experiences.append(Experience(experience=value))
            for value in educations:
                user.educations.append(Education(education=value))
            db.session.add(user)
            users.append(user)
        db.session.commit()
        for user in users:
            ids.append(user.id)
    return ids


def _seed_user(app, **overrides):
    return _seed_users(app, [_user_spec(**overrides)])[0]


def _stat_values(html_text):
    pairs = re.findall(
        r'<div class="stat">\s*<dt>([^<]+)</dt>\s*<dd>([^<]+)</dd>\s*</div>',
        html_text,
    )
    return {label: value for label, value in pairs}


def _stat_labels(html_text):
    return re.findall(r"<dt>([^<]+)</dt>", html_text)


def _row_emails(html_text):
    cells = re.findall(
        r'<th scope="row" class="cell-email">(.*?)</th>', html_text, re.S
    )
    return [html_lib.unescape(cell) for cell in cells]


def _column_labels(html_text):
    return re.findall(r'<th scope="col">([^<]+)</th>', html_text)


def _hidden_nexts(html_text):
    values = re.findall(
        r'<input type="hidden" name="next" value="([^"]*)">', html_text
    )
    return [html_lib.unescape(value) for value in values]


def _rel_href(html_text, rel):
    match = re.search(
        rf'<a[^>]*href="([^"]*)"[^>]*rel="{rel}"[^>]*>', html_text
    )
    return html_lib.unescape(match.group(1)) if match else None


def _selected_state(html_text):
    return re.findall(r'<option value="([^"]+)" selected>', html_text)


def test_analytics_page_renders_with_active_nav_and_no_coming_soon(authed_client):
    response = authed_client.get("/backoffice/analytics")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert '<h1 id="analytics-heading">Analytics</h1>' in page
    assert (
        '<a class="nav-tab is-active" href="/backoffice/analytics" '
        'aria-current="page">Analytics</a>'
    ) in page
    assert '<a class="nav-tab" href="/backoffice/emails">Email tester</a>' in page
    assert "Coming soon" not in page
    assert "nav-tab--soon" not in page
    assert "soon-badge" not in page
    assert "<script" not in page.lower()
    assert (
        '<form class="filter-form" method="get" '
        'action="/backoffice/analytics" role="search" '
        'aria-label="Filter users">'
    ) in page
    assert (
        '<div class="table-scroll" role="region" aria-label="Users table" '
        'tabindex="0">'
    ) in page or '<p class="empty-state">No users match these filters.</p>' in page


def test_email_tester_page_has_analytics_nav_link_and_no_dead_tab(authed_client):
    response = authed_client.get("/backoffice/emails")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert (
        '<a class="nav-tab" href="/backoffice/analytics">Analytics</a>' in page
    )
    assert "Coming soon" not in page
    assert "nav-tab--soon" not in page
    assert (
        '<a class="nav-tab is-active" href="/backoffice/emails" '
        'aria-current="page">Email tester</a>'
    ) in page


def test_summary_renders_all_fourteen_labels_in_order(authed_client):
    response = authed_client.get("/backoffice/analytics")

    page = response.get_data(as_text=True)
    assert _stat_labels(page) == SUMMARY_LABELS
    assert "Extended info is any skills, experience, or education row." in page


def test_summary_counts_match_seeded_users(app, authed_client):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    _seed_users(
        app,
        [
            _user_spec(
                email="alice@example.com",
                position="Developer",
                location="Berlin",
                is_confirmed=True,
                is_active=True,
                created_at=now - timedelta(days=2),
            ),
            _user_spec(
                email="alice@example.com",
                position="Designer",
                location="Remote",
                is_confirmed=False,
                is_active=True,
                created_at=now - timedelta(days=10),
                skills=("Python",),
            ),
            _user_spec(
                email="bob@example.com",
                is_confirmed=True,
                is_active=False,
                created_at=now - timedelta(days=45),
                skills=("SQL",),
                experiences=("Five years",),
                educations=("BSc",),
            ),
        ],
    )

    response = authed_client.get("/backoffice/analytics")

    assert response.status_code == 200
    stats = _stat_values(response.get_data(as_text=True))
    expected = {
        "Total subscriptions": 3,
        "Unique emails": 2,
        "Confirmed": 2,
        "Unconfirmed": 1,
        "Active": 2,
        "Inactive": 1,
        "Last 7 days": 1,
        "Last 30 days": 2,
        "Basic info only": 1,
        "With skills": 2,
        "With experience": 1,
        "With education": 1,
        "Any extended info": 2,
        "All three": 1,
    }
    assert {label: int(value) for label, value in stats.items()} == expected


def test_empty_state_when_no_users(authed_client):
    response = authed_client.get("/backoffice/analytics")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert '<p class="empty-state">No users match these filters.</p>' in page
    assert "<table" not in page
    assert "Users pagination" not in page
    assert _stat_values(page)["Total subscriptions"] == "0"


def test_users_table_columns_caption_and_row_cells(app, authed_client):
    _seed_users(
        app,
        [
            _user_spec(
                email="active@example.com",
                position="Backend Engineer",
                location="Lisbon",
                job_type="full-time",
                country_code="PT",
                created_at=datetime(2026, 2, 3, 14, 30, 0),
                is_confirmed=True,
                is_active=True,
                skills=("Go", "SQL"),
                experiences=("One job",),
                educations=("MSc", "BSc"),
            ),
            _user_spec(
                email="paused@example.com",
                position="Designer",
                location="Remote",
                job_type="contract",
                country_code=None,
                created_at=datetime(2026, 2, 4, 9, 0, 0),
                is_confirmed=False,
                is_active=False,
            ),
        ],
    )

    response = authed_client.get("/backoffice/analytics")

    page = response.get_data(as_text=True)
    assert _column_labels(page) == COLUMN_LABELS
    assert "<caption>Users (2 total)</caption>" in page
    assert _row_emails(page) == ["paused@example.com", "active@example.com"]

    assert (
        '<td><time datetime="2026-02-03T14:30:00">2026-02-03</time></td>' in page
    )
    assert "<td>—</td>" in page  # missing country code

    assert '<span class="status status--ok">Confirmed</span>' in page
    assert '<span class="status status--muted">Unconfirmed</span>' in page
    assert '<span class="status status--ok">Active</span>' in page
    assert '<span class="status status--muted">Inactive</span>' in page

    assert '<td class="cell-num">2</td>' in page
    assert '<td class="cell-num">1</td>' in page

    assert (
        '<form class="inline-form" method="post" '
        'action="/backoffice/analytics/users/' in page
    )
    assert (
        '<button type="submit" class="btn btn--sm btn--ghost">'
        "Pause alerts for active@example.com</button>"
    ) in page
    assert (
        '<button type="submit" class="btn btn--sm">'
        "Resume alerts for paused@example.com</button>"
    ) in page
    assert '<input type="hidden" name="active" value="false">' in page
    assert '<input type="hidden" name="active" value="true">' in page


def test_get_filter_form_has_no_csrf_and_expected_controls(authed_client):
    response = authed_client.get("/backoffice/analytics")

    page = response.get_data(as_text=True)
    form = page.split('class="filter-form"', 1)[1].split("</form>", 1)[0]
    assert 'name="csrf_token"' not in form
    assert (
        '<label class="field-label" for="analytics-q">Search by email</label>'
        in form
    )
    assert (
        '<input class="input" type="search" id="analytics-q" name="q" '
        'value="" autocomplete="off" placeholder="name@example.com">'
    ) in form
    assert '<label class="field-label" for="analytics-state">State</label>' in form
    assert '<select class="input" id="analytics-state" name="state">' in form
    assert re.findall(
        r'<option value="([^"]+)"[^>]*>([^<]+)</option>', form
    ) == [
        ("all", "All"),
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("confirmed", "Confirmed"),
        ("unconfirmed", "Unconfirmed"),
    ]
    assert _selected_state(form) == ["all"]
    assert '<button type="submit" class="btn">Apply filters</button>' in form


def test_clear_filters_only_shown_when_filtered(app, authed_client):
    plain = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert "Clear filters" not in plain

    filtered = authed_client.get(
        "/backoffice/analytics", query_string={"q": "alice"}
    ).get_data(as_text=True)
    assert (
        '<a class="btn btn--ghost" href="/backoffice/analytics">Clear filters</a>'
    ) in filtered

    filtered_state = authed_client.get(
        "/backoffice/analytics", query_string={"state": "active"}
    ).get_data(as_text=True)
    assert "Clear filters" in filtered_state

    default_state = authed_client.get(
        "/backoffice/analytics", query_string={"state": "all"}
    ).get_data(as_text=True)
    assert "Clear filters" not in default_state

    blank_query = authed_client.get(
        "/backoffice/analytics", query_string={"q": "   "}
    ).get_data(as_text=True)
    assert "Clear filters" not in blank_query


def test_search_is_case_insensitive_and_literal_for_like_wildcards(
    app, authed_client
):
    _seed_users(
        app,
        [
            _user_spec(email="Alice@Example.com", is_confirmed=True),
            _user_spec(email="bob@other.test", position="Other", is_confirmed=True),
            _user_spec(
                email="percent%user@example.com",
                position="Percent",
                is_confirmed=True,
            ),
            _user_spec(
                email="under_score@example.com",
                position="Underscore",
                is_confirmed=False,
            ),
            _user_spec(
                email="back\\slash@example.com",
                position="Backslash",
                is_confirmed=False,
            ),
        ],
    )

    def search(**params):
        response = authed_client.get("/backoffice/analytics", query_string=params)
        assert response.status_code == 200
        return sorted(_row_emails(response.get_data(as_text=True)))

    assert search(q="ALICE") == ["Alice@Example.com"]
    assert search(q="  alice  ") == ["Alice@Example.com"]
    assert search(q="other.test") == ["bob@other.test"]
    assert search(q="%") == ["percent%user@example.com"]
    assert search(q="_") == ["under_score@example.com"]
    assert search(q="\\") == ["back\\slash@example.com"]
    assert search(q="example.com") == [
        "Alice@Example.com",
        "back\\slash@example.com",
        "percent%user@example.com",
        "under_score@example.com",
    ]
    assert search(q="example.com", state="confirmed") == [
        "Alice@Example.com",
        "percent%user@example.com",
    ]
    assert search(q="example.com", state="unconfirmed") == [
        "back\\slash@example.com",
        "under_score@example.com",
    ]
    assert search(q="nobody-matches") == []


def test_state_filter_normalization_case_and_selected_option(app, authed_client):
    _seed_users(
        app,
        [
            _user_spec(
                email="active@example.com", position="A", is_active=True
            ),
            _user_spec(
                email="paused@example.com",
                position="B",
                is_active=False,
                is_confirmed=False,
            ),
        ],
    )

    active = authed_client.get(
        "/backoffice/analytics", query_string={"state": "ACTIVE"}
    ).get_data(as_text=True)
    assert _selected_state(active) == ["active"]
    assert _row_emails(active) == ["active@example.com"]

    paused = authed_client.get(
        "/backoffice/analytics", query_string={"state": " InActive "}
    ).get_data(as_text=True)
    assert _selected_state(paused) == ["inactive"]
    assert _row_emails(paused) == ["paused@example.com"]

    unconfirmed = authed_client.get(
        "/backoffice/analytics", query_string={"state": "Unconfirmed"}
    ).get_data(as_text=True)
    assert _selected_state(unconfirmed) == ["unconfirmed"]
    assert _row_emails(unconfirmed) == ["paused@example.com"]

    confirmed = authed_client.get(
        "/backoffice/analytics", query_string={"state": "confirmed"}
    ).get_data(as_text=True)
    assert _selected_state(confirmed) == ["confirmed"]
    assert _row_emails(confirmed) == ["active@example.com"]

    bogus = authed_client.get(
        "/backoffice/analytics", query_string={"state": "pending"}
    ).get_data(as_text=True)
    assert _selected_state(bogus) == ["all"]
    assert sorted(_row_emails(bogus)) == [
        "active@example.com",
        "paused@example.com",
    ]


def test_stored_xss_in_profile_fields_and_email_is_escaped(app, authed_client):
    payload = "<script>alert(1)</script>@evil.test"
    _seed_users(
        app,
        [
            _user_spec(
                email=payload,
                position="<img src=x onerror=alert(2)>",
                location='"><svg onload=alert(3)>',
                job_type="</td><script>alert(4)</script>",
                country_code="<b>US</b>",
                skills=("<script>alert(5)</script>",),
            )
        ],
    )

    response = authed_client.get("/backoffice/analytics")

    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "<script" not in page.lower()
    assert "<img src=x onerror" not in page
    assert "<svg onload" not in page
    assert "<b>US</b>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;@evil.test" in page
    assert (
        "Pause alerts for &lt;script&gt;alert(1)&lt;/script&gt;@evil.test"
        in page
    )
    assert "&lt;img src=x onerror=alert(2)&gt;" in page
    assert "&#34;&gt;&lt;svg onload=alert(3)&gt;" in page
    assert "&lt;/td&gt;&lt;script&gt;alert(4)&lt;/script&gt;" in page
    assert "&lt;b&gt;US&lt;/b&gt;" in page

    # q is escaped in the filter input as well.
    reflected = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "<script>alert(9)</script>"},
    ).get_data(as_text=True)
    assert "<script" not in reflected.lower()
    assert (
        'value="&lt;script&gt;alert(9)&lt;/script&gt;"' in reflected
    )


def test_pagination_51_rows_two_pages_preserves_q_and_state(app, authed_client):
    base = datetime(2026, 1, 1, 12, 0, 0)
    _seed_users(
        app,
        [
            _user_spec(
                email=f"user{i:02d}@example.com",
                position=f"Role {i}",
                created_at=base + timedelta(minutes=i),
                is_confirmed=True,
            )
            for i in range(51)
        ],
    )

    page1 = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "example.com", "state": "confirmed"},
    ).get_data(as_text=True)
    rows1 = _row_emails(page1)
    assert len(rows1) == 50
    assert rows1[0] == "user50@example.com"
    assert rows1[-1] == "user01@example.com"
    assert "<caption>Users (51 total)</caption>" in page1
    assert '<nav class="pagination" aria-label="Users pagination">' in page1
    assert '<p class="pagination-status">Page 1 of 2</p>' in page1
    assert _rel_href(page1, "next") == (
        "/backoffice/analytics?q=example.com&state=confirmed&page=2"
    )
    assert _rel_href(page1, "prev") is None
    assert (
        '<button type="button" class="btn btn--ghost btn--sm" disabled>'
        "Previous</button>"
    ) in page1

    page2 = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "example.com", "state": "confirmed", "page": "2"},
    ).get_data(as_text=True)
    assert _row_emails(page2) == ["user00@example.com"]
    assert '<p class="pagination-status">Page 2 of 2</p>' in page2
    assert _rel_href(page2, "prev") == (
        "/backoffice/analytics?q=example.com&state=confirmed"
    )
    assert _rel_href(page2, "next") is None
    assert (
        '<button type="button" class="btn btn--ghost btn--sm" disabled>'
        "Next</button>"
    ) in page2


def test_pagination_page_parameter_is_treated_and_clamped(app, authed_client):
    base = datetime(2026, 1, 1, 12, 0, 0)
    _seed_users(
        app,
        [
            _user_spec(
                email=f"user{i:02d}@example.com",
                position=f"Role {i}",
                created_at=base + timedelta(minutes=i),
                is_confirmed=True,
            )
            for i in range(51)
        ],
    )

    for raw_page in ("0", "-1", "abc", "", "1.5", "9999999"):
        page = authed_client.get(
            "/backoffice/analytics",
            query_string={"q": "example.com", "state": "confirmed", "page": raw_page},
        ).get_data(as_text=True)
        assert '<p class="pagination-status">Page 1 of 2</p>' in page
        assert len(_row_emails(page)) == 50
        assert _row_emails(page)[0] == "user50@example.com"

    clamped = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "example.com", "state": "confirmed", "page": "999"},
    ).get_data(as_text=True)
    assert '<p class="pagination-status">Page 2 of 2</p>' in clamped
    assert _row_emails(clamped) == ["user00@example.com"]
    assert _hidden_nexts(clamped) == [
        "/backoffice/analytics?q=example.com&state=confirmed&page=2"
    ]


def test_exactly_50_rows_renders_no_pagination(app, authed_client):
    base = datetime(2026, 1, 1, 12, 0, 0)
    _seed_users(
        app,
        [
            _user_spec(
                email=f"user{i:02d}@example.com",
                position=f"Role {i}",
                created_at=base + timedelta(minutes=i),
            )
            for i in range(50)
        ],
    )

    page = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert len(_row_emails(page)) == 50
    assert "<caption>Users (50 total)</caption>" in page
    assert "Users pagination" not in page
    assert 'rel="next"' not in page
    assert 'rel="prev"' not in page
    assert "Page 1 of" not in page


def test_hidden_next_matches_canonical_current_url(app, authed_client):
    _seed_user(app, email="solo@example.com")

    plain = authed_client.get("/backoffice/analytics").get_data(as_text=True)
    assert _hidden_nexts(plain) == ["/backoffice/analytics"]

    base = datetime(2026, 1, 1, 12, 0, 0)
    _seed_users(
        app,
        [
            _user_spec(
                email=f"alice{i:02d}@example.com",
                position=f"Role {i}",
                created_at=base + timedelta(minutes=i),
                is_active=True,
                is_confirmed=True,
            )
            for i in range(51)
        ],
    )
    page2 = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "alice", "state": "active", "page": "2"},
    ).get_data(as_text=True)
    assert _hidden_nexts(page2) == [
        "/backoffice/analytics?q=alice&state=active&page=2"
    ]

    spaced = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "alice smith"},
    ).get_data(as_text=True)
    assert "Clear filters" in spaced
    # No rows match the spaced query; hidden inputs only exist in row forms.
    assert _hidden_nexts(spaced) == []

    _seed_user(
        app,
        email="alice smith@example.com",
        position="Space Role",
        is_active=True,
    )
    spaced_row = authed_client.get(
        "/backoffice/analytics",
        query_string={"q": "alice smith"},
    ).get_data(as_text=True)
    assert _hidden_nexts(spaced_row) == [
        "/backoffice/analytics?q=alice+smith"
    ]
