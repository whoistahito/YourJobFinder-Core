from db.models import (
    User, SentEmail, Skill, Experience, Education, UserSession, SearchProfileAlias,
)
from extension import db
from sqlalchemy import func
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import uuid

SESSION_COOKIE_NAME = "yjf_session"
SESSION_TTL_DAYS = 30
SESSION_MAX_AGE = 30 * 24 * 60 * 60


def _utcnow() -> datetime:
    # naive UTC so comparisons match the naive DateTime column
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class SessionManager:
    def create_session(self, email):
        normalized = (email or "").strip().lower()
        raw = secrets.token_urlsafe(32)
        created = _utcnow()
        db.session.add(UserSession(
            token_hash=_hash_token(raw),
            email=normalized,
            created_at=created,
            expires_at=created + timedelta(days=SESSION_TTL_DAYS),
        ))
        db.session.commit()
        return raw

    def get_session(self, raw_token):
        if not raw_token:
            return None
        row = UserSession.query.filter_by(token_hash=_hash_token(raw_token)).first()
        if row is None:
            return None
        if row.expires_at <= _utcnow():
            db.session.delete(row)
            db.session.commit()
            return None
        return row

    def delete_session(self, raw_token):
        if not raw_token:
            return False
        row = UserSession.query.filter_by(token_hash=_hash_token(raw_token)).first()
        if row is None:
            return False
        db.session.delete(row)
        db.session.commit()
        return True

    def delete_sessions_for_email(self, email):
        normalized = (email or "").strip().lower()
        count = (UserSession.query
                 .filter(func.lower(UserSession.email) == normalized)
                 .delete(synchronize_session=False))
        db.session.commit()
        return count


