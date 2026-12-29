"""Weather risk rules from the Spotter brief."""

from dataclasses import dataclass
from enum import IntEnum


class Risk(IntEnum):
    LOW = 1
    MODERATE = 2
    HIGH = 3
    SEVERE = 4
    NO_TRAVEL = 5


HEAVY_LOAD_LB = 30_000
VERY_HEAVY_LOAD_LB = 40_000


@dataclass(frozen=True)
class Weather:
    wind_mph: float
    rain_in_hr: float
    snow_in_hr: float


@dataclass(frozen=True)
class Assessment:
    level: Risk
    reason: str


def _classify(value: float, moderate: float, high: float, severe: float) -> Risk:
    """Bands the brief shares between two columns (0.25, 0.50...) take the higher risk."""
    if value < moderate:
        return Risk.LOW
    if value < high:
        return Risk.MODERATE
    if value < severe:
        return Risk.HIGH
    return Risk.SEVERE


def wind_risk(mph: float) -> Risk:
    return Risk.NO_TRAVEL if mph >= 55 else _classify(mph, 25, 35, 45)


def rain_risk(inches_per_hour: float) -> Risk:
    return Risk.NO_TRAVEL if inches_per_hour > 1.0 else _classify(inches_per_hour, 0.10, 0.25, 0.50)


def snow_risk(inches_per_hour: float) -> Risk:
    return Risk.NO_TRAVEL if inches_per_hour > 3.0 else _classify(inches_per_hour, 0.5, 1.0, 2.0)


def assess(weather: Weather, load_lb: float) -> Assessment:
    """Worst of wind, rain and snow, with wind raised by the load rules."""
    wind = wind_risk(weather.wind_mph)
    wind_reason = f"Wind {weather.wind_mph:.0f} mph"
    if wind == Risk.SEVERE and load_lb > HEAVY_LOAD_LB:
        wind = Risk.NO_TRAVEL
        wind_reason += " with a load over 30,000 lb"
    elif wind == Risk.HIGH and load_lb > VERY_HEAVY_LOAD_LB:
        wind = Risk.SEVERE
        wind_reason += " with a load over 40,000 lb"

    factors = [
        (wind, wind_reason),
        (rain_risk(weather.rain_in_hr), f"Rain {weather.rain_in_hr:.2f} in/hr"),
        (snow_risk(weather.snow_in_hr), f"Snow {weather.snow_in_hr:.1f} in/hr"),
    ]
    level = max(risk for risk, _ in factors)
    if level == Risk.LOW:
        return Assessment(level, "All below limits")
    return Assessment(level, ", ".join(reason for risk, reason in factors if risk == level))
