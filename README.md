# HaulCast API

A Django REST API that finds three routes, checks the weather at the truck's ETA along each one, applies the risk
rules and recommends a route. It stores nothing, so there is no database.

Part of HaulCast, weather-aware truck routing. Start with [haulcast-web](https://github.com/Adama-mariko/haulcast-web), which presents the project.
Deployment is in [haulcast-infra](https://github.com/Adama-mariko/haulcast-infra).

## Run

Python 3.12 or newer.

```bash
python -m venv .venv
.venv/Scripts/activate            # macOS and Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver        # http://127.0.0.1:8000
python manage.py test             # no network needed
```

`pip install -r requirements-dev.txt` adds Ruff: `ruff check .` and `ruff format .`.

## API

| Request | Answer |
| --- | --- |
| `GET /api/places?q=dallas` | US cities matching the text, as "City, ST" |
| `POST /api/plan` | Three routes with checkpoints, risk levels, ETAs and the recommendation |
| `POST /api/corridor` | Weather around the routes for hours 0 to 48, for the heatmap |

Both `POST` requests take the same body:

```json
{
  "origin": { "label": "Dallas, TX", "lat": 32.7763, "lon": -96.7969 },
  "destination": { "label": "Denver, CO", "lat": 39.7392, "lon": -104.9849 },
  "departureLocal": "2027-01-05T06:00",
  "loadLb": 36000,
  "intervalMiles": 25
}
```

`departureLocal` is the local time at the origin, at most 48 hours from now. Errors are `{"code", "message"}`, and the
message can be shown to the driver. A departure too far ahead also returns `latestDepartureLocal`.

## Code

| File in `trips/services/` | Role |
| --- | --- |
| `risk.py` | Wind, rain, snow and load rules |
| `recommendation.py` | Route ranking and its explanation |
| `routing.py` | Three distinct routes from OSRM |
| `weather.py` | Hourly forecasts from Open-Meteo |
| `sampling.py` | Where the weather is read: checkpoints and heatmap grid |
| `demo_weather.py` | Invented storms for presentations |
| `planner.py` | ETAs, risk miles, the trip plan and the heatmap series |
| `places.py`, `cities.py`, `zones.py` | City search, checkpoint names and time zones |

## Decisions

- **Limits.** Where two bands of the brief share a value, the higher risk applies: 0.25 in/hr of rain is High. Exactly
  1.00 in/hr of rain and 3.0 in/hr of snow stay Severe, because No Travel starts above them.
- **Rounding.** The risk is calculated from the numbers on screen: whole mph, 0.01 in/hr of rain, 0.1 in/hr of snow.
- **Checkpoint risk** is the worst of wind, rain and snow. Each checkpoint stands for the road up to halfway to its
  neighbors, so the miles by level add up to the route.
- **No Travel.** The brief does not rank No Travel miles. A route that has any is never recommended while a safe one
  exists. When every route has some, none is recommended.
- **Departures** are accepted up to 48 hours ahead. The drive itself can end later, or coast-to-coast trips would be
  impossible: Open-Meteo forecasts 15 days. Checkpoints the truck reaches more than 48 hours from now use that longer
  forecast, and the app says from what time.
- **Average risk** is weighted by miles, from 1 (Low) to 5 (No Travel). Each checkpoint covers the road halfway to its
  neighbors, so the first and last ones count for less than a plain average of checkpoints would give them. The
  checkpoints page writes the sum out, such as (370 mi × 1 + 100 mi × 2 + 75 mi × 3 + 250 mi × 5) ÷ 795 mi = 2.57.
  Routes are compared on two decimals, as displayed, so 1.00 is preferred to 1.04 even when the drive is longer.
- **Three routes.** OSRM often finds only one on long trips. The others are requested through a point beside the direct
  line, and the detour to that point is cut out. Routes that share over 75% of their road are dropped, so a few trips
  get fewer than three.
- **Wind** is the sustained speed 10 m above ground, not gusts.

## Demo weather

Real weather is often calm. Adding `?demo=` to the page address shows the rules on real roads with invented weather, and a
"Demo weather" label. It is never on by default and makes no weather request.

| Address | Shows |
| --- | --- |
| `/?demo=storm` | 47 mph wind and snow on the fastest route (No Travel over 30,000 lb, Severe under) and heavy rain on the second |
| `/?demo=closed` | No Travel wind on every route, so none is recommended |

## Weather requests

Open-Meteo's free plan counts locations, not calls: 600 a minute and 5,000 an hour.

- A search makes one call. It covers the three routes at every interval and the heatmap, so changing the interval, the
  load or the departure hour, or searching again, makes none.
- Points are rounded to 0.25 degrees, at most about 12 miles away, and shared between routes. Coast-to-coast trips use
  larger cells to stay under 400 points.
- Forecasts stay fresh for 60 minutes. If Open-Meteo refuses to answer, forecasts up to 24 hours old are used and
  `weatherOutdatedSince` gives their time.
- Each search logs its count: `Open-Meteo: 1 call, 277 points sent, 0 from cache`.

## Known limits

- OSRM's public server uses car speeds. It ignores truck speeds, low bridges and weight limits.
- ETAs do not include rest stops.
- About two new trips a minute, or 18 an hour the length of Dallas to Denver, fit in Open-Meteo's free plan. Past that,
  a trip that was not searched before gets a `rate_limited` error.
- The cache lives in memory. It is lost on restart, and several processes need a shared one.

## Data

[OSRM](https://project-osrm.org/) and [OpenStreetMap](https://www.openstreetmap.org/copyright),
[Open-Meteo](https://open-meteo.com/) (CC BY 4.0), [Photon](https://photon.komoot.io/),
[GeoNames](https://www.geonames.org/) (CC BY 4.0).
