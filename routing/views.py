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
from .services.router import LocationError, RoutingError


class TripRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, help_text='"Dallas, TX", "32.77,-96.79" or an address')
    finish = serializers.CharField(max_length=200)


def _plan(data) -> tuple[dict | None, Response | None]:
    ser = TripRequestSerializer(data=data)
    if not ser.is_valid():
        return None, Response({"errors": ser.errors}, status=status.HTTP_400_BAD_REQUEST)
    try:
        return build_trip(ser.validated_data["start"], ser.validated_data["finish"]), None
    except LocationError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except NoFuelPlan as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except RoutingError as exc:
        return None, Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)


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
        payload, error = _plan(data)
        if error:
            return error
        query = urlencode({"start": payload["start"]["query"], "finish": payload["finish"]["query"]})
        payload = {"map_url": request.build_absolute_uri(f"{reverse('trip-map')}?{query}"), **payload}
        return Response(payload)


class TripMapView(APIView):
    """The same trip rendered as an interactive Leaflet map (served from the cache when warm)."""

    def get(self, request):
        payload, error = _plan(request.query_params)
        if error:
            return error
        response = render(request, "routing/map.html", {"trip": payload})
        add_never_cache_headers(response)
        return response
