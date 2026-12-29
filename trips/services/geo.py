"""Distances and timed paths. Coordinates are (lon, lat), as in GeoJSON."""

from bisect import bisect_left
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from math import asin, cos, floor, hypot, radians, sin, sqrt

EARTH_RADIUS_MILES = 3958.8
MILES_PER_DEGREE = 69.0
LonLat = tuple[float, float]


def miles_between(a: LonLat, b: LonLat) -> float:
    lat1, lat2 = radians(a[1]), radians(b[1])
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(radians(b[0] - a[0]) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * asin(sqrt(h))


@dataclass(frozen=True)
class PathPoint:
    mile: float
    lon: float
    lat: float
    second: float

    @property
    def coordinates(self) -> LonLat:
        return (self.lon, self.lat)


@dataclass(frozen=True)
class Path:
    """A road with the distance and driving time reached at each vertex."""

    coordinates: list[LonLat]
    miles: list[float]
    seconds: list[float]

    @property
    def length(self) -> float:
        return self.miles[-1]

    @property
    def duration(self) -> float:
        return self.seconds[-1]

    def at(self, mile: float) -> PathPoint:
        mile = min(max(mile, 0.0), self.length)
        i = min(max(bisect_left(self.miles, mile), 1), len(self.miles) - 1)
        step = self.miles[i] - self.miles[i - 1]
        t = (mile - self.miles[i - 1]) / step if step else 0.0
        (lon1, lat1), (lon2, lat2) = self.coordinates[i - 1], self.coordinates[i]
        second = self.seconds[i - 1] + (self.seconds[i] - self.seconds[i - 1]) * t
        return PathPoint(mile, lon1 + (lon2 - lon1) * t, lat1 + (lat2 - lat1) * t, second)

    def sample(self, spacing: float, start: float = 0.0, end: float | None = None) -> Iterator[PathPoint]:
        end = self.length if end is None else end
        count = max(1, int((end - start) / spacing))
        for i in range(count + 1):
            yield self.at(start + (end - start) * i / count)

    def without(self, start: float, end: float) -> "Path":
        """The same road with the stretch between two miles cut out."""
        a, b = self.at(start), self.at(end)
        before = bisect_left(self.miles, a.mile)
        after = bisect_left(self.miles, b.mile)
        gone_miles, gone_seconds = b.mile - a.mile, b.second - a.second
        return Path(
            [*self.coordinates[:before], a.coordinates, b.coordinates, *self.coordinates[after:]],
            [*self.miles[:before], a.mile, a.mile, *(m - gone_miles for m in self.miles[after:])],
            [*self.seconds[:before], a.second, a.second, *(s - gone_seconds for s in self.seconds[after:])],
        )


class ProximityIndex:
    """Finds stored points within about `radius` miles, using square cells."""

    def __init__(self, points: Iterable[LonLat], radius: float, latitude: float):
        self._lat_step = radius / MILES_PER_DEGREE
        self._lon_step = self._lat_step / max(0.2, cos(radians(latitude)))
        self._cells: dict[tuple[int, int], list[int]] = {}
        for index, point in enumerate(points):
            self._cells.setdefault(self._cell(point), []).append(index)

    def _cell(self, point: LonLat) -> tuple[int, int]:
        return floor(point[0] / self._lon_step), floor(point[1] / self._lat_step)

    def candidates(self, point: LonLat) -> Iterator[int]:
        x, y = self._cell(point)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                yield from self._cells.get((x + dx, y + dy), ())


def simplify(line: list[LonLat], tolerance: float) -> list[LonLat]:
    """Ramer-Douglas-Peucker, without recursion. The tolerance is in degrees."""
    keep = {0, len(line) - 1}
    stack = [(0, len(line) - 1)]
    while stack:
        first, last = stack.pop()
        (x1, y1), (x2, y2) = line[first], line[last]
        dx, dy = x2 - x1, y2 - y1
        squared = dx * dx + dy * dy
        farthest, distance = -1, tolerance
        for i in range(first + 1, last):
            x, y = line[i]
            t = min(1.0, max(0.0, ((x - x1) * dx + (y - y1) * dy) / squared)) if squared else 0.0
            d = hypot(x - x1 - t * dx, y - y1 - t * dy)
            if d > distance:
                farthest, distance = i, d
        if farthest > 0:
            keep.add(farthest)
            stack += [(first, farthest), (farthest, last)]
    return [line[i] for i in sorted(keep)]
