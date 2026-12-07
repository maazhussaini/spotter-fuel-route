# Fuel Route API

A Django API that takes a start and finish location in the USA and returns:

- the driving route (GeoJSON + encoded polyline, plus a ready-made interactive map),
- the cost-effective places to buy fuel along it, for a truck with a **500-mile range** at **10 mpg**,
- the **total fuel cost** of the trip.

Built with Django 6.1 and Django REST Framework. Routing comes from the free public
[OSRM](https://project-osrm.org/) server. Fuel prices come from the supplied price file.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

```bash
curl "http://127.0.0.1:8000/api/route/?start=Dallas,%20TX&finish=Los%20Angeles,%20CA"
```

Open the `map_url` from the response in a browser to see the route and the stops on a map.

Run the tests (they mock the routing API, so they need no network):

```bash
pytest
```

## API

### `GET /api/route/?start=<location>&finish=<location>`
### `POST /api/route/` with `{"start": "...", "finish": "..."}`

A location can be:

| Form | Example | External calls |
|---|---|---|
| City and state | `Dallas, TX`, `St. Louis, Missouri` | none (resolved offline) |
| Coordinates | `32.7767,-96.7970` | none |
| Any other address | `1600 Pennsylvania Ave, Washington DC` | one Nominatim call |

Response (trimmed):

```json
{
  "map_url": "http://127.0.0.1:8000/api/route/map/?start=Dallas%2C+TX&finish=Los+Angeles%2C+CA",
  "start":  {"resolved": "Dallas, TX", "lat": 32.79, "lon": -96.77, "source": "census-gazetteer"},
  "finish": {"resolved": "Los Angeles, CA", "...": "..."},
  "route": {"distance_miles": 1451.2, "duration_hours": 25.09, "polyline6": "...", "geojson": {"type": "LineString", "coordinates": [[-96.77, 32.79], "..."]}},
  "fuel_stops": [
    {"stop": 1, "name": "RaceTrac #2626", "city": "Dallas", "state": "TX", "price_per_gallon": 2.864,
     "route_mile": 0.0, "range_on_arrival_miles": 0.0, "gallons": 18.5, "cost": 52.98, "lat": 32.79, "lon": -96.77},
    {"stop": 2, "name": "CEFCO #2089", "city": "Abilene", "state": "TX", "price_per_gallon": 2.766, "route_mile": 184.7, "gallons": 44.8, "cost": 123.9},
    {"stop": 3, "name": "DK", "city": "El Paso", "state": "TX", "price_per_gallon": 2.699, "route_mile": 632.7, "gallons": 50.0, "cost": 134.95},
    {"stop": 4, "name": "TCI PHOENIX", "city": "Phoenix", "state": "AZ", "price_per_gallon": 2.922, "route_mile": 1069.5, "gallons": 31.8, "cost": 92.93}
  ],
  "summary": {"number_of_stops": 4, "total_gallons": 145.1, "total_fuel_cost": 404.77, "average_price_per_gallon": 2.79, "stations_considered": 230},
  "assumptions": {"vehicle_range_miles": 500, "miles_per_gallon": 10, "corridor_miles": 10, "stop_penalty_usd": 15, "starts_with": "empty tank; ..."},
  "meta": {"cache": "miss", "external_api_calls": ["osrm"], "timing_ms": {"routing_api": 829, "optimisation": 31, "total": 857}}
}
```

### `GET /api/route/map/?start=...&finish=...`

The same trip as an HTML page: a Leaflet map (Esri street basemap, no API key) with the route, the fuel stops and a cost summary.
It reuses the cached result, so opening it after an API call makes no external calls.

Errors: `400` for bad or non-US input, `422` when part of the route has no station within range, `502` if the routing service is down.

## How it works

```
start, finish ──► resolve (offline Census lookup, else Nominatim)
              ──► OSRM: ONE route call (full geometry)
              ──► stations within 10 miles of the route  (KD-tree, in memory, ~5 ms)
              ──► dynamic programme for the cheapest fuel plan (~10-40 ms)
              ──► JSON + cache
```

**Few external calls.** City/state and coordinate inputs are resolved offline from the US Census
Gazetteer, so a normal request makes exactly **one** call, to OSRM. Free-form addresses add one
geocoding call each (three at most). Results are cached for 24 hours; a repeated request makes
**zero** calls and returns in under a millisecond.

**Fast.** All ~6,400 stations are loaded into memory at startup. Finding the ones along the route
uses a KD-tree built over the route's points, and the optimiser is vectorised with numpy. Our own
processing takes about 10-80 ms even coast to coast. The rest of the response time is the public
OSRM server (usually 0.5-2 s, occasionally slower).

**Station coordinates.** The price file has a city and state for each truck stop, but no
coordinates. Geocoding 8,000 addresses through a free API would take hours and break its usage
policy. Instead, `python manage.py build_stations` places each stop at its city's coordinate from
the US Census Gazetteer (public domain), and the result is committed as `routing/data/stations.csv`.
That matches **6,396 of 6,738** unique stops (95%). Most of the rest are small unincorporated places
or Canadian stops. Duplicate rows for the same stop keep the lowest price. City-level placement is
accurate to a few miles, which is why the route corridor is 10 miles wide.

### The optimiser

Choosing where to fuel is the classic fixed-route "gas station problem". The textbook greedy ("buy
just enough to reach the next cheaper station, otherwise fill up") gives the cheapest plan, but on
real data it produces silly stops, such as 0.2 gallons because a station two miles on is 3 cents
cheaper.

So the optimiser is a dynamic programme over (station, fuel left) that also charges a **$15 penalty
per stop**. A stop has to save at least that much to be worth the time. The penalty only shapes the
plan; it is never added to the reported fuel cost. On Dallas → Los Angeles this gives 4 stops
instead of 7, for $1.32 more fuel. Setting `STOP_PENALTY_USD=0` returns the strictly cheapest plan,
and the tests check that against brute force on random routes.

### Assumptions

- The truck **starts with an empty tank**, so the first fill is at the cheapest station within
  30 route miles of the origin. Every gallon burned on the trip is paid for:
  `total_gallons = distance / 10`.
- It may arrive at the destination empty.
- Detours off the highway to a station are reported (`off_route_miles`) but not counted as extra fuel.
- Prices are the retail prices in the supplied file.

All of these are settings and can be changed with environment variables: `VEHICLE_RANGE_MILES`,
`VEHICLE_MPG`, `CORRIDOR_MILES`, `START_WINDOW_MILES`, `STOP_PENALTY_USD`, `OSRM_URL`,
`ROUTE_CACHE_SECONDS`.

## Project layout

```
config/                     settings, urls
routing/
  views.py                  /api/route/ and /api/route/map/
  services/
    router.py               location resolution + the OSRM call
    places.py               offline city/state lookup (Census Gazetteer)
    stations.py             in-memory station table + route-corridor search
    optimizer.py            fuel-stop dynamic programme
    planner.py              ties it together, builds the response, caching
    geo.py                  polyline decoding, haversine, helpers
  management/commands/
    build_stations.py       one-off: price file + Gazetteer -> stations.csv
  data/                     fuel-prices.csv (input), stations.csv, us_places.csv
  templates/routing/map.html
  tests/                    optimiser (incl. brute-force check) and API tests
scripts/smoke.py            live end-to-end check on five real routes
```

## Rebuilding the station data

```bash
mkdir -p data/raw && cd data/raw
curl -LO https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip
curl -LO https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_cousubs_national.zip
unzip -o '*.zip' && cd ../..
python manage.py build_stations --fuel-csv routing/data/fuel-prices.csv \
  --gazetteer data/raw/2024_Gaz_place_national.txt --cousub data/raw/2024_Gaz_cousubs_national.txt
```

## Production notes

- The public OSRM demo server has no SLA. For production, run OSRM (or Valhalla/GraphHopper)
  yourself with a US extract. `OSRM_URL` is already a setting.
- Swap the local-memory cache for Redis so the cache is shared across workers.
- Geocoding stations by street address (a paid geocoder, or a one-off batch) would let the corridor
  shrink to about 1 mile and let detour distance count toward fuel.
