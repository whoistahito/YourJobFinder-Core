"""Repository port for MatchedJob persistence.

Domain owns the interface; infrastructure provides the implementation
(SqlAlchemyJobMatchRepository). Tests inject an in-memory fake.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from domain.matched_job import MatchedJob


class JobMatchRepository(ABC):
    @abstractmethod
    def list_for_user(self, user_id: str, since: Optional[datetime] = None) -> list[MatchedJob]:
        """Matches for the user; `since` (naive UTC) drops older rows when set."""
        raise NotImplementedError

    @abstractmethod
    def save(self, matched_job: MatchedJob) -> MatchedJob:
        """Persist a single match. Return the stored entity."""
        raise NotImplementedError

    @abstractmethod
    def update_status(self, user_id: str, match_id: int, status: str) -> Optional[MatchedJob]:
        """Update a user's match status; return the stored entity or None."""
        raise NotImplementedError

    @abstractmethod
    def delete_for_user(self, user_id: str) -> int:
        """Delete every match for a user; return the number removed."""
        raise NotImplementedError