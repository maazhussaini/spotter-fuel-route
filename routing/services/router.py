"""Location resolution and the single call to the routing API.

External API budget per request:
  * "City, ST" or "lat,lon" inputs are resolved offline (Census Gazetteer), so a
    typical request makes exactly ONE external call: the OSRM route.
  * Free-form addresses fall back to Nominatim (OpenStreetMap), one call each,
    so the worst case is three calls.
Results are cached, so repeating a request makes no external calls at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import requests
from django.conf import settings

from .geo import in_contiguous_us
from .places import lookup_city, parse_city_state

_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


class LocationError(ValueError):
    pass


class RoutingError(RuntimeError):
    pass


@dataclass
class Location:
    query: str
    label: str
    lat: float
    lon: float
    source: str  # "coordinates" | "census-gazetteer" | "nominatim"


@dataclass
class Route:
    polyline: str  # encoded, precision 6
    distance_miles: float
    duration_hours: float


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = settings.HTTP_USER_AGENT
    return s


def resolve_location(text: str, calls: list[str]) -> Location:
    if not text or not text.strip():
        raise LocationError("Location is empty.")
    text = text.strip()

    m = _LATLON.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        loc = Location(text, f"{lat:.5f}, {lon:.5f}", lat, lon, "coordinates")
    else:
        parsed = parse_city_state(text)
        coord = lookup_city(*parsed) if parsed else None
        if coord:
            loc = Location(text, f"{parsed[0]}, {parsed[1]}", coord[0], coord[1], "census-gazetteer")
        else:
            loc = _nominatim(text, calls)

    if not in_contiguous_us(loc.lat, loc.lon):
        raise LocationError(f"'{text}' is not in the contiguous United States.")
    return loc


def _nominatim(text: str, calls: list[str]) -> Location:
    calls.append("nominatim")
    try:
        resp = _session().get(
            settings.NOMINATIM_URL,
            params={"q": text, "format": "jsonv2", "limit": 1, "countrycodes": "us"},
            timeout=settings.EXTERNAL_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise RoutingError(f"Geocoding service unavailable: {exc}") from exc
    if not results:
        raise LocationError(f"Could not find '{text}' in the USA.")
    r = results[0]
    return Location(text, r.get("display_name", text), float(r["lat"]), float(r["lon"]), "nominatim")


def fetch_route(start: Location, finish: Location, calls: list[str]) -> Route:
    calls.append("osrm")
    url = f"{settings.OSRM_URL}/route/v1/driving/{start.lon},{start.lat};{finish.lon},{finish.lat}"
    try:
        resp = _session().get(
            url,
            params={"overview": "full", "geometries": "polyline6", "steps": "false"},
            timeout=settings.EXTERNAL_TIMEOUT_SECONDS,
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise RoutingError(f"Routing service unavailable: {exc}") from exc
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError(f"No driving route found ({data.get('code', resp.status_code)}).")
    r = data["routes"][0]
    return Route(
        polyline=r["geometry"],
        distance_miles=r["distance"] / 1609.344,
        duration_hours=r["duration"] / 3600,
    )
