"""Email template tests: every email must carry the website design system.

The website's design language (see YourJobFinder-Frontend/DESIGN.md) is
neo-brutalist: warm off-white surfaces, 2px ink borders, zero border-radius,
hard offset shadows, one precision-blue accent, Geist typography, and the
night-navy hero stage. The legacy templates used a rounded purple soft-UI
look, so these tests pin the brand tokens and the escaping rules.
"""
import datetime

from domain.job_posting import JobPostingModel
from html_render import (
    create_job_card,
    get_html_template,
    get_login_message,
    get_signup_nudge_message,
    get_welcome_message,
)


def _job(**overrides):
    fields = {
        "title": "Senior Frontend Developer",
        "company": "Northwind Labs",
        "link": "https://jobs.example.com/northwind",
        "location": "Berlin, Germany",
        "date_posted": datetime.date(2026, 12, 30),
        "description": "Build things.",
    }
    fields.update(overrides)
    return JobPostingModel(**fields)


def test_daily_email_uses_the_site_design_tokens():
    out = get_html_template(
        create_job_card(_job(), index=1),
        "ada@lovelace.dev",
        "Frontend Developer",
        "Berlin",
    )

    # Precision blue + ink + warm off-white surface, Geist typography.
    assert "#006BD2" in out
    assert "#14110F" in out
    assert "#FDFBF9" in out
    assert "Geist" in out
    # No rounded corners, no blurred shadows, no legacy purple soft-UI.
    assert "border-radius" not in out
    assert "box-shadow" not in out
    assert "radial-gradient" not in out
    assert "#6366f1" not in out
    assert "#4f46e5" not in out


def test_job_card_escapes_untrusted_fields_and_keeps_index():
    job = _job(
        title='<script>alert("x")</script>',
        company="Acme & Co",
        location="Berlin <b>",
        link="https://x.test/jobs?a=1&b=2",
    )

    card = create_job_card(job, index=3)

    assert ">03</p>" in card
    assert "&lt;script&gt;" in card
    assert "<script>" not in card
    assert "Acme &amp; Co" in card
    assert "Berlin &lt;b&gt;" in card
    assert 'href="https://x.test/jobs?a=1&amp;b=2"' in card
    assert "View job" in card


def test_unsubscribe_link_url_encodes_user_params():
    out = get_html_template(
        create_job_card(_job()),
        "a+b@x.dev",
        "R&D / Dev",
        "Berlin, DE",
    )

    assert (
        "unsubscribe/process?email=a%2Bb%40x.dev"
        "&amp;position=R%26D+%2F+Dev"
        "&amp;location=Berlin%2C+DE"
    ) in out


def test_welcome_email_is_on_brand_and_keeps_the_confirm_cta():
    out = get_welcome_message(
        "https://api.yourjobfinder.website/confirm/tok?x=1&y=2"
    )

    assert (
        'href="https://api.yourjobfinder.website/confirm/tok?x=1&amp;y=2"'
    ) in out
    assert "Confirm email" in out
    assert "#006BD2" in out
    assert "#101631" in out  # night hero stage
    assert "Your job search on autopilot." in out
    assert "border-radius" not in out
    assert "radial-gradient" not in out
    assert "#6366f1" not in out


def test_welcome_is_hero_criteria_cta_footer_only():
    out = get_welcome_message("https://api.yourjobfinder.website/confirm/tok")

    criteria_at = out.index("Your criteria")
    cta_at = out.index("Confirm email", criteria_at)

    # The hero leads with the confirm instruction, then criteria and the CTA.
    assert "Confirm your email to start job search." in out
    assert "Monitoring started" not in out
    assert criteria_at < cta_at
    # The old heading and CTA-led band are gone.
    assert "What powers matching" not in out
    assert "Confirm your email to start matching" not in out
    assert "One step left" not in out
    # The hero subline is gone; the headline leads straight into the criteria.
    assert "We now monitor" not in out
    assert "No spam" not in out
    # How it works and its step cards are gone.
    assert "How it works" not in out
    assert "Set your preferences" not in out
    assert "Principles and what" not in out
    assert "Your control" not in out


def test_daily_email_is_lean():
    out = get_html_template(
        create_job_card(_job(), index=1),
        "ada@lovelace.dev",
        "Frontend Developer",
        "Berlin",
    )

    assert "Why you got these" not in out
    # No greeting paragraph between the hero and the first card.
    assert "A short list" not in out
    assert "Curated matches" in out
    assert "Your job search on autopilot." in out
    assert "One email a day" not in out


def test_action_emails_carry_the_site_cta_and_brand():
    login = get_login_message("https://api.yourjobfinder.website/auth/tok")
    assert 'href="https://api.yourjobfinder.website/auth/tok"' in login
    assert "Open my dashboard" in login
    assert "#006BD2" in login
    assert "border-radius" not in login
    assert "Your job search on autopilot." in login
    assert "One email a day" not in login
    assert "Sign in" not in login  # no badge above the headline

    nudge = get_signup_nudge_message()
    assert 'href="https://yourjobfinder.website"' in nudge
    assert "Set up a search profile" in nudge
    assert "job-alert subscription" not in nudge
    assert "Set up job alerts" not in nudge
    assert "#006BD2" in nudge
    assert "Your job search on autopilot." in nudge
    assert "One email a day" not in nudge
    assert "Hello" not in nudge  # no badge above the headline


def test_notify_jobs_numbers_cards_and_subject_counts_matches():
    from unittest.mock import patch

    import notifications

    jobs = [
        _job(title="Role A", link="https://x/1", date_posted="2026-12-30"),
        _job(title="Role B", link="https://x/2", date_posted="2026-12-29"),
    ]
    with patch.object(notifications, "send_email") as mail:
        notifications.notify_jobs(jobs, "ada@x.dev", "Dev", "Berlin")

    body, subject, to = mail.call_args.args
    assert subject == "2 new matches for Dev"
    assert to == "ada@x.dev"
    assert ">01</p>" in body and ">02</p>" in body

    with patch.object(notifications, "send_email") as mail:
        notifications.notify_jobs(jobs[:1], "ada@x.dev", "Dev", "Berlin")
    assert mail.call_args.args[1] == "1 new match for Dev"
