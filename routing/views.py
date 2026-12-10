from __future__ import annotations

from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .services.optimizer import NoFuelPlan
from .services.planner import build_trip
from .services.router import LocationError, NoRouteError, RoutingError, ServiceUnavailable
from .services.stations import load_stations


class TripRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, help_text='"Dallas, TX", "32.77,-96.79" or an address')
    finish = serializers.CharField(max_length=200)
    include = serializers.CharField(
        max_length=50, required=False, default="",
        help_text='Comma-separated extras. "polyline" adds the full-resolution encoded route.',
    )


def _plan(data) -> tuple[dict | None, set[str], Response | None]:
    ser = TripRequestSerializer(data=data)
    if not ser.is_valid():
        return None, set(), Response({"errors": ser.errors}, status=status.HTTP_400_BAD_REQUEST)
    include = {part.strip() for part in ser.validated_data["include"].split(",") if part.strip()}
    try:
        return build_trip(ser.validated_data["start"], ser.validated_data["finish"]), include, None
    except (NoRouteError, NoFuelPlan) as exc:
        return None, include, Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except LocationError as exc:
        return None, include, Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except ServiceUnavailable as exc:
        return None, include, Response(
            {"error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "30"})
    except RoutingError as exc:
        return None, include, Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)


def _without_polyline(payload: dict) -> dict:
    """The full-resolution polyline is ~85% of the response; send it only on request.
    The GeoJSON line (downsampled) is always there for drawing the route."""
    route = {k: v for k, v in payload["route"].items() if k != "polyline6"}
    return {**payload, "route": route}


class TripView(APIView):
    """Plan a route between two US locations with the cheapest fuel stops.

    GET  /api/route/?start=Dallas, TX&finish=Los Angeles, CA
    POST /api/route/  {"start": "...", "finish": "..."}
    """

    def get(self, request):
        return self._respond(request, request.query_params)

    def post(self, request):
        return self._respond(request, request.data)

    def _respond(self, request, data):
        payload, include, error = _plan(data)
        if error:
            return error
        if "polyline" not in include:
            payload = _without_polyline(payload)
        query = urlencode({"start": payload["start"]["query"], "finish": payload["finish"]["query"]})
        payload = {"map_url": request.build_absolute_uri(f"{reverse('trip-map')}?{query}"), **payload}
        return Response(payload)


class TripMapView(APIView):
    """The same trip rendered as an interactive Leaflet map (served from the cache when warm)."""

    def get(self, request):
        payload, _, error = _plan(request.query_params)
        if error:
            return error
        response = render(request, "routing/map.html", {"trip": _without_polyline(payload)})
        add_never_cache_headers(response)
        return response


class HealthView(APIView):
    """Liveness/readiness probe: the station table is loaded. Not throttled."""

    throttle_classes: list = []

    def get(self, request):
        return Response({"status": "ok", "stations": len(load_stations())})
