import itertools
import random

import pytest

from routing.services.optimizer import NoFuelPlan, plan_fuel_stops
from routing.services.stations import CorridorStation


def st(i, mile, price):
    return CorridorStation(index=i, route_mile=mile, off_route_miles=0.0, price=price)


def brute_force_cost(stations, total, R, mpg):
    """Exhaustive optimum for tiny instances: try every subset of stops, and for
    each subset buy greedily (cheapest-first is optimal once stops are fixed)."""
    best = float("inf")
    stations = sorted(stations, key=lambda s: s.route_mile)
    for k in range(1, len(stations) + 1):
        for subset in itertools.combinations(stations, k):
            if subset[0].route_mile != 0:
                continue
            pts = [s.route_mile for s in subset] + [total]
            if any(b - a > R for a, b in zip(pts, pts[1:])):
                continue
            cost, fuel = 0.0, 0.0
            for j, s in enumerate(subset):
                reach = s.route_mile + R
                ahead = list(subset[j + 1:])
                cheaper = next((t for t in ahead if t.route_mile <= reach and t.price < s.price), None)
                if cheaper:
                    need = cheaper.route_mile - s.route_mile
                elif total <= reach:
                    need = total - s.route_mile
                else:
                    need = R
                buy = max(0.0, need - fuel)
                cost += buy / mpg * s.price
                fuel = max(fuel, need)
                nxt = subset[j + 1].route_mile if j + 1 < len(subset) else total
                fuel -= nxt - s.route_mile
            best = min(best, cost)
    return best


@pytest.mark.parametrize("seed", range(40))
def test_matches_brute_force_without_stop_penalty(seed):
    rng = random.Random(seed)
    total = rng.randint(150, 900)
    R = 200
    miles = sorted({0, *(rng.randint(1, total - 1) for _ in range(rng.randint(3, 8)))})
    stations = [st(i, m, round(rng.uniform(2.5, 4.0), 3)) for i, m in enumerate(miles)]
    pts = miles + [total]
    kwargs = dict(tank_range_miles=R, mpg=10, start_window_miles=0, stop_penalty=0)
    if any(b - a > R for a, b in zip(pts, pts[1:])):
        with pytest.raises(NoFuelPlan):
            plan_fuel_stops(stations, total, **kwargs)
        return
    plan = plan_fuel_stops(stations, total, **kwargs)
    assert plan.total_cost == pytest.approx(brute_force_cost(stations, total, R, 10), abs=0.01)
    assert plan.total_gallons == pytest.approx(total / 10)


def test_fills_up_at_the_cheap_station_and_tops_up_minimally():
    stations = [st(0, 0, 4.00), st(1, 100, 3.00), st(2, 550, 5.00)]
    plan = plan_fuel_stops(stations, 700, tank_range_miles=500, mpg=10, start_window_miles=0, stop_penalty=0)
    # 100 mi at $4, a full tank (500 mi) at $3, then only the last 100 mi at $5.
    assert [round(s.gallons, 2) for s in plan.stops] == [10.0, 50.0, 10.0]
    assert plan.total_cost == pytest.approx(10 * 4 + 50 * 3 + 10 * 5)


def test_stop_penalty_removes_trivial_stops():
    stations = [st(0, 0, 3.00), st(1, 10, 2.99), st(2, 400, 3.00)]
    exact = plan_fuel_stops(stations, 800, start_window_miles=0, stop_penalty=0)
    tidy = plan_fuel_stops(stations, 800, start_window_miles=0, stop_penalty=15)
    assert len(tidy.stops) < len(exact.stops)
    assert tidy.total_gallons == pytest.approx(80)


def test_short_trip_single_fill():
    plan = plan_fuel_stops([st(0, 5, 3.10)], 160, start_window_miles=30)
    assert len(plan.stops) == 1
    assert plan.total_gallons == pytest.approx(16)
    assert plan.total_cost == pytest.approx(16 * 3.10)


def test_gap_longer_than_range_is_reported():
    with pytest.raises(NoFuelPlan, match="No fuel station within 500 miles"):
        plan_fuel_stops([st(0, 0, 3.0), st(1, 600, 3.0)], 900)


def test_no_stations():
    with pytest.raises(NoFuelPlan):
        plan_fuel_stops([], 300)
