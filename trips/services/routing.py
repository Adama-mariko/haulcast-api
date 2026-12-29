"""Three distinct routes from OSRM.

OSRM often returns a single route on long trips. The missing ones are requested through a point
placed to one side of the direct line, then cleaned: driving to that point usually means leaving
the highway and coming back the same way, and this detour is cut out.
"""

import logging
from dataclasses import dataclass
from itertools import accumulate
from math import cos, radians

from django.conf import settings
from django.core.cache import cache

from ..errors import RoutesUnavailable
from .cities import nearest_city
from .geo import LonLat, Path, ProximityIndex, miles_between
from .http import get_json

logger = logging.getLogger(__name__)
METERS_PER_MILE = 1609.344
CACHE_SECONDS = 6 * 3600
ROUTE_COUNT = 3

# Side offsets to try, as a share of the direct distance.
VIA_OFFSETS = (0.18, -0.18, 0.3, -0.3, 0.42, -0.42)
MAX_DETOUR = 1.4
LAST_RESORT_DETOUR = 2.0
MAX_OVERLAP = 0.75
SAME_ROAD_MILES = 1.5
REJOIN_MILES = 0.3


@dataclass(frozen=True)
class Road:
    path: Path
    miles_by_ref: dict[str, float]


@dataclass(frozen=True)
class Route:
    id: str
    name: str
    path: Path


def _road_ref(raw: str) -> str:
    """'US 40; I 70' becomes 'I-70': drivers know interstates best."""
    refs = [ref.strip() for ref in raw.split(";") if ref.strip()]
    refs.sort(key=lambda ref: (not ref.startswith("I "), not ref.startswith("US ")))
    return refs[0].replace(" ", "-", 1) if refs else ""


def _parse(route: dict) -> tuple[Road, int]:
    """Returns the road and the vertex where its first leg ends."""
    coordinates = [tuple(point) for point in route["geometry"]["coordinates"]]
    meters = [value for leg in route["legs"] for value in leg["annotation"]["distance"]]
    seconds = [value for leg in route["legs"] for value in leg["annotation"]["duration"]]
    if len(meters) != len(coordinates) - 1:
        raise RoutesUnavailable("The routing service returned an incomplete route. Try again in a minute.")
    path = Path(
        coordinates,
        [value / METERS_PER_MILE for value in accumulate(meters, initial=0.0)],
        list(accumulate(seconds, initial=0.0)),
    )
    refs: dict[str, float] = {}
    for leg in route["legs"]:
        for step in leg["steps"]:
            if ref := _road_ref(step.get("ref", "")):
                refs[ref] = refs.get(ref, 0.0) + step["distance"] / METERS_PER_MILE
    return Road(path, refs), len(route["legs"][0]["annotation"]["distance"])


def _request(points: list[LonLat], alternatives: int = 0) -> list[tuple[Road, int]]:
    route = ";".join(f"{lon:.5f},{lat:.5f}" for lon, lat in points)
    data = get_json(
        f"{settings.OSRM_URL}/route/v1/driving/{route}",
        {
            "overview": "full",
            "geometries": "geojson",
            "annotations": "distance,duration",
            "steps": "true",
            "continue_straight": "false",
            "alternatives": alternatives or "false",
        },
        RoutesUnavailable,
        "The routing service is not answering. Try again in a minute.",
        busy_message="Route service limit reached. Try again in a minute.",
        accept=(200, 400),
    )
    if data.get("code") != "Ok":
        return []
    return [_parse(found) for found in data["routes"]]


def trim_detour(path: Path, via_mile: float) -> Path:
    """Cuts the out-and-back around a via point, from where the path first rejoins itself."""
    window = min(150.0, path.length / 3)
    before = list(path.sample(0.2, max(0.0, via_mile - window), via_mile))
    after = list(path.sample(0.2, via_mile, min(path.length, via_mile + window)))
    index = ProximityIndex((p.coordinates for p in before), REJOIN_MILES, path.at(via_mile).lat)
    best = None
    for point in after:
        for i in index.candidates(point.coordinates):
            leaving = before[i]
            removed = point.mile - leaving.mile
            if (best is None or removed > best[1] - best[0]) and (
                miles_between(leaving.coordinates, point.coordinates) <= REJOIN_MILES
            ):
                best = (leaving.mile, point.mile)
    return path.without(*best) if best and best[1] - best[0] > 0.5 else path


