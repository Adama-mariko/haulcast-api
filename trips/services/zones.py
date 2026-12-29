"""IANA time zone at exact coordinates, from offline boundaries. Some counties differ from their state."""

from functools import cache
from zoneinfo import ZoneInfo

from timezonefinder import TimezoneFinder

from .geo import LonLat


@cache
def _finder() -> TimezoneFinder:
    return TimezoneFinder()


def time_zone_at(at: LonLat) -> ZoneInfo:
    return ZoneInfo(_finder().timezone_at(lng=at[0], lat=at[1]) or "UTC")
