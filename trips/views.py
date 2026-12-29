from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import TripSerializer
from .services.places import search_places
from .services.planner import Trip, corridor_forecast, plan_trip

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 200


class HealthView(APIView):
    """GET /api/health: tells the host that Django is ready."""

    throttle_classes = []

    def get(self, request: Request) -> Response:
        return Response({"status": "ok"})


class PlacesView(APIView):
    """GET /api/places?q=dallas"""

    throttle_scope = "places"

    def get(self, request: Request) -> Response:
        query = request.query_params.get("q", "").strip()[:MAX_QUERY_LENGTH]
        return Response(search_places(query) if len(query) >= MIN_QUERY_LENGTH else [])


def _read_trip(request: Request) -> tuple[dict, Trip]:
    serializer = TripSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.data, serializer.to_trip()


class PlanView(APIView):
    """POST /api/plan: three routes with checkpoints, risk and a recommendation."""

    throttle_scope = "trips"

    def post(self, request: Request) -> Response:
        echo, trip = _read_trip(request)
        return Response({"request": echo, **plan_trip(trip)})


class CorridorView(APIView):
    """POST /api/corridor: 49 hours of weather around the routes, for the heatmap."""

    throttle_scope = "trips"

    def post(self, request: Request) -> Response:
        _, trip = _read_trip(request)
        return Response(corridor_forecast(trip))
