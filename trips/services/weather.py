"""Hourly forecasts from Open-Meteo.

The free plan counts locations, not calls: 600 a minute and 5,000 an hour. Points are therefore rounded to
a grid, shared between routes and the heatmap, asked for in one call and kept for an hour.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from django.conf import settings
from django.core.cache import cache

from ..errors import DepartureOutOfRange, ServiceBusy, WeatherUnavailable
from .geo import LonLat
from .http import get_json
from .risk import Weather

logger = logging.getLogger(__name__)
HOUR = 3600
FRESH_SECONDS = HOUR
# Older forecasts are only shown, with their time, while the live service refuses to answer.
KEEP_SECONDS = 24 * HOUR
PAUSE_SECONDS = 60
PAUSED = "weather:paused"

BUSY_MESSAGE = "Weather service limit reached. Try again in a few minutes."
DOWN_MESSAGE = "The weather service is not answering, so the risk can't be checked. Try again in a minute."


@dataclass(frozen=True)
class PointForecast:
    first_hour: int
    """Unix time of the first value."""
    wind_mph: list[float | None]
    rain_in: list[float | None]
    snow_in: list[float | None]

    def at(self, timestamp: float) -> Weather:
        """Wind is a value on the hour, so it is interpolated. Rain and snow are totals of the hour
        before their timestamp, so the hour being driven is the next one listed.

        Rounded as displayed, so the risk always matches the numbers on screen."""
        position = (timestamp - self.first_hour) / HOUR
        hour = int(position)
        if position < 0 or hour + 1 >= len(self.wind_mph):
            raise DepartureOutOfRange(
                "The forecast does not reach the end of this trip. Pick an earlier departure."
            )
        values = (
            self.wind_mph[hour],
            self.wind_mph[hour + 1],
            self.rain_in[hour + 1],
            self.snow_in[hour + 1],
        )
        # The last forecast day reports missing wind next to 0 rain. Unknown must never pass for calm.
        if None in values:
            raise DepartureOutOfRange(
                "The forecast does not reach the end of this trip. Pick an earlier departure."
            )
        wind, next_wind, rain, snow = values
        wind += (next_wind - wind) * (position - hour)
        return Weather(round(wind), round(rain, 2), round(snow, 1))


@dataclass(frozen=True)
class Forecasts:
    by_point: dict[LonLat, PointForecast]
    outdated_since: datetime | None
    """When the oldest forecast was fetched, if the live service could not refresh it."""


def _parse(place: dict) -> PointForecast:
    hourly = place["hourly"]
    # Open-Meteo splits rain into widespread rain and showers; the truck meets both.
    rain = [
        None if steady is None else steady + (showers or 0.0)
        for steady, showers in zip(hourly["rain"], hourly["showers"], strict=True)
    ]
    return PointForecast(hourly["time"][0], hourly["wind_speed_10m"], rain, hourly["snowfall"])


def _fetch(points: list[LonLat], start: date, end: date) -> dict[LonLat, PointForecast]:
    params = {
        "latitude": ",".join(f"{lat:g}" for _, lat in points),
        "longitude": ",".join(f"{lon:g}" for lon, _ in points),
        "hourly": "wind_speed_10m,rain,showers,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timeformat": "unixtime",
        "timezone": "GMT",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY
    data = get_json(
        settings.OPEN_METEO_URL, params, WeatherUnavailable, DOWN_MESSAGE, busy_message=BUSY_MESSAGE
    )
    places = data if isinstance(data, list) else [data]
    if len(places) != len(points):
        raise WeatherUnavailable(DOWN_MESSAGE)
    return {point: _parse(place) for point, place in zip(points, places, strict=True)}


def fetch_forecasts(points: Iterable[LonLat], start: date, end: date) -> Forecasts:
    """Forecasts for UTC days, with at most one call. Falls back to older ones if the service refuses."""
    keys = {point: f"weather:{point[0]:g}:{point[1]:g}:{start}:{end}" for point in points}
    cached = cache.get_many(keys.values())
    now = datetime.now(UTC)
    known = {point: cached[key] for point, key in keys.items() if key in cached}
    missing = [
        point
        for point in keys
        if point not in known or (now - known[point][0]).total_seconds() > FRESH_SECONDS
    ]
    if not missing:
        logger.info("Open-Meteo: 0 calls, 0 points sent, %d from cache", len(keys))
        return Forecasts({point: forecast for point, (_, forecast) in known.items()}, None)

    try:
        if cache.get(PAUSED):
            raise ServiceBusy(BUSY_MESSAGE)
        logger.info(
            "Open-Meteo: 1 call, %d points sent, %d from cache", len(missing), len(keys) - len(missing)
        )
        fetched = {point: (now, forecast) for point, forecast in _fetch(missing, start, end).items()}
    except (ServiceBusy, WeatherUnavailable) as error:
        if isinstance(error, ServiceBusy):
            cache.add(PAUSED, True, PAUSE_SECONDS)
        if len(known) < len(keys):
            raise
        since = min(time for time, _ in known.values())
        logger.warning("Open-Meteo refused: using forecasts from %s", since.isoformat(timespec="minutes"))
        return Forecasts({point: forecast for point, (_, forecast) in known.items()}, since)

    cache.set_many({keys[point]: entry for point, entry in fetched.items()}, KEEP_SECONDS)
    return Forecasts({point: forecast for point, (_, forecast) in (known | fetched).items()}, None)
