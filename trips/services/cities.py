"""Nearest US city of over 1,000 people, from GeoNames (CC BY 4.0). Needs no network."""

import csv
from functools import cache
from math import atan2, cos, degrees, floor, radians
from pathlib import Path

from .geo import LonLat, miles_between

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "us_cities.csv"
MAX_RINGS = 4
IN_TOWN_MILES = 5
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


@cache
def _cities_by_degree() -> dict[tuple[int, int], list[tuple[str, LonLat]]]:
    cells: dict[tuple[int, int], list[tuple[str, LonLat]]] = {}
    with DATA_FILE.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            at = (float(row["lon"]), float(row["lat"]))
            cells.setdefault((floor(at[0]), floor(at[1])), []).append((f"{row['name']}, {row['state']}", at))
    return cells


def _nearest(at: LonLat) -> tuple[str, LonLat] | None:
    cells = _cities_by_degree()
    x, y = floor(at[0]), floor(at[1])
    for ring in range(1, MAX_RINGS + 1):
        nearby = [
            city
            for dx in range(-ring, ring + 1)
            for dy in range(-ring, ring + 1)
            for city in cells.get((x + dx, y + dy), ())
        ]
        if nearby:
            return min(nearby, key=lambda city: miles_between(city[1], at))
    return None


def _coordinates(at: LonLat) -> str:
    return f"{at[1]:.2f}, {at[0]:.2f}"


def nearest_city(at: LonLat) -> str:
    city = _nearest(at)
    return city[0] if city else _coordinates(at)


def _direction(start: LonLat, end: LonLat) -> str:
    east = (end[0] - start[0]) * cos(radians((start[1] + end[1]) / 2))
    return COMPASS[round(degrees(atan2(east, end[1] - start[1])) / 45) % 8]


def describe_places(points: list[LonLat]) -> list[str]:
    """Names each point without repeating a city: 'Denton, TX' once, then '12 mi N of Denton, TX'."""
    cities = [_nearest(at) for at in points]
    distances = [miles_between(city[1], at) if city else 0.0 for city, at in zip(cities, points, strict=True)]
    closest: dict[str, float] = {}
    for city, miles in zip(cities, distances, strict=True):
        if city:
            closest[city[0]] = min(miles, closest.get(city[0], miles))

    def describe(at: LonLat, city: tuple[str, LonLat] | None, miles: float) -> str:
        if not city:
            return _coordinates(at)
        if miles <= IN_TOWN_MILES and miles == closest[city[0]]:
            return city[0]
        return f"{max(1, round(miles))} mi {_direction(city[1], at)} of {city[0]}"

    return [describe(*item) for item in zip(points, cities, distances, strict=True)]
