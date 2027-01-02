"""Daily digest pipeline orchestration.

The work is split into three cooperating stages so a slow profile no longer
blocks the next profile's paced Google search:

- one search producer, because the Google scraper is globally rate-limited
  (60s between calls); it calls `find_jobs` once per unique search key and
  feeds every profile sharing that result;
- a bounded profile pool that filters already-sent jobs, matches candidates
  through a shared bounded matcher pool, and sends each profile's Digest;
- the caller's/main thread, which snapshots profiles up front and persists
  outcomes as profile futures complete.

Workers never touch the database: DB sessions stay on the main thread, which
keeps SQLite tests and production connection use simple and serialized.
"""
from __future__ import annotations

import os
import queue
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from domain.job_posting import JobPostingModel
from job_matching.job_matching_models import UserProfile
from logger_utils import create_logger

logger = create_logger("notifications")

DEFAULT_PROFILE_WORKERS = 4
MAX_PROFILE_WORKERS = 16
DEFAULT_JOB_MATCH_WORKERS = 4
MAX_JOB_MATCH_WORKERS = 16
JOB_MATCH_THRESHOLD = 0.35


def profile_workers_from_env() -> int:
    return _env_worker_count(
        "DIGEST_PROFILE_WORKERS", DEFAULT_PROFILE_WORKERS, MAX_PROFILE_WORKERS
    )


def job_match_workers_from_env() -> int:
    return _env_worker_count(
        "JOB_MATCH_WORKERS", DEFAULT_JOB_MATCH_WORKERS, MAX_JOB_MATCH_WORKERS
    )


def _env_worker_count(name: str, default: int, ceiling: int) -> int:
    raw = os.environ.get(name)
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(1, min(ceiling, value))


@dataclass(frozen=True)
class ProfileTask:
    """Immutable per-run snapshot of one eligible Search Profile."""

    user_id: str
    email: str
    position: str
    location: str
    job_type: str
    country_code: Optional[str]
    profile: Optional[UserProfile]
    sent_urls: frozenset[str]

    @property
    def search_key(self) -> tuple[str, str, Optional[str]]:
        # Matches the per-run cache key used by find_jobs(). job_type is not
        # part of the scraper query.
        return (self.position, self.location, self.country_code)


@dataclass(frozen=True)
class ProfileOutcome:
    """Network/composition result for one profile, ready for main-thread DB writes."""

    task: ProfileTask
    matched: tuple[tuple[JobPostingModel, Optional[int]], ...]


def select_matches_from_scores(
    candidates: Sequence[JobPostingModel],
    scores: dict[int, float | Exception],
    *,
    threshold: float = JOB_MATCH_THRESHOLD,
    email: Optional[str] = None,
) -> list[tuple[JobPostingModel, Optional[int]]]:
    """Apply threshold and fail-open rules to matcher results, preserving order."""
    who = f" for {email}" if email else ""
    matched: list[tuple[JobPostingModel, Optional[int]]] = []
    for i, job in enumerate(candidates):
        score_value = None
        if i in scores:
            result = scores[i]
            if isinstance(result, Exception):
                logger.exception(
                    f"Job matching failed for '{job.title}': {result} — including job anyway"
                )
            elif result < threshold:
                logger.info(
                    f"Skipping '{job.title}'{who} "
                    f"— match score {result:.2f} < threshold {threshold}"
                )
                continue
            else:
                logger.info(
                    f"'{job.title}' passed match filter{who} "
                    f"— score {result:.2f}"
                )
                score_value = int(round(result * 100))
        matched.append((job, score_value))
    return matched


def match_jobs_concurrently(
    candidates: Sequence[JobPostingModel],
    user_profile: Optional[UserProfile],
    *,
    match_fn: Callable[[str, UserProfile], float],
    executor: Optional[ThreadPoolExecutor] = None,
    workers: int = DEFAULT_JOB_MATCH_WORKERS,
) -> dict[int, float | Exception]:
    """Score matchable jobs in parallel.

    Returns {candidate_index: float | Exception}. Only jobs with a description
    and a non-empty user profile are submitted. Passing a shared executor lets
    the caller cap matcher concurrency across profiles as well as within one.
    """
    if not user_profile:
        return {}
    matchable = [(i, job) for i, job in enumerate(candidates) if job.description]
    if not matchable:
        return {}

    results: dict[int, float | Exception] = {}

    def collect(pool: ThreadPoolExecutor) -> None:
        futures = {
            pool.submit(match_fn, job.description, user_profile): (i, job)
            for i, job in matchable
        }
        for future in futures:
            i, job = futures[future]
            try:
                logger.info(f"Matching: {job.title}")
                results[i] = future.result()
            except Exception as e:
                results[i] = e

    if executor is not None:
        collect(executor)
    else:
        with ThreadPoolExecutor(
            max_workers=min(max(1, workers), len(matchable)),
            thread_name_prefix="digest-match",
        ) as pool:
            collect(pool)
    return results


