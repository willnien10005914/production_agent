from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

UTC = timezone.utc


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_iso(dt: datetime) -> str:
    """Canonical fixed-width UTC ISO string; lexicographic order == chronological order."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "+00:00"


def parse_time(value: str) -> datetime:
    """Parse an ISO 8601 timestamp. Timezone is REQUIRED (naive timestamps are rejected)."""
    if not isinstance(value, str) or not value:
        raise ValueError("timestamp must be a non-empty ISO 8601 string")
    s = value.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f"invalid ISO 8601 timestamp: {value!r}") from exc
    if dt.tzinfo is None:
        raise ValueError(f"timestamp must include a timezone offset: {value!r}")
    return dt.astimezone(UTC)


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:16]}"


def window_from_hours(hours: float, end: datetime | None = None) -> tuple[str, str]:
    end = end or utc_now()
    return to_iso(end - timedelta(hours=hours)), to_iso(end)
