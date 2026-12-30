"""Ranks routes in the order set by the Spotter brief."""

from dataclasses import dataclass

from .risk import Risk


@dataclass(frozen=True)
class RouteScore:
    route_id: str
    miles_by_level: dict[Risk, float]
    average_risk: float
    duration_seconds: float

    @property
    def is_safe(self) -> bool:
        return self.miles_by_level[Risk.NO_TRAVEL] == 0

    @property
    def rank(self) -> tuple:
        """Lower is better. Values are rounded as displayed, so invisible differences never decide.

        The brief does not rank No Travel miles. They come first, because no saving justifies them.
        """
        miles = self.miles_by_level
        return (
            not self.is_safe,
            round(miles[Risk.NO_TRAVEL]),
            round(miles[Risk.SEVERE]),
            round(miles[Risk.HIGH]),
            round(self.average_risk, 2),
            self.duration_seconds,
        )


@dataclass(frozen=True)
class Recommendation:
    route_id: str | None
    reason: str


def _compare(best: RouteScore, other: RouteScore) -> str:
    """The first ranking rule that separates the two routes."""
    name = f"Route {other.route_id}"
    if not other.is_safe:
        return (
            f"{name} crosses No Travel weather for {max(1, round(other.miles_by_level[Risk.NO_TRAVEL]))} mi."
        )
    for level, label in ((Risk.SEVERE, "Severe"), (Risk.HIGH, "High")):
        mine, theirs = round(best.miles_by_level[level]), round(other.miles_by_level[level])
        if theirs != mine:
            return f"{name} has {theirs} {label} miles, against {mine}."
    mine, theirs = round(best.average_risk, 2), round(other.average_risk, 2)
    if theirs != mine:
        return f"{name} has a higher average risk, {theirs:.2f} against {mine:.2f}."
    minutes = round((other.duration_seconds - best.duration_seconds) / 60)
    return (
        f"{name} has the same risk and takes {minutes} min longer." if minutes else f"{name} is equivalent."
    )


def recommend(scores: list[RouteScore]) -> Recommendation:
    best = min(scores, key=lambda score: score.rank)
    others = [score for score in scores if score is not best]
    if not best.is_safe:
        subject = f"All {len(scores)} routes cross" if others else "The only route crosses"
        return Recommendation(None, f"{subject} No Travel weather.")
    return Recommendation(best.route_id, " ".join(_compare(best, other) for other in others))
