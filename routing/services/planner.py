"""Glue: inputs -> route -> corridor stations -> fuel plan -> response payload."""

from __future__ import annotations

import hashlib
import time

from django.conf import settings
from django.core.cache import cache

from .geo import cumulative_miles, decode_polyline, downsample
from .optimizer import plan_fuel_stops
from .router import fetch_route, resolve_location
from .stations import load_stations, stations_along_route

CACHE_VERSION = "v1"


def cache_key(start: str, finish: str) -> str:
    raw = f"{CACHE_VERSION}|{start.strip().lower()}|{finish.strip().lower()}"
    return "route:" + hashlib.sha1(raw.encode()).hexdigest()


def build_trip(start: str, finish: str) -> dict:
    """Return the full trip payload, using the cache when possible."""
    key = cache_key(start, finish)
    cached = cache.get(key)
    if cached is not None:
        payload = dict(cached)
        payload["meta"] = {**cached["meta"], "cache": "hit", "external_api_calls": []}
        return payload

    t0 = time.perf_counter()
    calls: list[str] = []
    origin = resolve_location(start, calls)
    destination = resolve_location(finish, calls)
    route = fetch_route(origin, destination, calls)
    t_route = time.perf_counter()

    points = decode_polyline(route.polyline, precision=6)
    miles_geo = cumulative_miles(points)
    # Scale the polyline's length to OSRM's road distance so mile markers agree.
    scale = route.distance_miles / miles_geo[-1] if miles_geo[-1] > 0 else 1.0
    route_miles = miles_geo * scale

    table = load_stations()
    corridor = stations_along_route(points, route_miles, settings.CORRIDOR_MILES, table)
    plan = plan_fuel_stops(
        corridor,
        route.distance_miles,
        tank_range_miles=settings.VEHICLE_RANGE_MILES,
        mpg=settings.VEHICLE_MPG,
        start_window_miles=settings.START_WINDOW_MILES,
        stop_penalty=settings.STOP_PENALTY_USD,
    )
    t_done = time.perf_counter()

    stops = []
    for n, stop in enumerate(plan.stops, start=1):
        s = stop.station
        stops.append({
            "stop": n,
            **table.record(s.index),
            "route_mile": round(s.route_mile, 1),
            "off_route_miles": round(s.off_route_miles, 1),
            "range_on_arrival_miles": round(stop.fuel_before_miles, 1),
            "gallons": round(stop.gallons, 2),
            "cost": round(stop.cost, 2),
        })

    line = downsample(points, settings.MAX_GEOJSON_POINTS)
    payload = {
        "start": _loc(origin),
        "finish": _loc(destination),
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_hours, 2),
            "polyline6": route.polyline,
            "geojson": {
                "type": "LineString",
                "coordinates": [[round(lon, 5), round(lat, 5)] for lat, lon in line],
            },
        },
        "fuel_stops": stops,
        "summary": {
            "number_of_stops": len(stops),
            "total_gallons": round(plan.total_gallons, 2),
            "total_fuel_cost": round(plan.total_cost, 2),
            "average_price_per_gallon": (
                round(plan.total_cost / plan.total_gallons, 3) if plan.total_gallons else None
            ),
            "stations_considered": len(corridor),
        },
        "assumptions": {
            "vehicle_range_miles": settings.VEHICLE_RANGE_MILES,
            "miles_per_gallon": settings.VEHICLE_MPG,
            "corridor_miles": settings.CORRIDOR_MILES,
            "stop_penalty_usd": settings.STOP_PENALTY_USD,
            "starts_with": "empty tank; first fill at the cheapest station within "
                           f"{settings.START_WINDOW_MILES:.0f} route miles of the origin",
        },
        "meta": {
            "cache": "miss",
            "external_api_calls": calls,
            "timing_ms": {
                "routing_api": round((t_route - t0) * 1000),
                "optimisation": round((t_done - t_route) * 1000),
                "total": round((t_done - t0) * 1000),
            },
        },
    }
    cache.set(key, payload, settings.ROUTE_CACHE_SECONDS)
    return payload


def _loc(loc) -> dict:
    return {"query": loc.query, "resolved": loc.label, "lat": loc.lat, "lon": loc.lon, "source": loc.source}
