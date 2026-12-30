from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import SimpleTestCase

from trips.errors import DepartureOutOfRange, ServiceBusy, WeatherUnavailable
from trips.services.risk import Risk, assess
from trips.services.weather import PointForecast, fetch_forecasts

T0 = 1_800_000_000 - 1_800_000_000 % 3600


class PointForecastTests(SimpleTestCase):
    forecast = PointForecast(T0, [10, 20, 30, None], [0.1, 0.2, 0.3, 0.0], [0, 1, 2, 0])

    def test_wind_is_interpolated_and_rain_uses_the_hour_being_driven(self):
        weather = self.forecast.at(T0 + 1800)
        self.assertEqual((weather.wind_mph, weather.rain_in_hr, weather.snow_in_hr), (15, 0.2, 1))

    def test_on_the_hour_rain_is_the_hour_that_starts(self):
        weather = self.forecast.at(T0 + 3600)
        self.assertEqual((weather.wind_mph, weather.rain_in_hr), (20, 0.3))

    def test_risk_uses_the_numbers_on_screen(self):
        weather = PointForecast(T0, [34.6, 34.6], [0, 0.246], [0, 0.498]).at(T0)
        self.assertEqual((weather.wind_mph, weather.rain_in_hr, weather.snow_in_hr), (35, 0.25, 0.5))
        self.assertEqual(assess(weather, 0).level, Risk.HIGH)

    def test_missing_values_are_never_read_as_calm(self):
        with self.assertRaises(DepartureOutOfRange):
            self.forecast.at(T0 + 2.5 * 3600)

    def test_outside_the_forecast(self):
        for seconds in (-1, 10 * 3600):
            with self.subTest(seconds=seconds), self.assertRaises(DepartureOutOfRange):
                self.forecast.at(T0 + seconds)


class FetchTests(SimpleTestCase):
    DAYS = (date(2027, 1, 1), date(2027, 1, 2))
    POINTS = [(-100.0, 30 + i / 4) for i in range(60)]

    def setUp(self):
        cache.clear()

    @staticmethod
    def answer(url, params, *args, **kwargs):
        return [
            {
                "hourly": {
                    "time": [T0],
                    "wind_speed_10m": [float(lat)],
                    "rain": [0.1],
                    "showers": [0.05],
                    "snowfall": [0.0],
                },
            }
            for lat in params["latitude"].split(",")
        ]

    def patch_service(self, **kwargs):
        return patch("trips.services.weather.get_json", **kwargs)

    def age_cache(self, minutes):
        later = datetime.now(UTC) + timedelta(minutes=minutes)
        return patch("trips.services.weather.datetime", Mock(now=Mock(return_value=later)))

    def test_one_call_then_none(self):
        with self.patch_service(side_effect=self.answer) as get:
            first = fetch_forecasts([*self.POINTS, self.POINTS[0]], *self.DAYS)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(len(get.call_args.args[1]["latitude"].split(",")), 60, "Duplicates are not sent")
            fetch_forecasts(self.POINTS, *self.DAYS)
            self.assertEqual(get.call_count, 1)
        self.assertEqual(first.by_point[(-100.0, 30.25)].wind_mph, [30.25])
        self.assertAlmostEqual(first.by_point[(-100.0, 30.25)].rain_in[0], 0.15)
        self.assertIsNone(first.outdated_since)

    def test_forecasts_are_refreshed_after_an_hour(self):
        with self.patch_service(side_effect=self.answer) as get:
            fetch_forecasts(self.POINTS, *self.DAYS)
            with self.age_cache(59):
                fetch_forecasts(self.POINTS, *self.DAYS)
            self.assertEqual(get.call_count, 1)
            with self.age_cache(61):
                self.assertIsNone(fetch_forecasts(self.POINTS, *self.DAYS).outdated_since)
            self.assertEqual(get.call_count, 2)

    def test_past_the_limit_older_forecasts_are_used_with_their_time(self):
        with self.patch_service(side_effect=self.answer):
            fetched = datetime.now(UTC)
            fetch_forecasts(self.POINTS, *self.DAYS)
        with self.patch_service(side_effect=ServiceBusy("Busy")) as get, self.age_cache(90):
            for _ in range(2):
                result = fetch_forecasts(self.POINTS, *self.DAYS)
                self.assertAlmostEqual(result.outdated_since.timestamp(), fetched.timestamp(), delta=5)
                self.assertEqual(len(result.by_point), 60)
            self.assertEqual(get.call_count, 1, "The service is left alone for a minute")

    def test_past_the_limit_without_older_forecasts(self):
        busy = Mock(status_code=429)
        with (
            patch("trips.services.http._session.get", return_value=busy),
            self.assertRaises(ServiceBusy) as caught,
        ):
            fetch_forecasts(self.POINTS, *self.DAYS)
        self.assertEqual(
            caught.exception.message, "Weather service limit reached. Try again in a few minutes."
        )

    def test_incomplete_answer(self):
        with self.patch_service(return_value=[]), self.assertRaises(WeatherUnavailable):
            fetch_forecasts(self.POINTS, *self.DAYS)
