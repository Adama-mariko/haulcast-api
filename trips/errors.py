"""Errors the driver can act on, returned as {"code", "message"} and optional details."""

from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class TripError(Exception):
    code = "network"
    status_code = status.HTTP_502_BAD_GATEWAY
    details: dict = {}

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class PlacesUnavailable(TripError):
    code = "places_unavailable"


class RoutesUnavailable(TripError):
    code = "routes_unavailable"


class WeatherUnavailable(TripError):
    code = "weather_unavailable"


class ServiceBusy(TripError):
    code = "rate_limited"
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE


class DepartureOutOfRange(TripError):
    code = "departure_out_of_range"
    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(self, message: str, latest_local: str | None = None):
        super().__init__(message)
        if latest_local:
            self.details = {"latestDepartureLocal": latest_local}


def _first_message(detail) -> str:
    while isinstance(detail, dict | list):
        detail = next(iter(detail.values() if isinstance(detail, dict) else detail))
    return str(detail)


def exception_handler(exc, context):
    if isinstance(exc, TripError):
        return Response({"code": exc.code, "message": exc.message, **exc.details}, status=exc.status_code)

    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, exceptions.Throttled):
        response.data = {
            "code": "rate_limited",
            "message": "Too many requests. Wait a minute, then try again.",
        }
    else:
        response.data = {"code": "invalid_request", "message": _first_message(response.data)}
    return response