def select_matches(
    candidates: Sequence[JobPostingModel],
    user_profile: Optional[UserProfile],
    *,
    match_fn: Callable[[str, UserProfile], float],
    threshold: float = JOB_MATCH_THRESHOLD,
    executor: Optional[ThreadPoolExecutor] = None,
    workers: int = DEFAULT_JOB_MATCH_WORKERS,
    email: Optional[str] = None,
) -> list[tuple[JobPostingModel, Optional[int]]]:
    scores = match_jobs_concurrently(
        candidates,
        user_profile,
        match_fn=match_fn,
        executor=executor,
        workers=workers,
    )
    return select_matches_from_scores(
        candidates, scores, threshold=threshold, email=email
    )


class DailyDigestPipeline:
    """Bounded, overlap-safe orchestration of the daily Digest pass."""

    def __init__(
        self,
        *,
        find_jobs: Callable[..., list[JobPostingModel]],
        match_fn: Callable[[str, UserProfile], float],
        notify_jobs: Callable[..., None],
        match_workers: int = DEFAULT_JOB_MATCH_WORKERS,
        profile_workers: int = DEFAULT_PROFILE_WORKERS,
        threshold: float = JOB_MATCH_THRESHOLD,
    ):
        self._find_jobs = find_jobs
        self._match_fn = match_fn
        self._notify_jobs = notify_jobs
        self._match_workers = max(1, min(MAX_JOB_MATCH_WORKERS, match_workers))
        self._profile_workers = max(1, min(MAX_PROFILE_WORKERS, profile_workers))
        self._threshold = threshold

    def run(
        self,
        tasks: Sequence[ProfileTask],
        *,
        on_outcome: Optional[Callable[[ProfileOutcome], None]] = None,
    ) -> None:
        """Run every profile task, calling on_outcome on the caller's thread.

        The search producer, profile pool and matcher pool are shut down before
        return. A failure in one profile or one search does not stop the rest.
        """
        if not tasks:
            return

        groups: dict[tuple, list[ProfileTask]] = {}
        for task in tasks:
            groups.setdefault(task.search_key, []).append(task)

        profile_workers = min(self._profile_workers, len(tasks))
        completed: "queue.Queue[Optional[tuple[ProfileTask, object]]]" = queue.Queue()

        search_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="digest-search"
        )
        profile_executor = ThreadPoolExecutor(
            max_workers=profile_workers, thread_name_prefix="digest-profile"
        )
        match_executor = ThreadPoolExecutor(
            max_workers=self._match_workers, thread_name_prefix="digest-match"
        )

        def produce() -> None:
            try:
                for group in groups.values():
                    found_jobs = self._search_for(group[0])
                    for task in group:
                        future = profile_executor.submit(
                            self._run_profile, task, found_jobs, match_executor
                        )
                        completed.put((task, future))
            finally:
                completed.put(None)

        producer = search_executor.submit(produce)
        try:
            while True:
                item = completed.get()
                if item is None:
                    break
                task, future = item
                try:
                    outcome = future.result()
                except Exception as e:
                    logger.exception(f"notify_user failed for {task.email}: {e}")
                    continue
                if outcome.matched and on_outcome is not None:
                    try:
                        on_outcome(outcome)
                    except Exception as e:
                        logger.exception(
                            f"Persisting digest result failed for {task.email}: {e}"
                        )
            # Surface an unexpected producer failure after all submitted
            # profile futures have been consumed.
            producer.result()
        finally:
            search_executor.shutdown(wait=True)
            profile_executor.shutdown(wait=True)
            match_executor.shutdown(wait=True)

    def _search_for(self, task: ProfileTask) -> list[JobPostingModel]:
        try:
            return self._find_jobs(
                task.position,
                task.location,
                task.job_type,
                country_code=task.country_code,
                cache=None,
            )
        except Exception as e:
            logger.error(
                f"Search failed for {task.position!r} in {task.location!r}: {e}"
            )
            return []

    def _run_profile(
        self,
        task: ProfileTask,
        found_jobs: list[JobPostingModel],
        match_executor: ThreadPoolExecutor,
    ) -> ProfileOutcome:
        started = time.monotonic()
        try:
            if not found_jobs:
                logger.error("No jobs found based on the criteria.")
                return ProfileOutcome(task, ())

            candidates = [
                job for job in found_jobs
                if str(job.link) not in task.sent_urls
            ]
            matched = select_matches(
                candidates,
                task.profile,
                match_fn=self._match_fn,
                threshold=self._threshold,
                executor=match_executor,
                workers=self._match_workers,
                email=task.email,
            )
            if not matched:
                return ProfileOutcome(task, ())

            self._notify_jobs(
                [job for job, _ in matched],
                task.email,
                task.position,
                task.location,
                user_id=task.user_id,
            )
            return ProfileOutcome(task, tuple(matched))
        finally:
            logger.info(
                f"notify_user finished for {task.email} in {time.monotonic() - started:.1f}s"
            )
