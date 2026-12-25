"""Bounded retry delays shared by speech providers and subtitle batches."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math


@dataclass(frozen=True)
class SpeechRequestBudget:
    max_attempts: int
    max_concurrency: int
    split_on_interrupted: bool = False


_request_budget = ContextVar("speech_request_budget", default=None)


def current_speech_budget():
    return _request_budget.get()


@contextmanager
def speech_request_budget(*, max_attempts=1, max_concurrency=1, split_on_interrupted=False):
    """Let the batch own retries and divide its request limit between workers."""
    budget = SpeechRequestBudget(max(1, max_attempts), max(1, max_concurrency), bool(split_on_interrupted))
    token = _request_budget.set(budget)
    try:
        yield
    finally:
        _request_budget.reset(token)


def retry_after_seconds(value, *, now=None):
    """Parse HTTP Retry-After seconds or dates without shortening server waits."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            seconds = (deadline - (now or datetime.now(timezone.utc))).total_seconds()
        except (TypeError, ValueError, AttributeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


@dataclass(frozen=True)
class VoiceRetryPolicy:
    max_attempts: int = 3
    connection_delay: float = 0.4
    rate_limit_delay: float = 3.0
    failure_threshold: int = 4
    recovery_probes: int = 2
    max_automatic_wait: float = 60.0

    def delay(self, error, attempt):
        if getattr(error, "failure_kind", "") == "no_audio":
            return 0.0
        base = (
            self.rate_limit_delay
            if getattr(error, "failure_kind", "") == "rate_limit"
            else self.connection_delay
        )
        server_wait = getattr(error, "retry_after", None)
        return max(base * (2 ** max(0, attempt - 1)), server_wait or 0.0)
