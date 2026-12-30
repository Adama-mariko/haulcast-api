from dataclasses import dataclass
from math import ceil, cos, radians

from .geo import MILES_PER_DEGREE, LonLat
from .routing import Route

INTERVALS = (10, 25, 50)
MAX_LOCATIONS = 400
DETAIL = ((0.25, 175), (0.5, 175), (0.5, 100), (1.0, 175))


@dataclass(frozen=True)
class WeatherGrid:
    cell_degrees: float
    nodes: list[LonLat]
    node_spacing_miles: float
    points: list[LonLat]

    def snap(self, at: LonLat) -> LonLat:
        return _snap(at, self.cell_degrees)


def _snap(at: LonLat, size: float) -> LonLat:
    return round(at[0] / size) * size, round(at[1] / size) * size


def checkpoint_miles(length: float, interval: float) -> list[float]:
    miles = [float(i * interval) for i in range(ceil(length / interval))] or [0.0]
    if len(miles) > 1 and length - miles[-1] < 1:
        miles.pop()
    return [*miles, length]


def covered_miles(miles: list[float]) -> list[float]:
    middles = [(a + b) / 2 for a, b in zip(miles, miles[1:], strict=False)]
    edges = [miles[0], *middles, miles[-1]]
    return [end - start for start, end in zip(edges, edges[1:], strict=False)]


def _nodes(routes: list[Route], cell: float, most: int) -> tuple[list[LonLat], float]:
    latitudes = [lat for route in routes for _, lat in route.path.coordinates[::50]]
    stretch = cos(radians((min(latitudes) + max(latitudes)) / 2))
    multiple = 1
    while True:
        lat_step = multiple * cell
        lon_step = max(1, round(multiple / stretch)) * cell
        spacing = MILES_PER_DEGREE * (lat_step + lon_step * stretch) / 2
        nodes = set()
        for route in routes:
            for point in route.path.sample(spacing / 3):
                x, y = round(point.lon / lon_step), round(point.lat / lat_step)
                nodes |= {(x, y), (x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)}
        if len(nodes) <= most:
            return [(x * lon_step, y * lat_step) for x, y in sorted(nodes)], spacing
        multiple += 1


def weather_grid(routes: list[Route]) -> WeatherGrid:
    on_road = {
        route.path.at(mile).coordinates
        for route in routes
        for interval in INTERVALS
        for mile in checkpoint_miles(route.path.length, interval)
    }
    for cell, most in DETAIL:
        nodes, spacing = _nodes(routes, cell, most)
        points = {_snap(at, cell) for at in on_road} | set(nodes)
        if len(points) <= MAX_LOCATIONS:
            break
    return WeatherGrid(cell, nodes, spacing, sorted(points))
