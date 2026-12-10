"""Cheapest fuel plan along a fixed route (dynamic programming).

Problem
    The route is fixed. Stations sit at known mile markers with known prices. The
    truck holds `tank_range_miles` of fuel and burns 1 gallon per `mpg` miles. Choose
    where to stop and how much to buy so the trip costs the least.

Why not the textbook greedy?
    The greedy ("buy just enough to reach the next cheaper station, else fill up") is
    cost-optimal, but on real data it produces silly plans: 0.2 gallons at one stop
    because a station two miles further is 3 cents cheaper. So each stop also carries
    a small `stop_penalty` (default $15, i.e. "a stop must save at least that much to
    be worth the time"). The penalty steers the choice of stops only; it is never added
    to the reported fuel cost. With `stop_penalty=0` this returns the exact optimum.

Method
    Fuel is tracked in whole miles of range (0..R). Walking stations from the
    destination backwards:

        W_i(g) = V_{i+1}(g - d_i)                      # leave station i with g miles
        V_i(f) = min( W_i(f),                          # drive past
                      P + min_{g >= f} [W_i(g) + (g - f) * c_i] )   # stop, fill to g

    where c_i is the cost of one mile of fuel at station i (price / mpg). The inner
    min is a suffix-minimum, so each station costs O(R) with numpy: about 1 ms per
    100 stations for a 500-mile tank.

Assumptions (also echoed in the API response)
    * The truck leaves the origin with an empty tank. Stations within
      `start_window_miles` of the origin count as "at the origin", so the first fill
      happens at the cheapest of them.
    * The truck may arrive at the destination empty.
    * Station positions come from the route; off-route detour miles are reported but
      not burned (the corridor is kept narrow for that reason).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .stations import CorridorStation

INF = float("inf")


class NoFuelPlan(Exception):
    """Raised when some stretch of the route has no reachable station."""


@dataclass
class FuelStop:
    station: CorridorStation
    gallons: float
    cost: float
    fuel_before_miles: float  # range left on arrival


@dataclass
class FuelPlan:
    stops: list[FuelStop] = field(default_factory=list)
    total_gallons: float = 0.0
    total_cost: float = 0.0


def plan_fuel_stops(
    stations: list[CorridorStation],
    route_length_miles: float,
    tank_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_window_miles: float = 30.0,
    stop_penalty: float = 15.0,
) -> FuelPlan:
    if route_length_miles <= 0:
        return FuelPlan()
    if not stations:
        raise NoFuelPlan("No fuel stations found along this route.")

    stations = sorted(stations, key=lambda s: (s.route_mile, s.price))
    if stations[0].route_mile > tank_range_miles:
        raise NoFuelPlan("No fuel station within range of the origin.")

    R = int(tank_range_miles)
    total = int(round(route_length_miles))
    window = max(start_window_miles, stations[0].route_mile)

    # Integer positions; stations near the origin are treated as at mile 0.
    pos = np.array([0 if s.route_mile <= window else int(round(s.route_mile)) for s in stations])
    pos = np.minimum(pos, total)
    cost_per_mile = np.array([s.price / mpg for s in stations])
    n = len(stations)

    _check_gaps(pos, total, R)

    levels = np.arange(R + 1)
    V = np.zeros(R + 1)  # value at the destination: nothing left to buy
    next_pos = total
    stop_target = np.empty((n, R + 1), dtype=np.int32)  # fill-to level if we stop, else -1

    for i in range(n - 1, -1, -1):
        d = next_pos - pos[i]
        # W(g): cost-to-go after leaving station i with g miles of range.
        W = np.full(R + 1, INF)
        if d <= R:
            W[d:] = V[: R + 1 - d]
        M = W + levels * cost_per_mile[i]
        # Suffix minimum of M and where it is attained.
        suffix_min = np.minimum.accumulate(M[::-1])[::-1]
        suffix_arg = _suffix_argmin(M, suffix_min)
        stop_cost = stop_penalty + suffix_min - levels * cost_per_mile[i]
        take_stop = stop_cost < W
        V = np.where(take_stop, stop_cost, W)
        stop_target[i] = np.where(take_stop, suffix_arg, -1)
        next_pos = pos[i]

    # Arriving at the first station (mile 0 or the first one reachable) with whatever
    # range is left from the origin: the truck starts empty at mile 0.
    fuel = 0 - pos[0]
    if fuel < 0:
        # Should not happen: the first station is always clamped to mile 0.
        raise NoFuelPlan("No fuel station near the origin.")
    if not np.isfinite(V[fuel]):
        raise NoFuelPlan("No feasible fuel plan for this route with a "
                         f"{tank_range_miles:.0f}-mile range.")

    plan = FuelPlan()
    for i in range(n):
        target = stop_target[i, fuel]
        if target >= 0:
            miles = target - fuel
            gallons = miles / mpg
            cost = gallons * stations[i].price
            plan.stops.append(FuelStop(stations[i], gallons, cost, float(fuel)))
            plan.total_gallons += gallons
            plan.total_cost += cost
            fuel = int(target)
        nxt = pos[i + 1] if i + 1 < n else total
        fuel -= nxt - pos[i]
    return plan


def _suffix_argmin(a: np.ndarray, suffix_min: np.ndarray | None = None) -> np.ndarray:
    """For each index f, the smallest g >= f where a[g] equals min(a[f:])."""
    if suffix_min is None:
        suffix_min = np.minimum.accumulate(a[::-1])[::-1]
    idx = np.arange(len(a))
    # g is a "record" if it attains the minimum of everything from g onwards; the
    # answer for f is the first record at or after f.
    records = np.where(a <= suffix_min, idx, len(a))
    return np.minimum.accumulate(records[::-1])[::-1]


def _check_gaps(pos: np.ndarray, total: int, R: int) -> None:
    stops = np.concatenate([np.unique(pos), [total]])
    gaps = np.diff(stops)
    if len(gaps) and gaps.max() > R:
        k = int(np.argmax(gaps))
        raise NoFuelPlan(
            f"No fuel station within {R} miles after mile {int(stops[k])} of the route."
        )
