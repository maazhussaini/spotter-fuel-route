"""Quick end-to-end check against the live routing API: python scripts/smoke.py"""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from routing.services.planner import build_trip  # noqa: E402

TRIPS = [
    ("Dallas, TX", "Los Angeles, CA"),
    ("New York, NY", "Miami, FL"),
    ("Chicago, IL", "Denver, CO"),
    ("Seattle, WA", "Boston, MA"),
    ("Austin, TX", "Houston, TX"),
]

for a, b in TRIPS:
    t = time.perf_counter()
    p = build_trip(a, b)
    dt = time.perf_counter() - t
    s = p["summary"]
    print(f"\n{a} -> {b}: {p['route']['distance_miles']} mi, ${s['total_fuel_cost']} "
          f"({s['total_gallons']} gal, {s['number_of_stops']} stops, {s['stations_considered']} considered) "
          f"in {dt:.2f}s {p['meta']['timing_ms']}")
    for x in p["fuel_stops"]:
        print(f"   {x['stop']}. mile {x['route_mile']:>7}  {x['city']}, {x['state']}  "
              f"${x['price_per_gallon']}  {x['gallons']} gal  ${x['cost']}  "
              f"(range on arrival {x['range_on_arrival_miles']})")

t = time.perf_counter()
build_trip(*TRIPS[0])
print(f"\ncached repeat: {(time.perf_counter() - t) * 1000:.1f} ms")
