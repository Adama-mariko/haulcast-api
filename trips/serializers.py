from datetime import datetime

from rest_framework import serializers

from .services.demo_weather import SCENARIOS
from .services.geo import miles_between
from .services.planner import Trip
from .services.sampling import INTERVALS

MAX_LOAD_LB = 80_000


class PlaceSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=300)
    lat = serializers.FloatField(min_value=24, max_value=50)
    lon = serializers.FloatField(min_value=-125, max_value=-66)


class LocalDateTimeField(serializers.Field):
    """A wall-clock time without an offset, such as 2026-12-30T06:00."""

    def to_internal_value(self, data):
        try:
            moment = datetime.fromisoformat(data)
        except (TypeError, ValueError):
            raise serializers.ValidationError("Enter a date and time like 2026-12-30T06:00.") from None
        if moment.tzinfo:
            raise serializers.ValidationError("Send the local time at the origin, without a time zone.")
        if not 2000 <= moment.year <= 2100:
            raise serializers.ValidationError("Enter a departure date in the next 48 hours.")
        return moment

    def to_representation(self, value):
        return value.isoformat(timespec="minutes")


class TripSerializer(serializers.Serializer):
    origin = PlaceSerializer()
    destination = PlaceSerializer()
    departureLocal = LocalDateTimeField()  # noqa: N815
    loadLb = serializers.IntegerField(min_value=0, max_value=MAX_LOAD_LB)  # noqa: N815
    intervalMiles = serializers.ChoiceField(choices=INTERVALS)  # noqa: N815
    demoWeather = serializers.ChoiceField(choices=SCENARIOS, allow_null=True, default=None)  # noqa: N815

    def validate(self, data):
        origin, destination = data["origin"], data["destination"]
        if miles_between((origin["lon"], origin["lat"]), (destination["lon"], destination["lat"])) < 1:
            raise serializers.ValidationError("Pick a destination at least 1 mile from the origin.")
        return data

    def to_trip(self) -> Trip:
        data = self.validated_data
        return Trip(
            origin=(data["origin"]["lon"], data["origin"]["lat"]),
            destination=(data["destination"]["lon"], data["destination"]["lat"]),
            origin_label=data["origin"]["label"],
            destination_label=data["destination"]["label"],
            departure_local=data["departureLocal"],
            load_lb=data["loadLb"],
            interval_miles=data["intervalMiles"],
            demo_weather=data["demoWeather"],
        )
