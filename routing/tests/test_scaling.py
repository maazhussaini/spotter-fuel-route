"""Caching, concurrency, resilience and payload-size behaviour of the API."""

import threading
import time
from unittest import mock

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle

from routing.services import planner, router

from .test_api import fake_osrm


@pytest.fixture(autouse=True)
def clean_state():
    cache.clear()
    router.osrm_breaker.reset()
    yield
    router.osrm_breaker.reset()


def osrm_code(code):
    def _get(*args, **kwargs):
        resp = mock.Mock(status_code=400)
        resp.json.return_value = {"code": code}
        return resp
    return _get


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_cache_is_keyed_on_resolved_location_not_spelling(get):
    client = APIClient()
    first = client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"}).json()
    second = client.get("/api/route/", {"start": "dallas tx", "finish": "El Paso,TX"}).json()
    assert get.call_count == 1
    assert second["meta"]["cache"] == "hit"
    assert second["start"]["query"] == "dallas tx"  # echoes this request, not the cached one
    assert second["summary"] == first["summary"]


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_polyline_only_on_request(get):
    client = APIClient()
    lean = client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"}).json()
    assert "polyline6" not in lean["route"]
    assert lean["route"]["geojson"]["coordinates"]
    full = client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX",
                                      "include": "polyline"}).json()
    assert full["route"]["polyline6"]


@mock.patch("routing.services.router.requests.Session.get", side_effect=osrm_code("NoRoute"))
def test_no_route_is_422_not_502(get):
    res = APIClient().get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"})
    assert res.status_code == 422


@mock.patch("routing.services.router.requests.Session.get", side_effect=osrm_code("InvalidUrl"))
def test_circuit_breaker_fails_fast_after_repeated_errors(get):
    client = APIClient()
    for _ in range(router.osrm_breaker.threshold):
        assert client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"}).status_code == 502
    calls_before = get.call_count
    res = client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"})
    assert res.status_code == 503
    assert res["Retry-After"] == "30"
    assert get.call_count == calls_before  # no call made while the circuit is open


def test_concurrent_identical_misses_make_one_routing_call():
    calls = []

    def slow_osrm(*args, **kwargs):
        calls.append(1)
        time.sleep(0.3)
        return fake_osrm()

    results, errors = [], []

    def worker():
        try:
            results.append(planner.build_trip("Dallas, TX", "El Paso, TX"))
        except Exception as exc:  # pragma: no cover - surfaced by the assert below
            errors.append(exc)

    with mock.patch("routing.services.router.requests.Session.get", side_effect=slow_osrm):
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors
    assert len(results) == 8
    assert len(calls) == 1
    assert sorted(r["meta"]["cache"] for r in results).count("miss") == 1


def test_nominatim_results_are_cached():
    def fake_nominatim(*args, **kwargs):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = [{"lat": "38.8977", "lon": "-77.0365", "display_name": "White House"}]
        return resp

    with mock.patch("routing.services.router.requests.Session.get", side_effect=fake_nominatim) as get:
        calls = []
        router.resolve_location("1600 Pennsylvania Ave NW, Washington DC", calls)
        router.resolve_location("1600  pennsylvania ave nw, washington dc", calls)
    assert get.call_count == 1
    assert calls == ["nominatim"]


def test_healthz():
    res = APIClient().get("/healthz")
    assert res.status_code == 200
    assert res.json()["stations"] > 6000


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_responses_are_gzipped(get):
    res = APIClient().get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"},
                          HTTP_ACCEPT_ENCODING="gzip")
    assert res["Content-Encoding"] == "gzip"


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_rate_limit(get):
    client = APIClient()
    with mock.patch.object(AnonRateThrottle, "THROTTLE_RATES", {"anon": "2/min"}):
        codes = [client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"}).status_code
                 for _ in range(3)]
    assert codes == [200, 200, 429]
