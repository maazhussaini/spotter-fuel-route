"""In-memory index of truck stops, loaded once per process.

~6.4k stations fit comfortably in memory; a KD-tree over the *route* lets us find
every station inside the route corridor in a few milliseconds, with no database
round trips and no external calls.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from .geo import chord_to_miles, to_unit_xyz

STATIONS_CSV = Path(__file__).resolve().parent.parent / "data" / "stations.csv"


@dataclass(frozen=True)
class StationTable:
    ids: np.ndarray
    names: np.ndarray
    addresses: np.ndarray
    cities: np.ndarray
    states: np.ndarray
    prices: np.ndarray  # USD per gallon
    lat: np.ndarray
    lon: np.ndarray
    xyz: np.ndarray

    def __len__(self) -> int:
        return len(self.ids)

    def record(self, i: int) -> dict:
        return {
            "id": str(self.ids[i]),
            "name": str(self.names[i]),
            "address": str(self.addresses[i]),
            "city": str(self.cities[i]),
            "state": str(self.states[i]),
            "price_per_gallon": round(float(self.prices[i]), 3),
            "lat": float(self.lat[i]),
            "lon": float(self.lon[i]),
        }


@lru_cache(maxsize=1)
def load_stations(path: Path = STATIONS_CSV) -> StationTable:
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    lat = np.array([float(r["lat"]) for r in rows])
    lon = np.array([float(r["lon"]) for r in rows])
    return StationTable(
        ids=np.array([r["id"] for r in rows]),
        names=np.array([r["name"] for r in rows]),
        addresses=np.array([r["address"] for r in rows]),
        cities=np.array([r["city"] for r in rows]),
        states=np.array([r["state"] for r in rows]),
        prices=np.array([float(r["price"]) for r in rows]),
        lat=lat,
        lon=lon,
        xyz=to_unit_xyz(lat, lon),
    )


@dataclass(frozen=True)
class CorridorStation:
    index: int          # row in the StationTable
    route_mile: float   # where along the route the station is reached
    off_route_miles: float
    price: float


def stations_along_route(
    route_points: np.ndarray,
    route_miles: np.ndarray,
    corridor_miles: float,
    table: StationTable | None = None,
) -> list[CorridorStation]:
    """Stations within `corridor_miles` of the route, ordered by distance along it."""
    table = table or load_stations()
    tree = cKDTree(to_unit_xyz(route_points[:, 0], route_points[:, 1]))

    # Cheap prefilter: only stations inside the route's bounding box (+ margin).
    margin = corridor_miles / 69.0 + 0.5
    lat_min, lon_min = route_points.min(axis=0) - margin
    lat_max, lon_max = route_points.max(axis=0) + margin
    mask = (table.lat >= lat_min) & (table.lat <= lat_max) & (table.lon >= lon_min) & (table.lon <= lon_max)
    candidates = np.nonzero(mask)[0]
    if len(candidates) == 0:
        return []

    chord, nearest_vertex = tree.query(table.xyz[candidates])
    off_route = chord_to_miles(chord)
    keep = off_route <= corridor_miles

    found = [
        CorridorStation(
            index=int(i),
            route_mile=float(route_miles[v]),
            off_route_miles=float(d),
            price=float(table.prices[i]),
        )
        for i, v, d in zip(candidates[keep], nearest_vertex[keep], off_route[keep])
    ]
    found.sort(key=lambda s: (s.route_mile, s.price))
    return found
