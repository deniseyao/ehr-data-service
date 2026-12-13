"""Time helper shared by the pipeline and the API."""
from datetime import datetime, timezone


def now_utc():
    """Current time in UTC, without timezone, to the millisecond
    (the precision of the DATETIME(3) columns)."""
    dt = datetime.now(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)