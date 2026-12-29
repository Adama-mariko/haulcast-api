"""Invented weather that shows the risk rules on real roads, whatever the season.

Only used when a request asks for it. It replaces Open-Meteo and nothing else: ETAs, risk levels and the
recommendation are computed as usual.
"""

from dataclasses import dataclass
from datetime import datetime
from math import ceil

from .geo import LonLat, PathPoint, miles_between
from .routing import Route
from .sampling import WeatherGrid
from .weather import HOUR, Forecasts, PointForecast

STORM = "storm"
"""No Travel wind and some snow on the first route, Severe rain on the second."""
CLOSED = "closed"
"""No Travel wind on every route."""
SCENARIOS = (STORM, CLOSED)

CALM_WIND_MPH = 10.0
FULL_STRENGTH_HOURS = 4
FADE_HOURS = 8


@dataclass(frozen=True)
class Storm:
    center: LonLat
    radius_miles: float
    peak: float
    """Unix time when the truck reaches it."""
    wind_mph: float
    rain_in_hr: float
    snow_in_hr: float

    def strength(self, at: LonLat, timestamp: float) -> float:
        """1 around the center when the truck passes, fading with distance and time."""
        near = 2 - miles_between(self.center, at) / self.radius_miles
        soon = 1 - (abs(timestamp - self.peak) / HOUR - FULL_STRENGTH_HOURS) / FADE_HOURS
        return max(0.0, min(1.0, near)) * max(0.0, min(1.0, soon))


def _most_separate_point(route: Route, others: list[Route]) -> tuple[PathPoint, float]:
    """Where a storm can hit this route alone, and the distance to the closest other route."""
    roads = [point.coordinates for other in others for point in other.path.sample(other.path.length / 60)]
    if not roads:
        return route.path.at(route.path.length / 2), route.path.length / 4

    def separation(point: PathPoint) -> float:
        return min(miles_between(point.coordinates, road) for road in roads)

    point = max(route.path.sample(route.path.length / 60), key=separation)
    return point, separation(point)


def _storms(scenario: str, routes: list[Route], departure: datetime) -> list[Storm]:
    # The same wind is only Severe with 30,000 lb or less, which shows the load rule.
    conditions = (
        [(47.0, 0.0, 1.5), (20.0, 0.6, 0.0)] if scenario == STORM else [(60.0, 0.0, 0.0)] * len(routes)
    )
    storms = []
    for route, (wind, rain, snow) in zip(routes, conditions, strict=False):
        point, separation = _most_separate_point(route, [other for other in routes if other is not route])
        radius = min(separation / 2, route.path.length / 8)
        if scenario == CLOSED:
            radius = max(radius, route.path.length / 8)
        storms.append(
            Storm(point.coordinates, max(radius, 1.0), departure.timestamp() + point.second, wind, rain, snow)
        )
    return storms


def demo_forecasts(
    scenario: str, routes: list[Route], grid: WeatherGrid, departure: datetime, hours: float
) -> Forecasts:
    storms = _storms(scenario, routes, departure)
    first_hour = int(departure.timestamp()) // HOUR * HOUR
    times = [first_hour + hour * HOUR for hour in range(ceil(hours) + 3)]

    def forecast(at: LonLat) -> PointForecast:
        strengths = [[(storm, storm.strength(at, time)) for storm in storms] for time in times]
        wind = [
            max(CALM_WIND_MPH + (storm.wind_mph - CALM_WIND_MPH) * strength for storm, strength in hour)
            for hour in strengths
        ]
        rain = [max(storm.rain_in_hr * strength for storm, strength in hour) for hour in strengths]
        snow = [max(storm.snow_in_hr * strength for storm, strength in hour) for hour in strengths]
        return PointForecast(first_hour, wind, rain, snow)

    return Forecasts({point: forecast(point) for point in grid.points}, None)
