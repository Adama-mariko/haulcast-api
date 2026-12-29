"""Builds the trip plan and the corridor forecast from routes, weather and risk rules."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from math import ceil

from ..errors import DepartureOutOfRange
from .cities import describe_places
from .demo_weather import demo_forecasts
from .geo import LonLat, simplify
from .recommendation import RouteScore, recommend
from .risk import Risk, assess
from .routing import Route, find_routes
from .sampling import WeatherGrid, checkpoint_miles, covered_miles, weather_grid
from .weather import Forecasts, fetch_forecasts
from .zones import time_zone_at

FORECAST_HOURS = 48
FORECAST_DAYS = 15
GEOMETRY_TOLERANCE_DEGREES = 0.002


@dataclass(frozen=True)
class Trip:
    origin: LonLat
    destination: LonLat
    origin_label: str
    destination_label: str
    departure_local: datetime
    """Wall-clock time at the origin, without a time zone."""
    load_lb: int
    interval_miles: int
    demo_weather: str | None = None
    """A scenario of invented weather, only when the request asks for one."""


@dataclass(frozen=True)
class TripWeather:
    routes: list[Route]
    grid: WeatherGrid
    forecasts: Forecasts
    departure: datetime


def _departure(trip: Trip) -> datetime:
    zone = time_zone_at(trip.origin)
    now = datetime.now(UTC)
    departure = trip.departure_local.replace(tzinfo=zone).astimezone(UTC)
    if departure < now - timedelta(hours=1):
        raise DepartureOutOfRange("This departure time has already passed at the origin. Pick a later one.")
    latest = now + timedelta(hours=FORECAST_HOURS)
    if departure > latest:
        local = latest.astimezone(zone)
        local = local.replace(minute=local.minute // 15 * 15)
        raise DepartureOutOfRange(
            f"This departure is beyond our {FORECAST_HOURS}-hour forecast.", local.strftime("%Y-%m-%dT%H:%M")
        )
    return departure


def _forecast_dates(trip: Trip, routes: list[Route]) -> tuple[date, date]:
    """UTC days covering the trip and the slider, whatever the departure hour, so any hour is cached."""
    # A day of departure hours, up to 8 hours behind UTC, then the drive and the last hour's total.
    hours = 24 + 8 + max(FORECAST_HOURS, *(route.path.duration / 3600 for route in routes)) + 2
    start = trip.departure_local.date()
    end = start + timedelta(days=ceil(hours / 24) - 1)
    return start, min(end, datetime.now(UTC).date() + timedelta(days=FORECAST_DAYS))


def _load(trip: Trip) -> TripWeather:
    """Everything the plan and the heatmap share, so the second one finds its forecasts in the cache."""
    departure = _departure(trip)
    routes = find_routes(trip.origin, trip.destination)
    grid = weather_grid(routes)
    if trip.demo_weather:
        hours = max(FORECAST_HOURS, *(route.path.duration / 3600 for route in routes))
        forecasts = demo_forecasts(trip.demo_weather, routes, grid, departure, hours)
    else:
        forecasts = fetch_forecasts(grid.points, *_forecast_dates(trip, routes))
    return TripWeather(routes, grid, forecasts, departure)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _whole_minutes(seconds: float) -> int:
    """Durations and ETAs share this rounding, so departure plus duration always equals arrival."""
    return round(seconds / 60) * 60


def _build_route(route: Route, trip: Trip, weather: TripWeather) -> tuple[dict, RouteScore]:
    miles = checkpoint_miles(route.path.length, trip.interval_miles)
    points = [route.path.at(mile) for mile in miles]
    names = describe_places([point.coordinates for point in points])
    names[0], names[-1] = trip.origin_label, trip.destination_label

    miles_by_level = dict.fromkeys(Risk, 0.0)
    checkpoints = []
    for point, near, covered in zip(points, names, covered_miles(miles), strict=True):
        eta = weather.departure + timedelta(seconds=_whole_minutes(point.second))
        conditions = weather.forecasts.by_point[weather.grid.snap(point.coordinates)].at(eta.timestamp())
        assessment = assess(conditions, trip.load_lb)
        miles_by_level[assessment.level] += covered
        checkpoints.append(
            {
                "mile": round(point.mile, 1),
                "lat": round(point.lat, 5),
                "lon": round(point.lon, 5),
                "near": near,
                "eta": _iso(eta),
                "timeZone": time_zone_at(point.coordinates).key,
                "windMph": round(conditions.wind_mph, 1),
                "rainInHr": round(conditions.rain_in_hr, 3),
                "snowInHr": round(conditions.snow_in_hr, 2),
                "level": assessment.level,
                "reason": assessment.reason,
            }
        )
    average = sum(level * miles for level, miles in miles_by_level.items()) / route.path.length
    duration = _whole_minutes(route.path.duration)
    data = {
        "id": route.id,
        "name": route.name,
        "distanceMiles": round(route.path.length, 1),
        "durationSeconds": duration,
        "geometry": [
            (round(lon, 5), round(lat, 5))
            for lon, lat in simplify(route.path.coordinates, GEOMETRY_TOLERANCE_DEGREES)
        ],
        "milesByLevel": {str(int(level)): round(miles, 1) for level, miles in miles_by_level.items()},
        "averageRisk": round(average, 3),
        "checkpoints": checkpoints,
    }
    return data, RouteScore(route.id, miles_by_level, average, duration)


def plan_trip(trip: Trip) -> dict:
    weather = _load(trip)
    built = [_build_route(route, trip, weather) for route in weather.routes]
    recommendation = recommend([score for _, score in built])
    outdated_since = weather.forecasts.outdated_since
    return {
        "departure": _iso(weather.departure),
        "routes": [data for data, _ in built],
        "recommendedRouteId": recommendation.route_id,
        "recommendationReason": recommendation.reason,
        # Invented weather has no horizon.
        "forecastWindowEnd": None
        if trip.demo_weather
        else _iso(datetime.now(UTC) + timedelta(hours=FORECAST_HOURS)),
        "weatherOutdatedSince": _iso(outdated_since) if outdated_since else None,
    }


def corridor_forecast(trip: Trip) -> dict:
    """Weather around the routes for each hour from 0 to 48 after departure."""
    weather = _load(trip)
    nodes = weather.grid.nodes
    start = weather.departure.timestamp()
    hours = [
        [weather.forecasts.by_point[node].at(start + hour * 3600) for node in nodes]
        for hour in range(FORECAST_HOURS + 1)
    ]
    return {
        "nodes": [{"lon": lon, "lat": lat} for lon, lat in nodes],
        "spacingMiles": round(weather.grid.node_spacing_miles, 2),
        "windMph": [[round(w.wind_mph, 1) for w in hour] for hour in hours],
        "rainInHr": [[round(w.rain_in_hr, 3) for w in hour] for hour in hours],
        "snowInHr": [[round(w.snow_in_hr, 2) for w in hour] for hour in hours],
        "level": [[assess(w, trip.load_lb).level for w in hour] for hour in hours],
    }
