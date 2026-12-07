"""Small, dependency-free geometry helpers."""

from __future__ import annotations

import numpy as np

EARTH_RADIUS_MILES = 3958.7613

# Contiguous United States, generous box. The assignment says both points are in
# the USA; routing between the lower 48 and Alaska/Hawaii is not a driving route.
US_BOUNDS = {"min_lat": 24.0, "max_lat": 49.6, "min_lon": -125.0, "max_lon": -66.5}


def in_contiguous_us(lat: float, lon: float) -> bool:
    b = US_BOUNDS
    return b["min_lat"] <= lat <= b["max_lat"] and b["min_lon"] <= lon <= b["max_lon"]


def decode_polyline(encoded: str, precision: int = 6) -> np.ndarray:
    """Decode a Google-style encoded polyline into an (N, 2) array of [lat, lon]."""
    coords = []
    index = lat = lon = 0
    factor = 10 ** precision
    length = len(encoded)
    while index < length:
        for axis in (0, 1):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if axis == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lat / factor, lon / factor))
    return np.asarray(coords, dtype=float)


def haversine_miles(lat1, lon1, lat2, lon2):
    """Vectorised great-circle distance in miles."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def cumulative_miles(points: np.ndarray) -> np.ndarray:
    """Distance along the line from its first point, for every vertex."""
    seg = haversine_miles(points[:-1, 0], points[:-1, 1], points[1:, 0], points[1:, 1])
    return np.concatenate([[0.0], np.cumsum(seg)])


def to_unit_xyz(lat, lon) -> np.ndarray:
    """Lat/lon to 3-D unit vectors, so a KD-tree's Euclidean distance tracks great-circle distance."""
    lat, lon = np.radians(lat), np.radians(lon)
    return np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])


def chord_to_miles(chord):
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.clip(np.asarray(chord) / 2, 0, 1))


def miles_to_chord(miles: float) -> float:
    return float(2 * np.sin(miles / (2 * EARTH_RADIUS_MILES)))


def downsample(points: np.ndarray, max_points: int) -> np.ndarray:
    """Evenly thin a dense line for display, always keeping both ends."""
    if len(points) <= max_points:
        return points
    idx = np.linspace(0, len(points) - 1, max_points).round().astype(int)
    return points[np.unique(idx)]
