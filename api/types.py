"""Shared field types for API responses."""
from datetime import datetime, timezone
from typing import Annotated

from pydantic import AfterValidator


def _mark_utc(value: datetime | None) -> datetime | None:
    """The database stores UTC without a timezone: mark it as UTC, so
    responses show it explicitly (e.g. 1965-11-15T11:22:41Z)."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


UTCDateTime = Annotated[datetime, AfterValidator(_mark_utc)]