from django.test import SimpleTestCase

from trips.services.risk import Risk, Weather, assess

LOW, MODERATE, HIGH, SEVERE, NO_TRAVEL = Risk


def level(wind=0.0, rain=0.0, snow=0.0, load=0):
    return assess(Weather(wind, rain, snow), load).level


class ThresholdTests(SimpleTestCase):
    def check(self, factor, expected):
        for value, risk in expected.items():
            with self.subTest(**{factor: value}):
                self.assertEqual(level(**{factor: value}), risk)

    def test_wind(self):
        self.check(
            "wind",
            {
                0: LOW,
                24.9: LOW,
                25: MODERATE,
                34.9: MODERATE,
                35: HIGH,
                44.9: HIGH,
                45: SEVERE,
                54.9: SEVERE,
                55: NO_TRAVEL,
                90: NO_TRAVEL,
            },
        )

    def test_rain(self):
        self.check(
            "rain",
            {
                0.09: LOW,
                0.10: MODERATE,
                0.24: MODERATE,
                0.25: HIGH,
                0.49: HIGH,
                0.50: SEVERE,
                1.00: SEVERE,
                1.01: NO_TRAVEL,
            },
        )

    def test_snow(self):
        self.check(
            "snow",
            {
                0.4: LOW,
                0.5: MODERATE,
                0.9: MODERATE,
                1.0: HIGH,
                1.9: HIGH,
                2.0: SEVERE,
                3.0: SEVERE,
                3.1: NO_TRAVEL,
            },
        )


class LoadRuleTests(SimpleTestCase):
    def test_wind_of_45_to_54_forbids_travel_above_30000_lb(self):
        self.assertEqual(level(wind=45, load=30_000), SEVERE)
        self.assertEqual(level(wind=45, load=30_001), NO_TRAVEL)
        self.assertEqual(level(wind=54.9, load=30_001), NO_TRAVEL)

    def test_wind_of_35_to_44_is_severe_above_40000_lb(self):
        self.assertEqual(level(wind=35, load=40_000), HIGH)
        self.assertEqual(level(wind=35, load=40_001), SEVERE)
        self.assertEqual(level(wind=34.9, load=80_000), MODERATE)

    def test_wind_of_55_forbids_travel_without_load(self):
        self.assertEqual(level(wind=55, load=0), NO_TRAVEL)

    def test_load_does_not_change_rain_or_snow(self):
        self.assertEqual(level(rain=0.3, snow=1.5, load=80_000), HIGH)


class ReasonTests(SimpleTestCase):
    def test_worst_factor_wins_and_is_explained(self):
        result = assess(Weather(30, 0.6, 0), 0)
        self.assertEqual((result.level, result.reason), (SEVERE, "Rain 0.60 in/hr"))

    def test_load_rule_is_explained(self):
        self.assertEqual(assess(Weather(48, 0, 0), 36_000).reason, "Wind 48 mph with a load over 30,000 lb")

    def test_equal_factors_are_both_named(self):
        self.assertEqual(assess(Weather(26, 0.2, 0), 0).reason, "Wind 26 mph, Rain 0.20 in/hr")
