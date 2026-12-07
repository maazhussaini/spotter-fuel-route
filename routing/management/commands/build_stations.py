"""One-off data build: give every truck stop in the fuel price file a coordinate.

The price file has city + state but no lat/lon. Geocoding ~8k addresses through a
free API would take hours and hammer it, so stations are placed at their city's
coordinate from the US Census Gazetteer (public domain). That is accurate to a few
miles, which is enough to decide whether a stop is on the route corridor.

    python manage.py build_stations --fuel-csv path/to/fuel-prices.csv \
        --gazetteer data/raw/2024_Gaz_place_national.txt \
        [--cousub data/raw/2024_Gaz_cousubs_national.txt]

Outputs routing/data/us_places.csv and routing/data/stations.csv (both committed,
so the app never needs the raw files at runtime).
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand

from routing.services.places import DATA_DIR, PLACES_CSV, gazetteer_aliases, normalize_city

STATIONS_CSV = DATA_DIR / "stations.csv"


def read_gazetteer(path: Path, places: dict, overwrite: bool) -> None:
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = [h.strip() for h in next(reader)]
        i_state, i_name = header.index("USPS"), header.index("NAME")
        i_lat, i_lon = header.index("INTPTLAT"), header.index("INTPTLONG")
        for row in reader:
            coord = (float(row[i_lat]), float(row[i_lon].strip()))
            for n, alias in enumerate(gazetteer_aliases(row[i_name])):
                key = (row[i_state].strip(), normalize_city(alias))
                # The entry's own name may overwrite; derived aliases never do.
                if key not in places or (overwrite and n <= 1):
                    places[key] = coord


class Command(BaseCommand):
    help = "Build routing/data/stations.csv (truck stops with coordinates) and us_places.csv."

    def add_arguments(self, parser):
        parser.add_argument("--fuel-csv", required=True)
        parser.add_argument("--gazetteer", required=True, help="Census Gazetteer places file")
        parser.add_argument("--cousub", help="Optional Census county-subdivisions file (townships)")

    def handle(self, *args, **opts):
        places: dict[tuple[str, str], tuple[float, float]] = {}
        if opts["cousub"]:
            read_gazetteer(Path(opts["cousub"]), places, overwrite=True)
        # Incorporated places / CDPs win over townships of the same name.
        read_gazetteer(Path(opts["gazetteer"]), places, overwrite=True)

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with PLACES_CSV.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["state", "name", "lat", "lon"])
            for (state, name), (lat, lon) in sorted(places.items()):
                w.writerow([state, name, f"{lat:.6f}", f"{lon:.6f}"])

        # The price file lists some stops twice (same OPIS id, name variants).
        # Keep the cheapest price per id.
        best: dict[str, dict] = {}
        with open(opts["fuel_csv"], newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                sid = row["OPIS Truckstop ID"].strip()
                price = float(row["Retail Price"])
                if sid not in best or price < best[sid]["price"]:
                    best[sid] = {
                        "id": sid,
                        "name": row["Truckstop Name"].strip(),
                        "address": row["Address"].strip(),
                        "city": row["City"].strip(),
                        "state": row["State"].strip(),
                        "price": price,
                    }

        missed: Counter = Counter()
        written = 0
        with STATIONS_CSV.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["id", "name", "address", "city", "state", "price", "lat", "lon"])
            for st in best.values():
                coord = places.get((st["state"], normalize_city(st["city"])))
                if coord is None:
                    missed[(st["city"], st["state"])] += 1
                    continue
                w.writerow([st["id"], st["name"], st["address"], st["city"], st["state"],
                            f"{st['price']:.4f}", f"{coord[0]:.6f}", f"{coord[1]:.6f}"])
                written += 1

        self.stdout.write(self.style.SUCCESS(
            f"{len(places)} places; {written}/{len(best)} unique stations geocoded "
            f"({len(best) - written} unmatched)."))
        if missed:
            self.stdout.write("Top unmatched: " + ", ".join(
                f"{c}, {s} ({n})" for (c, s), n in missed.most_common(25)))