class UserManager:
    def add_user(self, email, position, location, job_type, country_code=None, skills=None, experience=None, education=None):
        token = str(uuid.uuid4())
        user = User(email=email, position=position, location=location, job_type=job_type, country_code=country_code, confirmation_token=token)
        if skills:
            for s in skills:
                user.skills.append(Skill(skill=s))
        if experience:
            for e in experience:
                user.experiences.append(Experience(experience=e))
        if education:
            for ed in education:
                user.educations.append(Education(education=ed))

        if not self.user_exists(email, position, location):
            db.session.add(user)
            db.session.commit()
            return user
        return None

    def delete_user(self, email, position, location):
        user = self.user_exists(email=email, position=position, location=location)
        if user:
            db.session.delete(user)
            db.session.commit()

    def user_exists(self, email, position, location):
        return (User.query
                .filter_by(email=email, position=position, location=location).one_or_none())

    def get_user(self, user_id: str):
        """Look up a user by primary key (dashboard API), or None."""
        return User.query.filter_by(id=user_id).first() if user_id else None

    def get_new_users(self):
        return User.query.filter_by(is_new=True).all()

    def mark_user_as_not_new(self, email, position, location):
        user = self.user_exists(email=email, position=position, location=location)
        if user:
            user.is_new = False
            db.session.commit()

    def get_all_users(self):
        return User.query.all()

    def confirm_user(self, token):
        user = User.query.filter_by(confirmation_token=token).first()
        if user:
            user.is_confirmed = True
            user.confirmation_token = None
            db.session.commit()
            return user
        return None

    def find_users_by_email(self, email):
        """All subscriptions for an email, newest first (emails are not unique)."""
        return (User.query
                .filter(func.lower(User.email) == (email or '').strip().lower())
                .order_by(User.created_at.desc())
                .all())

    def set_login_token(self, user_id, token, expires_at):
        user = self.get_user(user_id)
        if not user:
            return None
        user.login_token = token
        user.login_token_expires_at = expires_at
        db.session.commit()
        return user

    def consume_login_token(self, token):
        """Single magic-link use: valid+unexpired row is cleared and returned."""
        user = User.query.filter_by(login_token=token).one_or_none()
        if not user:
            return None
        valid = user.login_token_expires_at is not None and user.login_token_expires_at >= _utcnow()
        user.login_token = None
        user.login_token_expires_at = None
        db.session.commit()
        return user if valid else None

    def get_confirmed_users(self):
        return User.query.filter_by(is_confirmed=True).all()

    def get_notified_users(self):
        """Confirmed, active users whose digest is not paused."""
        return User.query.filter_by(
            is_confirmed=True, is_active=True, digest_paused=False
        ).all()

    def set_user_active(self, user_id, active):
        """Set a user's digest eligibility; returns the user or None."""
        user = self.get_user(user_id)
        if not user:
            return None
        target = bool(active)
        if user.is_active != target:
            user.is_active = target
            db.session.commit()
        return user

    def set_digest_paused(self, user_id, paused):
        """Set a user's digest pause; returns the user or None."""
        user = self.get_user(user_id)
        if not user:
            return None
        target = bool(paused)
        if user.digest_paused != target:
            user.digest_paused = target
            db.session.commit()
        return user

    def get_account_profiles(self, email):
        """All Search Profiles sharing an email, newest first."""
        return self.find_users_by_email(email)

    def profile_collision_exists(self, email, position, location, exclude_user_id=None):
        query = User.query.filter(
            func.lower(User.email) == (email or "").strip().lower(),
            User.position == position,
            User.location == location,
        )
        if exclude_user_id is not None:
            query = query.filter(User.id != exclude_user_id)
        return query.first() is not None

    def update_profile(self, user_id, *, position, location, job_type,
                       country_code=None, skills=None, experiences=None,
                       educations=None):
        """Persist edited Search Profile fields; re-key history on role/location change."""
        user = self.get_user(user_id)
        if user is None:
            return None
        old_position, old_location = user.position, user.location
        user.position = position
        user.location = location
        user.job_type = job_type
        user.country_code = country_code
        if skills is not None:
            user.skills = [Skill(skill=s) for s in skills]
        if experiences is not None:
            user.experiences = [Experience(experience=e) for e in experiences]
        if educations is not None:
            user.educations = [Education(education=e) for e in educations]

        if old_position != position or old_location != location:
            self._rekey_sent_email(user.email, old_position, old_location, position, location)
            self._record_alias(user, old_position, old_location)

        db.session.commit()
        return user

    def _rekey_sent_email(self, email, old_position, old_location,
                          new_position, new_location):
        rows = SentEmail.query.filter_by(
            email=email, position=old_position, location=old_location
        ).all()
        for row in rows:
            target = SentEmail.query.filter_by(
                email=email, job_url=row.job_url,
                position=new_position, location=new_location,
            ).first()
            if target is not None:
                db.session.delete(row)
            else:
                row.position = new_position
                row.location = new_location

    def _record_alias(self, user, old_position, old_location):
        normalized = (user.email or "").strip().lower()
        existing = SearchProfileAlias.query.filter(
            func.lower(SearchProfileAlias.email) == normalized,
            SearchProfileAlias.position == old_position,
            SearchProfileAlias.location == old_location,
        ).first()
        if existing is not None:
            existing.user_id = user.id
            return
        db.session.add(SearchProfileAlias(
            user_id=user.id,
            email=user.email,
            position=old_position,
            location=old_location,
            created_at=_utcnow(),
        ))

    def resolve_profile(self, email, position, location):
        """Resolve a legacy (email, position, location) triple, live profile first."""
        normalized = (email or "").strip().lower()
        live = (User.query
                .filter(func.lower(User.email) == normalized,
                        User.position == position,
                        User.location == location)
                .order_by(User.created_at.desc())
                .first())
        if live is not None:
            return live
        alias = (SearchProfileAlias.query
                 .filter(func.lower(SearchProfileAlias.email) == normalized,
                         SearchProfileAlias.position == position,
                         SearchProfileAlias.location == location)
                 .order_by(SearchProfileAlias.created_at.desc())
                 .first())
        if alias is None:
            return None
        return self.get_user(alias.user_id)

    def delete_profile(self, user_id):
        """Delete a Search Profile and its children/aliases; returns its email."""
        user = self.get_user(user_id)
        if user is None:
            return None
        email = user.email
        db.session.delete(user)
        db.session.commit()
        return email


class UserEmailManager:
    def add_sent_email(self, email, job_url, position, location):
        user = SentEmail(email=email, job_url=job_url, position=position, location=location, sent_at=_utcnow())
        db.session.add(user)
        db.session.commit()

    def is_sent(self, email, job_url, position, location):
        return SentEmail.query.filter_by(email=email, job_url=job_url, position=position,
                                         location=location).count() > 0

    def get_sent_urls(self, email, position, location):
        """All SentEmail job URLs for one Search Profile triple, in one query."""
        rows = (db.session.query(SentEmail.job_url)
                .filter_by(email=email, position=position, location=location)
                .all())
        return frozenset(url for (url,) in rows)
