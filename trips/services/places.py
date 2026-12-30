from django.conf import settings
from django.core.cache import cache

from ..errors import PlacesUnavailable
from .http import get_json

CONTIGUOUS_US = "-125,24.3,-66.8,49.5"
CACHE_SECONDS = 24 * 3600
MAX_RESULTS = 6

STATES = {
    "Alabama": "AL",
    "Arizona": "AZ",
    "Arkansas": "AR",
    "California": "CA",
    "Colorado": "CO",
    "Connecticut": "CT",
    "Delaware": "DE",
    "District of Columbia": "DC",
    "Florida": "FL",
    "Georgia": "GA",
    "Idaho": "ID",
    "Illinois": "IL",
    "Indiana": "IN",
    "Iowa": "IA",
    "Kansas": "KS",
    "Kentucky": "KY",
    "Louisiana": "LA",
    "Maine": "ME",
    "Maryland": "MD",
    "Massachusetts": "MA",
    "Michigan": "MI",
    "Minnesota": "MN",
    "Mississippi": "MS",
    "Missouri": "MO",
    "Montana": "MT",
    "Nebraska": "NE",
    "Nevada": "NV",
    "New Hampshire": "NH",
    "New Jersey": "NJ",
    "New Mexico": "NM",
    "New York": "NY",
    "North Carolina": "NC",
    "North Dakota": "ND",
    "Ohio": "OH",
    "Oklahoma": "OK",
    "Oregon": "OR",
    "Pennsylvania": "PA",
    "Rhode Island": "RI",
    "South Carolina": "SC",
    "South Dakota": "SD",
    "Tennessee": "TN",
    "Texas": "TX",
    "Utah": "UT",
    "Vermont": "VT",
    "Virginia": "VA",
    "Washington": "WA",
    "West Virginia": "WV",
    "Wisconsin": "WI",
    "Wyoming": "WY",
}


def _label(place: dict) -> str | None:
    state = STATES.get(place.get("state", ""))
    name = place.get("name")
    if place.get("countrycode") != "US" or not state or not name or name.endswith(" Township"):
        return None
    return f"{name}, {state}"


def search_places(query: str) -> list[dict]:
    query = " ".join(query.split())
    key = f"places:{query.lower().encode().hex()[:200]}"
    if (cached := cache.get(key)) is not None:
        return cached

    data = get_json(
        settings.PHOTON_URL,
        {"q": query, "limit": 15, "lang": "en", "layer": "city", "bbox": CONTIGUOUS_US},
        PlacesUnavailable,
        "City search is not answering. Try again in a minute.",
        busy_message="City search limit reached. Try again in a minute.",
    )
    places: dict[str, dict] = {}
    for feature in data.get("features", []):
        if (label := _label(feature["properties"])) and label not in places:
            lon, lat = feature["geometry"]["coordinates"]
            places[label] = {"label": label, "lat": lat, "lon": lon}
    result = list(places.values())[:MAX_RESULTS]
    cache.set(key, result, CACHE_SECONDS)
    return result
