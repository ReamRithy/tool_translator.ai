"""Bounded retry delays shared by speech providers and subtitle batches."""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math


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
