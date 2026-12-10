from unittest import mock

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from routing.services import router
from routing.services.geo import decode_polyline
from routing.services.places import parse_city_state


def encode_polyline(points, precision=6):
    """Minimal encoder so tests can build a fake OSRM geometry."""
    out, prev = [], [0, 0]
    factor = 10 ** precision
    for lat, lon in points:
        for axis, value in enumerate((lat, lon)):
            v = int(round(value * factor))
            delta, prev[axis] = v - prev[axis], v
            delta = ~(delta << 1) if delta < 0 else delta << 1
            while delta >= 0x20:
                out.append(chr((0x20 | (delta & 0x1F)) + 63))
                delta >>= 5
            out.append(chr(delta + 63))
    return "".join(out)


# Straight-ish line Dallas -> El Paso along I-20/I-10 (enough to cross real stations).
LINE = [(32.7767, -96.797), (32.45, -99.73), (31.99, -102.08), (31.76, -106.49)]


def fake_osrm(*args, **kwargs):
    resp = mock.Mock()
    resp.json.return_value = {
        "code": "Ok",
        "routes": [{"geometry": encode_polyline(LINE), "distance": 635 * 1609.344, "duration": 9 * 3600}],
    }
    return resp


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    router.osrm_breaker.reset()


def test_polyline_round_trip():
    decoded = decode_polyline(encode_polyline(LINE))
    assert decoded.shape == (4, 2)
    assert decoded[0][0] == pytest.approx(32.7767)


@pytest.mark.parametrize("text, expected", [
    ("Dallas, TX", ("Dallas", "TX")),
    ("St. Louis, Missouri", ("St. Louis", "MO")),
    ("Los Angeles CA", ("Los Angeles", "CA")),
    ("Miami, FL, USA", ("Miami", "FL")),
    ("Paris, France", None),
])
def test_parse_city_state(text, expected):
    assert parse_city_state(text) == expected


def test_city_inputs_resolve_offline_and_make_one_external_call():
    calls = []
    loc = router.resolve_location("Dallas, TX", calls)
    assert loc.source == "census-gazetteer"
    assert calls == []


def test_rejects_locations_outside_the_us():
    with pytest.raises(router.LocationError):
        router.resolve_location("48.85, 2.35", [])


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_route_endpoint(get):
    client = APIClient()
    res = client.get("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"})
    assert res.status_code == 200, res.content
    body = res.json()
    assert body["meta"]["external_api_calls"] == ["osrm"]
    assert body["fuel_stops"], "expected at least one fuel stop"
    assert body["summary"]["total_gallons"] == pytest.approx(63.5, abs=0.2)
    assert body["summary"]["total_fuel_cost"] == pytest.approx(
        sum(s["cost"] for s in body["fuel_stops"]), abs=0.05)
    assert body["route"]["geojson"]["type"] == "LineString"
    assert "map_url" in body

    # Same request again: served from cache, no external call.
    res2 = client.post("/api/route/", {"start": "Dallas, TX", "finish": "El Paso, TX"}, format="json")
    assert res2.json()["meta"]["cache"] == "hit"
    assert get.call_count == 1


@mock.patch("routing.services.router.requests.Session.get", side_effect=fake_osrm)
def test_map_endpoint_renders_html(get):
    res = APIClient().get("/api/route/map/", {"start": "Dallas, TX", "finish": "El Paso, TX"})
    assert res.status_code == 200
    assert b"leaflet" in res.content


def test_missing_parameters():
    res = APIClient().get("/api/route/", {"start": "Dallas, TX"})
    assert res.status_code == 400
