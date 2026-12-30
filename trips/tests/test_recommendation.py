from django.test import SimpleTestCase

from trips.services.recommendation import RouteScore, recommend
from trips.services.risk import Risk


def score(route_id, no_travel=0.0, severe=0.0, high=0.0, average=1.0, hours=10.0):
    miles = {
        Risk.LOW: 500.0,
        Risk.MODERATE: 0.0,
        Risk.HIGH: high,
        Risk.SEVERE: severe,
        Risk.NO_TRAVEL: no_travel,
    }
    return RouteScore(route_id, miles, average, hours * 3600)


class RecommendationTests(SimpleTestCase):
    def best(self, *scores):
        return recommend(list(scores)).route_id

    def test_fewest_severe_miles_come_first(self):
        self.assertEqual(
            self.best(score("A", severe=30, hours=5), score("B", severe=20, high=300, average=3)), "B"
        )

    def test_then_fewest_high_miles(self):
        self.assertEqual(self.best(score("A", high=30, hours=5), score("B", high=20, average=2.5)), "B")

    def test_then_lowest_average_risk(self):
        self.assertEqual(self.best(score("A", average=1.4, hours=5), score("B", average=1.2)), "B")

    def test_a_small_difference_in_average_risk_comes_before_time(self):
        result = recommend([score("B", average=1.04, hours=10), score("C", average=1.0, hours=11)])
        self.assertEqual(result.route_id, "C")
        self.assertEqual(result.reason, "Route B has a higher average risk, 1.04 against 1.00.")

    def test_then_shortest_time(self):
        self.assertEqual(self.best(score("A", hours=11), score("B", hours=10)), "B")

    def test_differences_the_driver_cannot_see_do_not_decide(self):
        self.assertEqual(
            self.best(score("A", severe=20.4, hours=12), score("B", severe=20.45, hours=10)), "B"
        )

    def test_no_travel_is_never_recommended_even_for_a_fraction_of_a_mile(self):
        self.assertEqual(
            self.best(score("A", no_travel=0.3), score("B", severe=400, average=4, hours=30)), "B"
        )

    def test_no_recommendation_when_every_route_is_no_travel(self):
        result = recommend([score("A", no_travel=1), score("B", no_travel=5), score("C", no_travel=9)])
        self.assertIsNone(result.route_id)
        self.assertEqual(result.reason, "All 3 routes cross No Travel weather.")

    def test_reason_names_what_separates_each_route(self):
        result = recommend([score("A", no_travel=50), score("B", hours=15), score("C", severe=40, hours=14)])
        self.assertEqual(
            result.reason,
            "Route A crosses No Travel weather for 50 mi. Route C has 40 Severe miles, against 0.",
        )
