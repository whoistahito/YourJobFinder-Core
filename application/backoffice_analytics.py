"""Read-only analytics queries behind the backoffice analytics page.

Requires a Flask app / SQLAlchemy session context (uses `db.session`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, or_, select

from db.models import Education, Experience, Skill, User
from extension import db

PAGE_SIZE = 50
VALID_STATES = ("all", "active", "inactive", "confirmed", "unconfirmed")


@dataclass(frozen=True)
class AnalyticsSummary:
    total_subscriptions: int
    unique_emails: int
    confirmed: int
    unconfirmed: int
    active: int
    inactive: int
    new_last_7_days: int
    new_last_30_days: int
    basic_only: int
    with_skills: int
    with_experience: int
    with_education: int
    with_any_extended: int
    with_all_three: int


@dataclass(frozen=True)
class AnalyticsUser:
    id: str
    email: str
    position: str
    location: str
    job_type: str
    country_code: str | None
    created_at: datetime
    is_confirmed: bool
    is_active: bool
    skills_count: int
    experiences_count: int
    educations_count: int


@dataclass(frozen=True)
class UsersPage:
    items: list[AnalyticsUser]
    total: int
    page: int
    per_page: int
    total_pages: int
    q: str
    state: str


def _naive_utc(value: datetime | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _sum_true(condition):
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _exists_for(model):
    return (
        select(model.id)
        .where(model.user_id == User.id)
        .correlate(User)
        .exists()
    )


def get_summary(now: datetime | None = None) -> AnalyticsSummary:
    reference = _naive_utc(now)
    cutoff_7 = reference - timedelta(days=7)
    cutoff_30 = reference - timedelta(days=30)

    has_skills = _exists_for(Skill)
    has_experience = _exists_for(Experience)
    has_education = _exists_for(Education)
    any_extended = or_(has_skills, has_experience, has_education)
    all_three = has_skills & has_experience & has_education

    statement = select(
        func.count(User.id).label("total_subscriptions"),
        func.count(func.distinct(func.lower(User.email))).label("unique_emails"),
        _sum_true(User.is_confirmed.is_(True)).label("confirmed"),
        _sum_true(User.is_confirmed.is_(False)).label("unconfirmed"),
        _sum_true(User.is_active.is_(True)).label("active"),
        _sum_true(User.is_active.is_(False)).label("inactive"),
        _sum_true(User.created_at >= cutoff_7).label("new_last_7_days"),
        _sum_true(User.created_at >= cutoff_30).label("new_last_30_days"),
        _sum_true(~any_extended).label("basic_only"),
        _sum_true(has_skills).label("with_skills"),
        _sum_true(has_experience).label("with_experience"),
        _sum_true(has_education).label("with_education"),
        _sum_true(any_extended).label("with_any_extended"),
        _sum_true(all_three).label("with_all_three"),
    )

    row = db.session.execute(statement).one()
    return AnalyticsSummary(
        total_subscriptions=int(row.total_subscriptions or 0),
        unique_emails=int(row.unique_emails or 0),
        confirmed=int(row.confirmed or 0),
        unconfirmed=int(row.unconfirmed or 0),
        active=int(row.active or 0),
        inactive=int(row.inactive or 0),
        new_last_7_days=int(row.new_last_7_days or 0),
        new_last_30_days=int(row.new_last_30_days or 0),
        basic_only=int(row.basic_only or 0),
        with_skills=int(row.with_skills or 0),
        with_experience=int(row.with_experience or 0),
        with_education=int(row.with_education or 0),
        with_any_extended=int(row.with_any_extended or 0),
        with_all_three=int(row.with_all_three or 0),
    )


def _parse_page(page) -> int:
    if isinstance(page, bool):
        return 1
    try:
        return int(page)
    except (TypeError, ValueError):
        return 1


def _parse_per_page(per_page) -> int:
    try:
        value = int(per_page)
    except (TypeError, ValueError):
        value = PAGE_SIZE
    return max(1, min(100, value))


def list_users(
    *,
    q: str = "",
    state: str = "all",
    page: int | str = 1,
    per_page: int = PAGE_SIZE,
) -> UsersPage:
    query = q.strip() if isinstance(q, str) else ""
    filter_state = state if state in VALID_STATES else "all"
    per_page_value = _parse_per_page(per_page)

    filters = []
    if filter_state == "active":
        filters.append(User.is_active.is_(True))
    elif filter_state == "inactive":
        filters.append(User.is_active.is_(False))
    elif filter_state == "confirmed":
        filters.append(User.is_confirmed.is_(True))
    elif filter_state == "unconfirmed":
        filters.append(User.is_confirmed.is_(False))

    escaped = (
        query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    if escaped:
        filters.append(User.email.ilike(f"%{escaped}%", escape="\\"))

    count_statement = select(func.count(User.id)).select_from(User)
    if filters:
        count_statement = count_statement.where(*filters)
    total = int(db.session.execute(count_statement).scalar_one() or 0)

    total_pages = max(1, (total + per_page_value - 1) // per_page_value)
    page_number = min(max(_parse_page(page), 1), total_pages)

    skills_count = (
        select(func.count(Skill.id))
        .where(Skill.user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )
    experiences_count = (
        select(func.count(Experience.id))
        .where(Experience.user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )
    educations_count = (
        select(func.count(Education.id))
        .where(Education.user_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )

    page_statement = select(
        User.id,
        User.email,
        User.position,
        User.location,
        User.job_type,
        User.country_code,
        User.created_at,
        User.is_confirmed,
        User.is_active,
        skills_count.label("skills_count"),
        experiences_count.label("experiences_count"),
        educations_count.label("educations_count"),
    )
    if filters:
        page_statement = page_statement.where(*filters)
    page_statement = (
        page_statement.order_by(User.created_at.desc(), User.id.desc())
        .limit(per_page_value)
        .offset((page_number - 1) * per_page_value)
    )

    rows = db.session.execute(page_statement).all()
    items = [
        AnalyticsUser(
            id=row.id,
            email=row.email,
            position=row.position,
            location=row.location,
            job_type=row.job_type,
            country_code=row.country_code,
            created_at=row.created_at,
            is_confirmed=bool(row.is_confirmed),
            is_active=bool(row.is_active),
            skills_count=int(row.skills_count or 0),
            experiences_count=int(row.experiences_count or 0),
            educations_count=int(row.educations_count or 0),
        )
        for row in rows
    ]

    return UsersPage(
        items=items,
        total=total,
        page=page_number,
        per_page=per_page_value,
        total_pages=total_pages,
        q=query,
        state=filter_state,
    )
