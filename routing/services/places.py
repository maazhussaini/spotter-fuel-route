"""Offline US place lookup (city, state -> lat/lon) built from the US Census Gazetteer.

Used twice:
* once, offline, to give every truck stop in the price file a coordinate
  (the file only has city and state), and
* at request time, to resolve "City, ST" inputs without calling any geocoding API.
"""

from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PLACES_CSV = DATA_DIR / "us_places.csv"

US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}
STATE_CODES = set(US_STATES.values())

_LSAD_SUFFIX = re.compile(
    r"\s+(city and borough|consolidated government.*|metropolitan government.*|"
    r"unified government.*|urban county|city|town|village|CDP|borough|municipality|"
    r"plantation|corporation)(\s*\(.*\))?$",
    re.IGNORECASE,
)


def normalize_city(name: str) -> str:
    """Upper-case, strip punctuation and expand ST/FT/MT so 'St. Louis' == 'Saint Louis'."""
    s = re.sub(r"[^A-Z ]", " ", name.upper())
    s = re.sub(r"\bST\b", "SAINT", s)
    s = re.sub(r"\bFT\b", "FORT", s)
    s = re.sub(r"\bMT\b", "MOUNT", s)
    # Compare without spaces so "Mc Calla" == "McCalla" and "De Forest" == "DeForest".
    return s.replace(" ", "")


def gazetteer_aliases(name: str) -> list[str]:
    """All names a Gazetteer entry should answer to, most specific first.

    'Town of Pecos city' -> Pecos; 'Nashville-Davidson metropolitan government (balance)'
    -> Nashville-Davidson, Nashville; 'Boise City city' -> Boise City, Boise.
    """
    raw = name.strip()
    base = _LSAD_SUFFIX.sub("", raw)
    base = re.sub(r"^(town|city|village) of\s+", "", base, flags=re.IGNORECASE)
    out = [raw, base]
    if "-" in base:
        out.append(base.split("-")[0])
    if re.search(r"\scity$", base, re.IGNORECASE):
        out.append(re.sub(r"\s+city$", "", base, flags=re.IGNORECASE))
    return out


@lru_cache(maxsize=1)
def load_places() -> dict[tuple[str, str], tuple[float, float]]:
    places: dict[tuple[str, str], tuple[float, float]] = {}
    with PLACES_CSV.open(newline="") as fh:
        for row in csv.DictReader(fh):
            places[(row["state"], row["name"])] = (float(row["lat"]), float(row["lon"]))
    return places


def lookup_city(city: str, state: str) -> tuple[float, float] | None:
    return load_places().get((state.strip().upper(), normalize_city(city)))


def parse_city_state(text: str) -> tuple[str, str] | None:
    """'Dallas, TX' / 'Dallas, Texas' / 'Dallas TX' -> ('Dallas', 'TX')."""
    text = text.strip()
    if "," in text:
        city, _, state = text.rpartition(",")
    else:
        city, _, state = text.rpartition(" ")
    state = state.strip().upper().replace(".", "")
    state = US_STATES.get(state, state)
    # Tolerate trailing ", USA" / ", United States".
    if state in {"USA", "US", "UNITED STATES"} and "," in city:
        return parse_city_state(city)
    if state in STATE_CODES and city.strip():
        return city.strip(), state
    return None
