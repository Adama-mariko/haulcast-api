from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIClient

from trips.errors import WeatherUnavailable
from trips.services.cities import describe_places
from trips.services.geo import miles_between
from trips.services.routing import Route
from trips.services.sampling import checkpoint_miles, covered_miles, weather_grid
from trips.services.weather import Forecasts, PointForecast
from trips.services.zones import time_zone_at

from .test_routing import make_path

HOURS = 24 * 16
CHICAGO = ZoneInfo("America/Chicago")


def forecast(wind=10.0):
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return PointForecast(int(midnight.timestamp()), [wind] * HOURS, [0.0] * HOURS, [0.0] * HOURS)


class CheckpointTests(SimpleTestCase):
    def test_every_interval_then_the_destination(self):
        self.assertEqual(checkpoint_miles(60, 25), [0, 25, 50, 60])
        self.assertEqual(checkpoint_miles(50, 25), [0, 25, 50])
        self.assertEqual(checkpoint_miles(50.4, 25), [0, 25, 50.4])
        self.assertEqual(checkpoint_miles(0.5, 25), [0, 0.5])

    def test_covered_miles_add_up_to_the_route(self):
        self.assertEqual(covered_miles([0, 25, 50, 60]), [12.5, 25, 17.5, 5])


class PlaceNameTests(SimpleTestCase):
    def test_cities_are_not_repeated(self):
        # Three points going north from Limon, CO.
        names = describe_places([(-103.69, 39.27), (-103.69, 39.31), (-103.69, 39.45)])
        self.assertEqual(names, ["Limon, CO", "3 mi N of Limon, CO", "13 mi N of Limon, CO"])

    def test_time_zone_comes_from_the_coordinates(self):
        for name, at, zone in (
            ("Goodland, KS", (-101.71, 39.35), "America/Denver"),
            ("Colby, KS", (-101.05, 39.39), "America/Chicago"),
            ("Phoenix, AZ", (-112.07, 33.45), "America/Phoenix"),
        ):
            with self.subTest(name):
                self.assertEqual(time_zone_at(at).key, zone)


class WeatherGridTests(SimpleTestCase):
    def test_points_are_close_to_the_road_and_shared(self):
        path = make_path((-100, 38), (-96, 38))
        grid = weather_grid([Route("A", "", path), Route("B", "", path)])
        self.assertEqual(grid.points, weather_grid([Route("A", "", path)]).points)
        self.assertLess(len(grid.points), 100)
        for mile in checkpoint_miles(path.length, 10):
            at = path.at(mile).coordinates
            self.assertIn(grid.snap(at), grid.points)
            self.assertLess(miles_between(at, grid.snap(at)), 12)
        self.assertTrue(set(grid.nodes) <= set(grid.points))

    def test_coast_to_coast_stays_within_the_free_plan(self):
        routes = [Route(str(i), "", make_path((-118, 32 + 4 * i), (-75, 32 + 4 * i))) for i in range(3)]
        self.assertLessEqual(len(weather_grid(routes).points), 400)


class TripApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.departure = (datetime.now(CHICAGO) + timedelta(days=1)).replace(
            hour=6, minute=0, second=0, microsecond=0, tzinfo=None
        )
        self.body = {
            "origin": {"label": "Start, KS", "lat": 38, "lon": -100},
            "destination": {"label": "End, KS", "lat": 38, "lon": -96},
            "departureLocal": self.departure.isoformat(timespec="minutes"),
            "loadLb": 36_000,
            "intervalMiles": 50,
        }
        self.routes = [
            Route("A", "I-70", make_path((-100, 38), (-96, 38))),
            Route("B", "US-50", make_path((-100, 38), (-98, 37), (-96, 38))),
        ]
        patcher = patch("trips.services.planner.find_routes", side_effect=lambda *_: self.routes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, path="/api/plan", wind=lambda lon, lat: 10.0, **changes):
        def forecasts(points, start, end):
            return Forecasts({(lon, lat): forecast(wind(lon, lat)) for lon, lat in points}, None)

        with patch("trips.services.planner.fetch_forecasts", side_effect=forecasts):
            return self.client.post(path, {**self.body, **changes}, format="json")

    def test_plan(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        plan = response.json()
        self.assertEqual(plan["request"]["departureLocal"], self.body["departureLocal"])
        self.assertEqual(datetime.fromisoformat(plan["departure"]), self.departure.replace(tzinfo=CHICAGO))
        self.assertEqual(plan["recommendedRouteId"], "A")
        route = plan["routes"][0]
        self.assertAlmostEqual(sum(route["milesByLevel"].values()), route["distanceMiles"], delta=0.3)
        last = route["checkpoints"][-1]
        self.assertEqual(last["mile"], route["distanceMiles"])
        travel = datetime.fromisoformat(last["eta"]) - datetime.fromisoformat(plan["departure"])
        self.assertAlmostEqual(travel.total_seconds(), route["durationSeconds"], delta=1)

    def test_departure_plus_duration_is_the_arrival_shown(self):
        plan = self.post().json()
        for route in plan["routes"]:
            arrival = datetime.fromisoformat(route["checkpoints"][-1]["eta"])
            travel = (arrival - datetime.fromisoformat(plan["departure"])).total_seconds()
            self.assertEqual(travel, route["durationSeconds"])
            self.assertEqual(travel % 60, 0)

    def test_every_interval_and_the_heatmap_need_the_same_points(self):
        asked = []

        def forecasts(points, start, end):
            asked.append((points, start, end))
            return Forecasts({point: forecast() for point in points}, None)

        with patch("trips.services.planner.fetch_forecasts", side_effect=forecasts):
            for path, interval in (("plan", 10), ("plan", 25), ("plan", 50), ("corridor", 10)):
                self.client.post(f"/api/{path}", {**self.body, "intervalMiles": interval}, format="json")
        self.assertEqual(len(asked), 4)
        self.assertTrue(all(request == asked[0] for request in asked))

    def test_safer_route_wins_over_faster_one(self):
        # 48 mph on the direct road only: No Travel at 36,000 lb.
        plan = self.post(wind=lambda lon, lat: 48.0 if lat > 37.9 and -99 < lon < -97 else 10.0).json()
        self.assertEqual(plan["recommendedRouteId"], "B")
        self.assertIn("Route A crosses No Travel weather", plan["recommendationReason"])

    def test_load_changes_the_result(self):
        plan = self.post(wind=lambda lon, lat: 48.0, loadLb=20_000).json()
        self.assertEqual(plan["routes"][0]["averageRisk"], 4)
        self.assertIsNone(self.post(wind=lambda lon, lat: 48.0).json()["recommendedRouteId"])

    def test_corridor_has_49_hours_for_every_node(self):
        data = self.post("/api/corridor").json()
        self.assertLessEqual(len(data["nodes"]), 200)
        for series in ("windMph", "rainInHr", "snowInHr", "level"):
            self.assertEqual(len(data[series]), 49)
            self.assertTrue(all(len(hour) == len(data["nodes"]) for hour in data[series]))

    def test_rejected_departures(self):
        for days in (-1, 3, 400):
            with self.subTest(days=days):
                moment = datetime.now(CHICAGO).replace(tzinfo=None) + timedelta(days=days)
                response = self.post(departureLocal=moment.isoformat(timespec="minutes"))
                self.assertEqual(
                    (response.status_code, response.json()["code"]), (400, "departure_out_of_range")
                )

    def test_departure_beyond_48_hours_suggests_the_latest_one(self):
        moment = datetime.now(CHICAGO).replace(tzinfo=None) + timedelta(days=7)
        error = self.post(departureLocal=moment.isoformat(timespec="minutes")).json()
        self.assertEqual(error["message"], "This departure is beyond our 48-hour forecast.")
        latest = datetime.fromisoformat(error["latestDepartureLocal"]).replace(tzinfo=CHICAGO)
        ahead = latest - datetime.now(CHICAGO)
        self.assertTrue(timedelta(hours=47, minutes=44) < ahead <= timedelta(hours=48), ahead)
        self.assertEqual(self.post(departureLocal=error["latestDepartureLocal"]).status_code, 200)

    def test_plan_tells_where_the_48_hour_window_ends(self):
        end = datetime.fromisoformat(self.post().json()["forecastWindowEnd"])
        self.assertAlmostEqual((end - datetime.now(CHICAGO)).total_seconds(), 48 * 3600, delta=60)

    def plan_demo(self, scenario, **changes):
        with patch("trips.services.planner.fetch_forecasts") as live:
            plan = self.client.post(
                "/api/plan", {**self.body, "demoWeather": scenario, **changes}, format="json"
            ).json()
        live.assert_not_called()
        self.assertEqual(plan["request"]["demoWeather"], scenario)
        self.assertIsNone(plan["forecastWindowEnd"])
        return plan

    def test_demo_storm_shows_no_travel_severe_and_a_safe_route(self):
        self.routes.append(Route("C", "I-40", make_path((-100, 38), (-98, 39.5), (-96, 38))))
        plan = self.plan_demo("storm")
        no_travel, severe, safe = (route["milesByLevel"] for route in plan["routes"])
        self.assertGreater(no_travel["5"], 0)
        self.assertEqual(severe["5"], 0)
        self.assertGreater(severe["4"], 0)
        self.assertEqual((safe["4"], safe["5"]), (0, 0))
        self.assertEqual(plan["recommendedRouteId"], "C")
        light = self.plan_demo("storm", loadLb=30_000)["routes"][0]["milesByLevel"]
        self.assertEqual(light["5"], 0)
        self.assertGreater(light["4"], 0)

    def test_demo_closed_has_no_safe_route(self):
        self.assertIsNone(self.plan_demo("closed", loadLb=0)["recommendedRouteId"])

    def test_invalid_input(self):
        for change in (
            {"loadLb": -1}, {"loadLb": 80_001}, {"intervalMiles": 30}, {"departureLocal": "soon"},
            {"departureLocal": "2026-12-30T06:00Z"}, {"departureLocal": 5}, {"origin": None},
            {"destination": self.body["origin"]}, {"demoWeather": "sunny"}, {"departureLocal": "9999-12-31T23:00"}, {"origin": {"label": "Paris", "lat": 48.8, "lon": 2.3}},
        ):  # fmt: skip
            with self.subTest(change=change):
                response = self.post(**change)
                self.assertEqual((response.status_code, response.json()["code"]), (400, "invalid_request"))
                self.assertTrue(response.json()["message"])

    def test_weather_failure_gives_no_recommendation(self):
        with patch("trips.services.planner.fetch_forecasts", side_effect=WeatherUnavailable("Down")):
            response = self.client.post("/api/plan", self.body, format="json")
        self.assertEqual(
            (response.status_code, response.json()), (502, {"code": "weather_unavailable", "message": "Down"})
        )


class HealthTests(SimpleTestCase):
    def test_health(self):
        self.assertEqual(APIClient().get("/api/health").status_code, 200)


class PlacesApiTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_only_us_cities(self):
        def feature(**properties):
            return {"properties": properties, "geometry": {"coordinates": [-96.8, 32.8]}}

        answer = {"features": [
            feature(name="Dallas", state="Texas", countrycode="US"),
            feature(name="Dallas", state="Texas", countrycode="US"),
            feature(name="Toronto", state="Ontario", countrycode="CA"),
            feature(name="Dallas Township", state="Michigan", countrycode="US"),
            feature(name="Dallas", state="Oregon", county="Polk", countrycode="US"),
        ]}  # fmt: skip
        with patch("trips.services.places.get_json", return_value=answer) as get:
            labels = [place["label"] for place in self.client.get("/api/places?q=da").json()]
        self.assertEqual(labels, ["Dallas, TX", "Dallas, OR"])
        self.assertEqual(get.call_args.args[1]["layer"], "city")

    def test_short_query_does_not_call_the_service(self):
        with patch("trips.services.places.get_json") as get:
            self.assertEqual(self.client.get("/api/places?q=d").json(), [])
        get.assert_not_called()
