from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from trips.errors import RoutesUnavailable
from trips.services.geo import Path, miles_between, simplify
from trips.services.routing import _road_ref, find_routes, overlap, trim_detour


def make_path(*coordinates, mph=60):
    miles = [0.0]
    for a, b in zip(coordinates, coordinates[1:], strict=False):
        miles.append(miles[-1] + miles_between(a, b))
    return Path(list(coordinates), miles, [mile / mph * 3600 for mile in miles])


def osrm_route(*legs, ref="I 70"):
    """An OSRM route driven at 60 mph, one leg per list of coordinates."""
    line = list(legs[0]) + [point for leg in legs[1:] for point in leg[1:]]
    parsed = []
    for leg in legs:
        meters = [miles_between(a, b) * 1609.344 for a, b in zip(leg, leg[1:], strict=False)]
        parsed.append({
            "annotation": {"distance": meters, "duration": [m / 26.8224 for m in meters]},
            "steps": [{"ref": ref, "distance": sum(meters)}],
        })  # fmt: skip
    return {"geometry": {"coordinates": line}, "legs": parsed}


class PathTests(SimpleTestCase):
    def test_position_and_time_follow_distance(self):
        path = make_path((0, 0), (1, 0), (4, 0))
        point = path.at(path.length / 2)
        self.assertAlmostEqual(point.lon, 2, places=3)
        self.assertAlmostEqual(point.second, path.duration / 2, places=3)

    def test_detour_to_a_via_point_is_cut(self):
        # East on the highway, 0.4 degree north to the via point, back down, then east again.
        path = make_path((0, 0), (2, 0), (2, 0.4), (2, 0), (4, 0))
        trimmed = trim_detour(path, path.miles[2])
        straight = make_path((0, 0), (4, 0))
        self.assertAlmostEqual(trimmed.length, straight.length, delta=1)
        self.assertAlmostEqual(trimmed.duration, straight.duration, delta=60)
        self.assertLess(max(lat for _, lat in trimmed.coordinates), 0.01)
        self.assertEqual(trimmed.miles, sorted(trimmed.miles))

    def test_a_real_alternative_is_left_alone(self):
        path = make_path((0, 0), (2, 1), (4, 0))
        self.assertIs(trim_detour(path, path.miles[1]), path)

    def test_overlap(self):
        path = make_path((0, 0), (4, 0))
        self.assertEqual(overlap(path, path), 1)
        self.assertLess(overlap(path, make_path((0, 1), (4, 1))), 0.01)
        self.assertAlmostEqual(overlap(path, make_path((0, 0), (2, 0), (2, 2))), 0.5, delta=0.03)

    def test_simplify_keeps_corners(self):
        self.assertEqual(simplify([(0, 0), (1, 0.0001), (2, 0), (2, 2)], 0.01), [(0, 0), (2, 0), (2, 2)])

    def test_interstates_are_preferred_in_names(self):
        self.assertEqual(_road_ref("US 40; I 70"), "I-70")
        self.assertEqual(_road_ref("US 287"), "US-287")


class FindRoutesTests(SimpleTestCase):
    ORIGIN, DESTINATION = (-100.0, 38.0), (-96.0, 38.0)

    def setUp(self):
        cache.clear()

    def answer(self, url, params, *args, **kwargs):
        points = [tuple(map(float, p.split(","))) for p in url.rsplit("/", 1)[1].split(";")]
        self.calls.append(points)
        if len(points) == 2:
            return {"code": "Ok", "routes": [osrm_route(points)]}
        return {"code": "Ok", "routes": [osrm_route(points[:2], points[1:], ref=f"US {len(self.calls)}")]}

    def test_completes_a_single_osrm_route_to_three_distinct_ones(self):
        self.calls = []
        with patch("trips.services.routing.get_json", side_effect=self.answer):
            routes = find_routes(self.ORIGIN, self.DESTINATION)
            self.assertEqual([route.id for route in routes], ["A", "B", "C"])
            self.assertEqual(len({route.name for route in routes}), 3)
            durations = [route.path.duration for route in routes]
            self.assertEqual(durations, sorted(durations))
            self.assertEqual(len(self.calls), 3)
            find_routes(self.ORIGIN, self.DESTINATION)
            self.assertEqual(len(self.calls), 3, "The second search must come from the cache")

    def test_no_road(self):
        with (
            patch("trips.services.routing.get_json", return_value={"code": "NoRoute"}),
            self.assertRaises(RoutesUnavailable),
        ):
            find_routes(self.ORIGIN, self.DESTINATION)
