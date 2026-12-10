"""Location resolution and the single call to the routing API.

External API budget per request:
  * "City, ST" or "lat,lon" inputs are resolved offline (Census Gazetteer), so a
    typical request makes exactly ONE external call: the OSRM route.
  * Free-form addresses fall back to Nominatim (OpenStreetMap), one call each,
    so the worst case is three calls.
Results are cached, so repeating a request makes no external calls at all.

Resilience: one pooled HTTP session per process (connection reuse, bounded retries on
429/5xx), separate connect/read timeouts, and a small circuit breaker so a dead routing
service makes requests fail fast instead of tying up every worker.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .geo import in_contiguous_us
from .places import lookup_city, parse_city_state

_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


class LocationError(ValueError):
    pass


class NoRouteError(LocationError):
    """Both points are valid but there is no driving route between them (HTTP 422)."""


class RoutingError(RuntimeError):
    """The routing or geocoding service failed (HTTP 502)."""


class ServiceUnavailable(RoutingError):
    """The circuit breaker is open or the geocoder is rate limited (HTTP 503)."""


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


_session_lock = threading.Lock()
_shared_session: requests.Session | None = None


def _session() -> requests.Session:
    """One pooled session per process: keep-alive and TLS reuse, bounded retries."""
    global _shared_session
    if _shared_session is None:
        with _session_lock:
            if _shared_session is None:
                retry = Retry(
                    total=2, connect=2, read=0, backoff_factor=0.3,
                    status_forcelist=(429, 502, 503, 504), allowed_methods=frozenset({"GET"}),
                    respect_retry_after_header=False, raise_on_status=False,
                )
                adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=32)
                s = requests.Session()
                s.headers["User-Agent"] = settings.HTTP_USER_AGENT
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                _shared_session = s
    return _shared_session


def _timeout() -> tuple[float, float]:
    return (settings.EXTERNAL_CONNECT_TIMEOUT_SECONDS, settings.EXTERNAL_READ_TIMEOUT_SECONDS)


class CircuitBreaker:
    """Open after `threshold` consecutive failures; allow a trial call after `cooldown` s."""

    def __init__(self, name: str, threshold: int, cooldown: float):
        self.name, self.threshold, self.cooldown = name, threshold, cooldown
        self._failures = 0
        self._opened_at = 0.0
        self._lock = threading.Lock()

    def before_call(self) -> None:
        with self._lock:
            if self._failures >= self.threshold and time.monotonic() - self._opened_at < self.cooldown:
                raise ServiceUnavailable(f"{self.name} is temporarily unavailable; try again shortly.")

    def record(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._failures = 0
            else:
                self._failures += 1
                if self._failures >= self.threshold:
                    self._opened_at = time.monotonic()

    def reset(self) -> None:
        self.record(True)


osrm_breaker = CircuitBreaker("Routing service", threshold=5, cooldown=30.0)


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


def _nominatim_slot(wait_seconds: float = 2.0) -> None:
    """Honour Nominatim's 1 request/second policy across every worker sharing the cache."""
    deadline = time.monotonic() + wait_seconds
    while True:
        if cache.add(f"nominatim:slot:{int(time.time())}", 1, timeout=2):
            return
        if time.monotonic() >= deadline:
            raise ServiceUnavailable("Geocoding is rate limited; try again in a second.")
        time.sleep(1.0 - (time.time() % 1.0) + 0.01)


def _nominatim(text: str, calls: list[str]) -> Location:
    norm = " ".join(text.lower().split())
    key = "geocode:" + hashlib.sha1(norm.encode()).hexdigest()
    hit = cache.get(key)
    if hit is not None:
        if hit == "":  # cached "not found"
            raise LocationError(f"Could not find '{text}' in the USA.")
        return Location(text, hit["label"], hit["lat"], hit["lon"], "nominatim")

    _nominatim_slot()
    calls.append("nominatim")
    try:
        resp = _session().get(
            settings.NOMINATIM_URL,
            params={"q": text, "format": "jsonv2", "limit": 1, "countrycodes": "us"},
            timeout=_timeout(),
        )
        resp.raise_for_status()
        results = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise RoutingError(f"Geocoding service unavailable: {exc}") from exc
    if not results:
        cache.set(key, "", settings.GEOCODE_CACHE_SECONDS)
        raise LocationError(f"Could not find '{text}' in the USA.")
    r = results[0]
    loc = Location(text, r.get("display_name", text), float(r["lat"]), float(r["lon"]), "nominatim")
    cache.set(key, {"label": loc.label, "lat": loc.lat, "lon": loc.lon}, settings.GEOCODE_CACHE_SECONDS)
    return loc


# OSRM answers these when the inputs are fine but no road connects them.
_NO_ROUTE_CODES = {"NoRoute", "NoSegment"}


def fetch_route(start: Location, finish: Location, calls: list[str]) -> Route:
    osrm_breaker.before_call()
    calls.append("osrm")
    url = f"{settings.OSRM_URL}/route/v1/driving/{start.lon},{start.lat};{finish.lon},{finish.lat}"
    try:
        resp = _session().get(
            url,
            params={"overview": "full", "geometries": "polyline6", "steps": "false"},
            timeout=_timeout(),
        )
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        osrm_breaker.record(False)
        raise RoutingError(f"Routing service unavailable: {exc}") from exc
    code = data.get("code")
    if code in _NO_ROUTE_CODES:
        osrm_breaker.record(True)  # the service answered; the trip itself is impossible
        raise NoRouteError("No driving route connects these two locations.")
    if code != "Ok" or not data.get("routes"):
        osrm_breaker.record(False)
        raise RoutingError(f"Routing service error ({code or getattr(resp, 'status_code', '?')}).")
    osrm_breaker.record(True)
    r = data["routes"][0]
    return Route(
        polyline=r["geometry"],
        distance_miles=r["distance"] / 1609.344,
        duration_hours=r["duration"] / 3600,
    )