def overlap(path: Path, other: Path) -> float:
    """Share of `path` that runs on the same road as `other`."""
    spacing = max(0.5, min(path.length, other.length) / 500)
    radius = max(SAME_ROAD_MILES, spacing)
    index = ProximityIndex((p.coordinates for p in other.sample(spacing)), radius, path.at(0).lat)
    samples = list(path.sample(spacing))
    return sum(any(True for _ in index.candidates(p.coordinates)) for p in samples) / len(samples)


def _via_point(origin: LonLat, destination: LonLat, offset: float) -> LonLat:
    """A point beside the middle of the direct line, `offset` of its length away."""
    lat = (origin[1] + destination[1]) / 2
    stretch = cos(radians(lat))
    dx, dy = (destination[0] - origin[0]) * stretch, destination[1] - origin[1]
    return ((origin[0] + destination[0]) / 2 - dy * offset / stretch, lat + dx * offset)


def _name(road: Road, others: list[Road]) -> str:
    """The two highways that best set this route apart, in driving order."""

    def distinct_miles(ref: str) -> float:
        miles = road.miles_by_ref[ref]
        return miles - 0.9 * min(miles, max((o.miles_by_ref.get(ref, 0.0) for o in others), default=0.0))

    minimum = road.path.length * 0.08
    main = [ref for ref, miles in road.miles_by_ref.items() if miles >= minimum]
    chosen = sorted(main, key=distinct_miles, reverse=True)[:2]
    if not chosen:
        return f"Via {nearest_city(road.path.at(road.path.length / 2).coordinates)}"
    return " and ".join(sorted(chosen, key=list(road.miles_by_ref).index))


def _unique_names(roads: list[Road]) -> list[str]:
    names = [_name(road, [o for o in roads if o is not road]) for road in roads]
    return [
        f"{name} via {nearest_city(road.path.at(road.path.length / 2).coordinates)}"
        if names.count(name) > 1
        else name
        for name, road in zip(names, roads, strict=True)
    ]


def _find_roads(origin: LonLat, destination: LonLat) -> list[Road]:
    direct = [road for road, _ in _request([origin, destination], alternatives=ROUTE_COUNT)]
    if not direct:
        raise RoutesUnavailable("No road connects these two places. Check the addresses.")
    fastest = min(road.path.duration for road in direct)
    chosen: list[Road] = []
    spare: list[Road] = []

    def consider(road: Road) -> None:
        if any(overlap(road.path, other.path) > MAX_OVERLAP for other in chosen):
            return
        if road.path.duration <= fastest * MAX_DETOUR:
            chosen.append(road)
        elif road.path.duration <= fastest * LAST_RESORT_DETOUR:
            spare.append(road)

    for road in direct:
        consider(road)
    for offset in VIA_OFFSETS:
        if len(chosen) >= ROUTE_COUNT:
            break
        try:
            answers = _request([origin, _via_point(origin, destination, offset), destination])
        except RoutesUnavailable:
            logger.warning("Skipped a route option: the via request failed")
            continue
        for road, via in answers:
            consider(Road(trim_detour(road.path, road.path.miles[via]), road.miles_by_ref))

    for road in sorted(spare, key=lambda r: r.path.duration):
        if len(chosen) < ROUTE_COUNT and all(overlap(road.path, o.path) <= MAX_OVERLAP for o in chosen):
            chosen.append(road)
    return sorted(chosen[:ROUTE_COUNT], key=lambda road: road.path.duration)


def find_routes(origin: LonLat, destination: LonLat) -> list[Route]:
    """Up to three routes, fastest first, named A, B and C."""
    key = "routes:" + ":".join(f"{value:.4f}" for value in (*origin, *destination))
    if cached := cache.get(key):
        return cached
    roads = _find_roads(origin, destination)
    routes = [
        Route(letter, name, road.path)
        for letter, name, road in zip("ABC", _unique_names(roads), roads, strict=False)
    ]
    # An incomplete answer may come from a passing failure, so it is soon asked again.
    cache.set(key, routes, CACHE_SECONDS if len(routes) == ROUTE_COUNT else 300)
    return routes
